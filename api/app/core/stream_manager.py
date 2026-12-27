import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator

logger = logging.getLogger(__name__)


@dataclass
class RunState:
    """Holds the in-memory streaming state for an active turn (one or more messages)."""
    message_ids: set[uuid.UUID] = field(default_factory=set)
    buffers: dict[str, dict[str, str]] = field(default_factory=dict)
    milestones: list[dict[str, Any]] = field(default_factory=list)
    is_finished: bool = False
    cancel_requested: bool = False
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    clients: list[asyncio.Queue] = field(default_factory=list)


# Maps every active message_id in a turn to its owning RunState
_active_runs: dict[uuid.UUID, RunState] = {}


def create_run(initial_message_id: uuid.UUID) -> RunState:
    """Creates and registers a new RunState for an initial message."""
    run = RunState(message_ids={initial_message_id})
    _active_runs[initial_message_id] = run
    return run


def register_message(run: RunState, message_id: uuid.UUID) -> None:
    """Associates an additional message created mid-turn with an existing RunState."""
    run.message_ids.add(message_id)
    _active_runs[message_id] = run


def has_active_run(message_id: uuid.UUID) -> bool:
    """Returns True if message_id belongs to an active in-memory run."""
    return message_id in _active_runs


def publish(run: RunState, event: dict[str, Any]) -> None:
    """
    Atomically updates catch-up buffers/milestones (when applicable) and fans out
    an event to all connected client queues.
    """
    event_type = event.get("type")
    msg_id = event.get("message_id")

    # --- ATOMIC BLOCK START (no await) ---
    if event_type == "token" and msg_id:
        buf = run.buffers.setdefault(msg_id, {"content": "", "reasoning": ""})
        buf["content"] += event.get("content", "")
    elif event_type == "reasoning" and msg_id:
        buf = run.buffers.setdefault(msg_id, {"content": "", "reasoning": ""})
        buf["reasoning"] += event.get("content", "")
    elif event_type in ("message_created", "tool_calls"):
        run.milestones.append(event)
    elif event_type in ("done", "error", "canceled"):
        # Message is now committed in DB; pop live buffer and attach any streamed text
        # onto the milestone copy so late-joining clients still get the final content.
        buf = run.buffers.pop(msg_id, None) if msg_id else None
        milestone = dict(event)
        if buf:
            if "content" not in milestone and buf["content"]:
                milestone["content"] = buf["content"]
            if "reasoning" not in milestone and buf["reasoning"]:
                milestone["reasoning"] = buf["reasoning"]
        run.milestones.append(milestone)

    for q in run.clients:
        q.put_nowait(event)
    # --- ATOMIC BLOCK END ---


def cancel_stream(message_id: uuid.UUID) -> bool:
    """Requests cancellation for the run owning message_id."""
    run = _active_runs.get(message_id)
    if run and not run.is_finished and not run.cancel_requested:
        run.cancel_requested = True
        run.cancel_event.set()
        return True
    return False


def close_run(run: RunState) -> None:
    """Cleans up all registry entries for a run and signals listeners to close."""
    run.is_finished = True
    for mid in list(run.message_ids):
        if _active_runs.get(mid) is run:
            del _active_runs[mid]
    for q in list(run.clients):
        q.put_nowait(None)


async def get_stream(message_id: uuid.UUID) -> AsyncGenerator[dict[str, Any], None]:
    """
    Listens to the active run owning message_id.
    Yields catch-up content for any in-flight streaming message, followed by live events.
    Returns immediately if no active run exists (caller should fallback to DB).
    """
    run = _active_runs.get(message_id)
    if run is None:
        logger.info("No active run found for message %s. Fallback to DB expected.", message_id)
        return

    # --- ATOMIC BLOCK START (no await) ---
    catch_ups = [
        (mid, buf["content"], buf["reasoning"])
        for mid, buf in run.buffers.items()
        if buf["content"] or buf["reasoning"]
    ]
    queue: asyncio.Queue = asyncio.Queue()
    run.clients.append(queue)
    # --- ATOMIC BLOCK START (no await) ---
    milestones = list(run.milestones)
    catch_ups = [
        (mid, buf["content"], buf["reasoning"])
        for mid, buf in run.buffers.items()
        if buf["content"] or buf["reasoning"]
    ]
    queue: asyncio.Queue = asyncio.Queue()
    run.clients.append(queue)
    # --- ATOMIC BLOCK END ---

    try:
        for event in milestones:
            yield event

        for mid, content, reasoning in catch_ups:
            yield {
                "type": "catch_up",
                "message_id": mid,
                "content": content,
                "reasoning": reasoning,
            }

        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
            if item.get("type") == "run_done":
                break
    finally:
        if queue in run.clients:
            run.clients.remove(queue)