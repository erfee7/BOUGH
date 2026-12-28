# Let's just wish for this messy crack to work...

import asyncio
import logging
import time
import uuid
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Literal

from app.core import stream_manager
from app.core.stream_manager import RunState
from app.db import attachments as db_attachments
from app.db import conversations as db_conversations
from app.db import messages as db_messages
from app.llm.provider import generate_stream
from app.schemas.chat import MessageResponse
from app.tools.base import ToolResult
from app.tools.registry import registry as tool_registry

logger = logging.getLogger(__name__)

# Total attachment byte budget per generation, summed over every attachment in the history
MAX_GENERATION_ATTACHMENT_TOTAL = 50 * 1024 * 1024  # 50 MB

# Maximum tool-call rounds in a single turn. When reached, one final pass runs
# with tools kept intact (preserving prompt cache) and tool_choice="none".
MAX_TOOL_ITERATIONS = 10


@dataclass
class _LLMStepResult:
    status: Literal["complete", "error", "canceled"]
    content: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    reasoning_details: list[dict[str, Any]] | None = None


def start_turn(
    conversation_id: uuid.UUID,
    assistant_msg_id: uuid.UUID,
    messages_history: list[dict[str, Any]],
    model: str | None = None,
    parameters: dict[str, Any] | None = None,
    tools: list[str] | None = None,
) -> None:
    """Spawns a detached background task to drive a single or multi-step turn."""
    if stream_manager.has_active_run(assistant_msg_id):
        logger.warning("Run for message %s is already active.", assistant_msg_id)
        return

    run = stream_manager.create_run(assistant_msg_id)
    asyncio.create_task(
        _run_turn(run, conversation_id, assistant_msg_id, messages_history, model, parameters, tools or [])
    )
    logger.info("Started background turn for message %s", assistant_msg_id)


async def _run_turn(
    run: RunState,
    conversation_id: uuid.UUID,
    assistant_msg_id: uuid.UUID,
    messages_history: list[dict[str, Any]],
    model: str | None,
    parameters: dict[str, Any] | None,
    enabled_tools: list[str],
) -> None:
    """Drives the LLM -> tool -> LLM loop until completion, cap, error, or cancellation."""
    history = list(messages_history)
    allowed_tools = set(enabled_tools)
    tool_schemas = tool_registry.get_openai_schemas(enabled_tools) if enabled_tools else None

    try:
        try:
            await _enrich_attachments(history, assistant_msg_id)
        except Exception as e:
            logger.error("Attachment enrichment failed for %s: %s", assistant_msg_id, e)
            await _fail_message(run, assistant_msg_id, {"message": str(e), "type": type(e).__name__})
            return

        current_msg_id = assistant_msg_id

        for iteration in range(MAX_TOOL_ITERATIONS + 1):
            is_final_pass = bool(tool_schemas) and iteration == MAX_TOOL_ITERATIONS
            step = await _run_llm_step(
                run, current_msg_id, history, model, parameters, tool_schemas, is_final_pass
            )
            if step.status != "complete" or not step.tool_calls or is_final_pass or run.cancel_requested:
                return

            assistant_entry: dict[str, Any] = {
                "role": "assistant",
                "content": step.content,
                "tool_calls": step.tool_calls,
            }
            if step.reasoning_details:
                assistant_entry["reasoning_details"] = step.reasoning_details
            history.append(assistant_entry)

            tool_step = await _run_tool_step(
                run, conversation_id, current_msg_id, step.tool_calls, allowed_tools
            )

            # When the tool call get canceled or unexpected errors
            if tool_step is None:
                return

            last_tool_id, tool_history = tool_step
            history.extend(tool_history)

            next_msg_id = await _create_follow_up_assistant(
                run, conversation_id, last_tool_id, model, parameters, enabled_tools
            )
            if next_msg_id is None:
                return
            current_msg_id = next_msg_id

    except Exception as e:
        logger.error("Unexpected error in turn orchestration for %s: %s", assistant_msg_id, e)

    finally:
        stream_manager.publish(run, {"type": "run_done"})
        stream_manager.close_run(run)
        logger.info("Turn cleaned up for initial message %s", assistant_msg_id)


# --- Phase 1: Attachment enrichment ---


async def _enrich_attachments(messages_history: list[dict[str, Any]], message_id: uuid.UUID) -> None:
    """Loads raw attachment bytes into history dicts in-place, enforcing the byte budget."""
    unique_ids = list(dict.fromkeys(
        att["id"]
        for msg in messages_history
        for att in msg.get("attachments") or []
    ))
    total_attachment_size = sum(
        att["size"]
        for msg in messages_history
        for att in msg.get("attachments") or []
    )

    if not unique_ids:
        return

    if total_attachment_size > MAX_GENERATION_ATTACHMENT_TOTAL:
        raise ValueError(
            f"History attachments total {total_attachment_size} bytes, exceeding the "
            f"{MAX_GENERATION_ATTACHMENT_TOTAL}-byte generation budget."
        )

    blob_map = await db_attachments.fetch_attachment_data(
        ids=[uuid.UUID(i) for i in unique_ids]
    )
    if len(blob_map) != len(unique_ids):
        missing = [i for i in unique_ids if i not in blob_map]
        raise ValueError(f"Attachment blobs missing from storage: {missing}")

    for msg in messages_history:
        for att in msg.get("attachments") or []:
            att["data"] = blob_map[att["id"]]

    logger.info(
        "Loaded %d attachment blobs (%d bytes total) for message %s",
        len(unique_ids), total_attachment_size, message_id
    )


# --- Phase 2: LLM streaming step ---


async def _iter_until_canceled(
    stream_gen: AsyncGenerator[dict[str, Any], None],
    cancel_event: asyncio.Event,
) -> AsyncGenerator[dict[str, Any], None]:
    """Yields events from stream_gen, aborting immediately if cancel_event is set."""
    cancel_waiter = asyncio.create_task(cancel_event.wait())
    try:
        while not cancel_event.is_set():
            next_item = asyncio.create_task(stream_gen.__anext__())
            done, _ = await asyncio.wait(
                {next_item, cancel_waiter},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_waiter in done:
                next_item.cancel()
                await asyncio.gather(next_item, return_exceptions=True)
                return
            try:
                yield next_item.result()
            except StopAsyncIteration:
                return
    finally:
        cancel_waiter.cancel()
        await asyncio.gather(cancel_waiter, return_exceptions=True)
        await stream_gen.aclose()


async def _run_llm_step(
    run: RunState,
    msg_id: uuid.UUID,
    history: list[dict[str, Any]],
    model: str | None,
    parameters: dict[str, Any] | None,
    tool_schemas: list[dict[str, Any]] | None,
    is_final_pass: bool,
) -> _LLMStepResult:
    """Streams one assistant message from 'streaming' to its terminal DB status."""
    accumulated_content = ""
    accumulated_reasoning = ""
    assembled_reasoning_details: list[dict[str, Any]] | None = None
    assembled_tool_calls: list[dict[str, Any]] | None = None
    start_time = time.time()

    try:
        await db_messages.update_message(msg_id, status="streaming")
        logger.info("Stream generation started for message %s", msg_id)

        if run.cancel_requested:
            await _cancel_message(run, msg_id)
            return _LLMStepResult("canceled")

        # Keep tools identical on the final pass to preserve prompt cache,
        # but constrain decoding with tool_choice="none" so the model wraps up.
        step_tool_choice = "none" if is_final_pass else None
        step_parameters = (
            {k: v for k, v in (parameters or {}).items() if k != "tool_choice"} or None
            if is_final_pass
            else parameters
        )

        stream_gen = generate_stream(
            history,
            model=model,
            parameters=step_parameters,
            tools=tool_schemas,
            tool_choice=step_tool_choice,
        )
        async with aclosing(_iter_until_canceled(stream_gen, run.cancel_event)) as events:
            async for event in events:
                event_type = event.get("type")

                if event_type == "token":
                    content = event.get("content", "")
                    accumulated_content += content
                    stream_manager.publish(run, {
                        "type": "token",
                        "message_id": str(msg_id),
                        "content": content,
                    })

                elif event_type == "reasoning":
                    content = event.get("content", "")
                    accumulated_reasoning += content
                    stream_manager.publish(run, {
                        "type": "reasoning",
                        "message_id": str(msg_id),
                        "content": content,
                    })

                elif event_type == "reasoning_details":
                    assembled_reasoning_details = event["reasoning_details"]

                elif event_type == "tool_calls":
                    if is_final_pass:
                        logger.warning(
                            "Model ignored tool_choice='none' on final pass for message %s; ignoring tool_calls.",
                            msg_id,
                        )
                    else:
                        assembled_tool_calls = event["tool_calls"]
                        stream_manager.publish(run, {
                            "type": "tool_calls",
                            "message_id": str(msg_id),
                            "tool_calls": assembled_tool_calls,
                        })

                elif event_type == "done":
                    metadata = dict(event.get("metadata") or {})
                    metadata["server_metrics"] = {"generation_time": time.time() - start_time}

                    update_kwargs: dict[str, Any] = {
                        "status": "complete",
                        "content": accumulated_content,
                        "reasoning": accumulated_reasoning,
                        "metadata": metadata,
                    }
                    if assembled_tool_calls:
                        update_kwargs["tool_calls"] = assembled_tool_calls

                    await db_messages.update_message(msg_id, **update_kwargs)
                    stream_manager.publish(run, {
                        "type": "done",
                        "message_id": str(msg_id),
                        "metadata": metadata,
                    })
                    return _LLMStepResult(
                        "complete", accumulated_content, assembled_tool_calls, assembled_reasoning_details
                    )

                elif event_type == "error":
                    error_data = event.get("error_data", {})
                    await _fail_message(run, msg_id, error_data, accumulated_content, accumulated_reasoning)
                    return _LLMStepResult("error")

        if run.cancel_requested:
            await _cancel_message(run, msg_id, accumulated_content, accumulated_reasoning)
            return _LLMStepResult("canceled")

        raise RuntimeError("Provider stream ended without a terminal event.")

    except Exception as e:
        logger.error("Unexpected error during LLM step for %s: %s", msg_id, e)
        await _fail_message(
            run, msg_id, {"message": str(e), "type": type(e).__name__},
            accumulated_content, accumulated_reasoning,
        )
        return _LLMStepResult("error")


# --- Phase 3: Parallel tool execution step ---


async def _run_single_tool(
    run: RunState,
    tool_msg_id: uuid.UUID,
    tool_name: str,
    raw_arguments: str,
    allowed_tools: set[str],
) -> str:
    """Executes one tool call, persists its outcome, and publishes the result event."""
    if tool_name not in allowed_tools:
        result = ToolResult(
            content=f"Error: Tool '{tool_name}' is not enabled for this turn.",
            is_error=True,
        )
    else:
        result = await tool_registry.execute(tool_name, raw_arguments)

    if result.is_error:
        error_data = {"message": result.content, "type": "ToolError"}
        await db_messages.update_message(
            tool_msg_id,
            status="error",
            content=result.content,
            metadata=result.metadata,
            error_data=error_data,
        )
        stream_manager.publish(run, {
            "type": "error",
            "message_id": str(tool_msg_id),
            "content": result.content,
            "metadata": result.metadata,
            "error_data": error_data,
        })
    else:
        await db_messages.update_message(
            tool_msg_id,
            status="complete",
            content=result.content,
            metadata=result.metadata,
        )
        stream_manager.publish(run, {
            "type": "done",
            "message_id": str(tool_msg_id),
            "content": result.content,
            "metadata": result.metadata,
        })

    return result.content


async def _run_tool_step(
    run: RunState,
    conversation_id: uuid.UUID,
    parent_id: uuid.UUID,
    tool_calls: list[dict[str, Any]],
    allowed_tools: set[str],
) -> tuple[uuid.UUID, list[dict[str, Any]]] | None:
    """
    Creates chained tool rows, executes all tool calls concurrently raced against cancellation,
    and returns (last_tool_id, tool_history_entries) or None if canceled/failed.
    """
    tool_entries: list[tuple[uuid.UUID, dict[str, Any]]] = []
    tool_tasks: list[asyncio.Task[str]] = []
    task_to_msg_id: dict[asyncio.Task[str], uuid.UUID] = {}
    cancel_waiter: asyncio.Task[bool] | None = None
    all_tools: asyncio.Future[list[str]] | None = None

    try:
        chain_parent = parent_id
        for tc in tool_calls:
            fn = tc.get("function") or {}
            tool_msg_id = await _create_and_publish(
                run,
                conversation_id=conversation_id,
                role="tool",
                parent_id=chain_parent,
                content=None,
                tool_call_id=tc["id"],
                status="pending",
                creation_data={"source": "tool", "tool_name": fn.get("name", "")},
            )
            tool_entries.append((tool_msg_id, tc))
            chain_parent = tool_msg_id

        await db_conversations.update_conversation(conversation_id, active_leaf_id=chain_parent)
        await db_conversations.touch_conversation(conversation_id)

        for tool_msg_id, tc in tool_entries:
            fn = tc.get("function") or {}
            task = asyncio.create_task(
                _run_single_tool(
                    run, tool_msg_id, fn.get("name", ""), fn.get("arguments", ""), allowed_tools
                )
            )
            tool_tasks.append(task)
            task_to_msg_id[task] = tool_msg_id

        all_tools = asyncio.gather(*tool_tasks)
        cancel_waiter = asyncio.create_task(run.cancel_event.wait())

        done, _ = await asyncio.wait(
            {all_tools, cancel_waiter},
            return_when=asyncio.FIRST_COMPLETED,
        )

        if cancel_waiter in done:
            for t in tool_tasks:
                t.cancel()
            await asyncio.gather(*tool_tasks, return_exceptions=True)

            for t in tool_tasks:
                if t.cancelled():
                    await _cancel_message(run, task_to_msg_id[t], content="")
            return None

        tool_contents = await all_tools
        if run.cancel_requested:
            return None

        history_entries = [
            {"role": "tool", "tool_call_id": tc["id"], "content": content}
            for (_, tc), content in zip(tool_entries, tool_contents)
        ]
        return chain_parent, history_entries

    except Exception as e:
        logger.error("Unexpected error during tool step: %s", e)
        for t in tool_tasks:
            if not t.done():
                t.cancel()
        if tool_tasks:
            await asyncio.gather(*tool_tasks, return_exceptions=True)

        finished_ids = {
            task_to_msg_id[t] for t in tool_tasks
            if not t.cancelled() and t.exception() is None
        }
        error_data = {"message": str(e), "type": type(e).__name__}
        for tid, _ in tool_entries:
            if tid not in finished_ids:
                await _fail_message(run, tid, error_data, content="")
        return None

    finally:
        if cancel_waiter is not None:
            cancel_waiter.cancel()
        for t in tool_tasks:
            if not t.done():
                t.cancel()
        pending = [x for x in (*tool_tasks, cancel_waiter, all_tools) if x is not None]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


# --- Small state-transition helpers ---


async def _create_and_publish(run: RunState, **create_kwargs: Any) -> uuid.UUID:
    """Creates a message row, registers it with the active run, and publishes message_created."""
    msg_id = await db_messages.create_message(**create_kwargs)
    stream_manager.register_message(run, msg_id)
    record = await db_messages.fetch_message(msg_id)
    if record:
        stream_manager.publish(run, {
            "type": "message_created",
            "message": MessageResponse.model_validate(record).model_dump(mode="json"),
        })
    return msg_id


async def _create_follow_up_assistant(
    run: RunState,
    conversation_id: uuid.UUID,
    parent_id: uuid.UUID,
    model: str | None,
    parameters: dict[str, Any] | None,
    enabled_tools: list[str],
) -> uuid.UUID | None:
    """Spawns the next assistant placeholder row and advances active_leaf_id."""
    creation_data: dict[str, Any] = {
        "source": "model",
        "model": model,
        "parameters": parameters or {},
    }
    if enabled_tools:
        creation_data["tools"] = enabled_tools

    next_msg_id: uuid.UUID | None = None
    try:
        next_msg_id = await _create_and_publish(
            run,
            conversation_id=conversation_id,
            role="assistant",
            parent_id=parent_id,
            content=None,
            status="pending",
            creation_data=creation_data,
        )
        await db_conversations.update_conversation(conversation_id, active_leaf_id=next_msg_id)
        await db_conversations.touch_conversation(conversation_id)
        return next_msg_id
    except Exception as e:
        logger.error("Failed to create follow-up assistant message: %s", e)
        if next_msg_id is not None:
            await _fail_message(run, next_msg_id, {"message": str(e), "type": type(e).__name__})
        return None


async def _fail_message(
    run: RunState,
    msg_id: uuid.UUID,
    error_data: dict[str, Any],
    content: str = "",
    reasoning: str | None = None,
) -> None:
    update_kwargs: dict[str, Any] = {
        "status": "error",
        "content": content,
        "error_data": error_data,
    }
    if reasoning is not None:
        update_kwargs["reasoning"] = reasoning
    await db_messages.update_message(msg_id, **update_kwargs)
    stream_manager.publish(run, {
        "type": "error",
        "message_id": str(msg_id),
        "error_data": error_data,
    })


async def _cancel_message(
    run: RunState,
    msg_id: uuid.UUID,
    content: str = "",
    reasoning: str | None = None,
) -> None:
    update_kwargs: dict[str, Any] = {
        "status": "canceled",
        "content": content,
    }
    if reasoning is not None:
        update_kwargs["reasoning"] = reasoning
    await db_messages.update_message(msg_id, **update_kwargs)
    stream_manager.publish(run, {
        "type": "canceled",
        "message_id": str(msg_id),
    })