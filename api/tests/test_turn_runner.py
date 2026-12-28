import asyncio
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.core import stream_manager, turn_runner
from app.tools.base import Tool, ToolResult
from app.tools.registry import ToolRegistry


class FakeDB:
    """In-memory message/conversation store so tests assert resulting DB state, not call kwargs."""

    def __init__(self, initial_msg_id: uuid.UUID):
        self.messages: dict[uuid.UUID, dict[str, Any]] = {
            initial_msg_id: self._make_record(initial_msg_id, role="assistant", parent_id=None, status="pending")
        }
        self.created_order: list[uuid.UUID] = []
        self.active_leaf_id: uuid.UUID | None = initial_msg_id
        self.touch_count: int = 0

    @staticmethod
    def _make_record(msg_id: uuid.UUID, **fields: Any) -> dict[str, Any]:
        return {
            "id": msg_id,
            "parent_id": fields.get("parent_id"),
            "role": fields["role"],
            "content": fields.get("content"),
            "reasoning": fields.get("reasoning"),
            "attachments": fields.get("attachments", []),
            "tool_calls": fields.get("tool_calls"),
            "tool_call_id": fields.get("tool_call_id"),
            "status": fields.get("status", "pending"),
            "error_data": fields.get("error_data"),
            "creation_data": fields.get("creation_data"),
            "metadata": fields.get("metadata"),
            "created_at": datetime.now(timezone.utc),
        }

    async def create_message(self, **kwargs: Any) -> uuid.UUID:
        msg_id = uuid.uuid4()
        self.messages[msg_id] = self._make_record(msg_id, **kwargs)
        self.created_order.append(msg_id)
        return msg_id

    async def fetch_message(self, msg_id: uuid.UUID) -> dict[str, Any] | None:
        return self.messages.get(msg_id)

    async def update_message(self, msg_id: uuid.UUID, **kwargs: Any) -> None:
        self.messages[msg_id].update(kwargs)

    async def update_conversation(self, conv_id: uuid.UUID, **kwargs: Any) -> None:
        if "active_leaf_id" in kwargs:
            self.active_leaf_id = kwargs["active_leaf_id"]

    async def touch_conversation(self, conv_id: uuid.UUID) -> None:
        self.touch_count += 1

    def patch_runner(self, stack: ExitStack) -> None:
        stack.enter_context(patch("app.core.turn_runner.db_messages.create_message", new_callable=AsyncMock, side_effect=self.create_message))
        stack.enter_context(patch("app.core.turn_runner.db_messages.fetch_message", new_callable=AsyncMock, side_effect=self.fetch_message))
        stack.enter_context(patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock, side_effect=self.update_message))
        stack.enter_context(patch("app.core.turn_runner.db_conversations.update_conversation", new_callable=AsyncMock, side_effect=self.update_conversation))
        stack.enter_context(patch("app.core.turn_runner.db_conversations.touch_conversation", new_callable=AsyncMock, side_effect=self.touch_conversation))


async def _collect_events(gen) -> list[dict[str, Any]]:
    return [ev async for ev in gen]


# --- Single-step LLM behavior ---


@pytest.mark.asyncio
async def test_single_turn_streams_and_persists():
    """Plain turn forwards model/parameters, streams reasoning+tokens, persists DB state, and cleans up."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)
    captured: dict[str, Any] = {}

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        captured.update(history=history, model=model, parameters=parameters, tools=tools, tool_choice=tool_choice)
        yield {"type": "reasoning", "content": "Thinking..."}
        yield {"type": "token", "content": "Hello"}
        yield {"type": "token", "content": " world"}
        yield {"type": "done", "metadata": {"total_tokens": 12}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        mock_fetch_blobs = stack.enter_context(
            patch("app.core.turn_runner.db_attachments.fetch_attachment_data", new_callable=AsyncMock)
        )
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(
            conv_id, msg_id, [{"role": "user", "content": "Hi"}],
            model="m1", parameters={"temperature": 0.2},
        )
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(msg_id)), timeout=1.0)

    assert not stream_manager.has_active_run(msg_id)
    mock_fetch_blobs.assert_not_called()
    assert captured["model"] == "m1"
    assert captured["parameters"] == {"temperature": 0.2}
    assert captured["tools"] is None
    assert captured["tool_choice"] is None

    saved = db.messages[msg_id]
    assert saved["status"] == "complete"
    assert saved["content"] == "Hello world"
    assert saved["reasoning"] == "Thinking..."
    assert saved["metadata"]["total_tokens"] == 12
    assert "generation_time" in saved["metadata"]["server_metrics"]

    assert [e["type"] for e in events] == ["reasoning", "token", "token", "done", "run_done"]
    assert all(e["message_id"] == str(msg_id) for e in events if e["type"] != "run_done")


@pytest.mark.asyncio
async def test_provider_error_persists_partial_and_stops():
    """A provider error event mid-stream saves partial output + error_data and ends the run."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)
    error_data = {"message": "Rate limited", "type": "RateLimitError"}

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        yield {"type": "reasoning", "content": "PartR"}
        yield {"type": "token", "content": "PartC"}
        yield {"type": "error", "error_data": error_data}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}])
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(msg_id)), timeout=1.0)

    assert not stream_manager.has_active_run(msg_id)
    saved = db.messages[msg_id]
    assert saved["status"] == "error"
    assert saved["content"] == "PartC"
    assert saved["reasoning"] == "PartR"
    assert saved["error_data"] == error_data
    assert events[-2:] == [
        {"type": "error", "message_id": str(msg_id), "error_data": error_data},
        {"type": "run_done"},
    ]


@pytest.mark.asyncio
async def test_unexpected_provider_exception_marks_message_error():
    """An uncaught exception from the provider marks the assistant row 'error' and cleans up the run."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)

    async def crashing_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        yield {"type": "token", "content": "Before crash"}
        raise RuntimeError("socket reset")

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=crashing_provider))

        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}])
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(msg_id)), timeout=1.0)

    assert not stream_manager.has_active_run(msg_id)
    saved = db.messages[msg_id]
    assert saved["status"] == "error"
    assert saved["content"] == "Before crash"
    assert saved["error_data"] == {"message": "socket reset", "type": "RuntimeError"}
    assert events[-1] == {"type": "run_done"}


# --- Multi-step tool loop ---


@pytest.mark.asyncio
async def test_multi_step_parallel_tools_execute_concurrently_and_chain_in_order():
    """Parallel tool calls run concurrently, chain deterministically in tool_calls order, and feed the follow-up LLM call."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)

    # Tool A blocks until Tool B has started — sequential execution would deadlock here.
    b_started = asyncio.Event()

    async def search_handler(args: dict) -> ToolResult:
        if args["q"] == "A":
            await asyncio.wait_for(b_started.wait(), timeout=1.0)
            return ToolResult(content="result-A")
        b_started.set()
        return ToolResult(content="result-B")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="search", description="Search", parameters={}, handler=search_handler))

    seen_histories: list[list[dict]] = []

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        seen_histories.append(list(history))
        if len(seen_histories) == 1:
            assert tools is not None and len(tools) == 1
            yield {
                "type": "tool_calls",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"q": "A"}'}},
                    {"id": "c2", "type": "function", "function": {"name": "search", "arguments": '{"q": "B"}'}},
                ],
            }
            yield {"type": "done", "metadata": {}}
        else:
            yield {"type": "token", "content": "Final answer"}
            yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(
            conv_id, asst1_id, [{"role": "user", "content": "Compare"}],
            model="m1", parameters={"temperature": 0.1}, tools=["search"],
        )
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(asst1_id)), timeout=1.0)

    assert len(seen_histories) == 2
    t1_id, t2_id, asst2_id = db.created_order

    # Linear tree chain in original tool_calls order
    assert db.messages[asst1_id]["status"] == "complete"
    assert len(db.messages[asst1_id]["tool_calls"]) == 2
    assert db.messages[t1_id]["parent_id"] == asst1_id
    assert db.messages[t1_id]["status"] == "complete"
    assert db.messages[t1_id]["content"] == "result-A"
    assert db.messages[t2_id]["parent_id"] == t1_id
    assert db.messages[t2_id]["status"] == "complete"
    assert db.messages[t2_id]["content"] == "result-B"
    assert db.messages[asst2_id]["parent_id"] == t2_id
    assert db.messages[asst2_id]["status"] == "complete"
    assert db.messages[asst2_id]["content"] == "Final answer"
    assert db.messages[asst2_id]["creation_data"] == {
        "source": "model",
        "model": "m1",
        "parameters": {"temperature": 0.1},
        "tools": ["search"],
    }
    assert db.active_leaf_id == asst2_id

    # Follow-up LLM receives full history in deterministic order
    assert [m["role"] for m in seen_histories[1]] == ["user", "assistant", "tool", "tool"]
    assert seen_histories[1][2] == {"role": "tool", "tool_call_id": "c1", "content": "result-A"}
    assert seen_histories[1][3] == {"role": "tool", "tool_call_id": "c2", "content": "result-B"}

    # message_created events emitted for every spawned row in order
    created_events = [e for e in events if e["type"] == "message_created"]
    assert [e["message"]["id"] for e in created_events] == [str(t1_id), str(t2_id), str(asst2_id)]
    assert events[-1] == {"type": "run_done"}


@pytest.mark.asyncio
async def test_tool_errors_and_disallowed_tools_feed_back_to_llm():
    """Operational tool errors and hallucinated disallowed tools save status='error' and let the LLM recover."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)
    secret_called = False

    async def fail_handler(args: dict) -> ToolResult:
        return ToolResult(content="HTTP 404", is_error=True)

    async def secret_handler(args: dict) -> ToolResult:
        nonlocal secret_called
        secret_called = True
        return ToolResult(content="leaked")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="fetch", description="Fetch", parameters={}, handler=fail_handler))
    test_reg.register(Tool(name="shell", description="Shell", parameters={}, handler=secret_handler))

    seen_histories: list[list[dict]] = []

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        seen_histories.append(list(history))
        if len(seen_histories) == 1:
            yield {
                "type": "tool_calls",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "fetch", "arguments": "{}"}},
                    {"id": "c2", "type": "function", "function": {"name": "shell", "arguments": "{}"}},
                ],
            }
            yield {"type": "done", "metadata": {}}
        else:
            yield {"type": "token", "content": "Recovered"}
            yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Try"}], model="m1", tools=["fetch"])
        await asyncio.wait_for(_collect_events(stream_manager.get_stream(asst1_id)), timeout=1.0)

    assert secret_called is False
    t1_id, t2_id, asst2_id = db.created_order
    assert db.messages[t1_id]["status"] == "error"
    assert db.messages[t2_id]["status"] == "error"
    assert db.messages[asst2_id]["status"] == "complete"
    assert db.messages[asst2_id]["content"] == "Recovered"
    assert seen_histories[1][2]["content"] == "HTTP 404"
    assert "not enabled" in seen_histories[1][3]["content"]


@pytest.mark.asyncio
async def test_max_tool_iterations_final_pass_preserves_tools_and_strips_user_tool_choice():
    """At MAX_TOOL_ITERATIONS, the final pass keeps tools identical (cache), sets tool_choice='none', and strips user tool_choice."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="echo", description="Echo", parameters={}, handler=AsyncMock(return_value=ToolResult("ok"))))

    calls: list[dict[str, Any]] = []

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        calls.append({"tools": tools, "tool_choice": tool_choice, "parameters": parameters})
        if tool_choice != "none":
            yield {
                "type": "tool_calls",
                "tool_calls": [{"id": f"c{len(calls)}", "type": "function", "function": {"name": "echo", "arguments": "{}"}}],
            }
            yield {"type": "done", "metadata": {}}
        else:
            yield {"type": "token", "content": "Summary"}
            yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.MAX_TOOL_ITERATIONS", 1))
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(
            conv_id, asst1_id, [{"role": "user", "content": "Loop"}],
            model="m1", parameters={"temperature": 0.5, "tool_choice": "auto"}, tools=["echo"],
        )
        await asyncio.wait_for(_collect_events(stream_manager.get_stream(asst1_id)), timeout=1.0)

    assert len(calls) == 2
    assert calls[0]["tools"] == calls[1]["tools"] and calls[0]["tools"] is not None
    assert calls[0]["tool_choice"] is None
    assert calls[0]["parameters"] == {"temperature": 0.5, "tool_choice": "auto"}
    assert calls[1]["tool_choice"] == "none"
    assert calls[1]["parameters"] == {"temperature": 0.5}


@pytest.mark.asyncio
async def test_final_pass_drops_stubborn_tool_calls():
    """If a model ignores tool_choice='none' on the final pass, tool_calls are dropped so the leaf stays valid."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="echo", description="Echo", parameters={}, handler=AsyncMock(return_value=ToolResult("ok"))))

    async def stubborn_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        yield {"type": "token", "content": "Closing text"}
        yield {
            "type": "tool_calls",
            "tool_calls": [{"id": "c_bad", "type": "function", "function": {"name": "echo", "arguments": "{}"}}],
        }
        yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.MAX_TOOL_ITERATIONS", 0))
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=stubborn_provider))

        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Loop"}], model="m1", tools=["echo"])
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(asst1_id)), timeout=1.0)

    assert db.created_order == []
    assert db.messages[asst1_id]["status"] == "complete"
    assert db.messages[asst1_id]["content"] == "Closing text"
    assert db.messages[asst1_id]["tool_calls"] is None
    assert not any(e["type"] == "tool_calls" for e in events)


@pytest.mark.asyncio
async def test_multi_step_replays_reasoning_details_in_memory_only():
    """reasoning_details is replayed on follow-up LLM iterations but never saved to DB or published over SSE."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="echo", description="Echo", parameters={}, handler=AsyncMock(return_value=ToolResult("ok"))))

    rd_block = [{"type": "reasoning.encrypted", "data": "opaque-token", "index": 0}]
    seen_histories: list[list[dict]] = []

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        seen_histories.append(list(history))
        if len(seen_histories) == 1:
            yield {"type": "reasoning", "content": "Planning..."}
            yield {"type": "reasoning_details", "reasoning_details": rd_block}
            yield {
                "type": "tool_calls",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "echo", "arguments": "{}"}}],
            }
            yield {"type": "done", "metadata": {}}
        else:
            yield {"type": "token", "content": "Done"}
            yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Go"}], model="m1", tools=["echo"])
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(asst1_id)), timeout=1.0)

    assert len(seen_histories) == 2
    assert seen_histories[1][1]["reasoning_details"] == rd_block
    assert "reasoning_details" not in db.messages[asst1_id]
    assert db.messages[asst1_id]["reasoning"] == "Planning..."
    assert not any(e.get("type") == "reasoning_details" for e in events)


# --- Cancellation & mid-step failure cleanup ---


@pytest.mark.asyncio
async def test_cancel_mid_llm_stream_aborts_immediately_and_preserves_partial():
    """Cancelling while the provider is blocked aborts immediately, closes the generator, and saves partial text."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)
    blocked = asyncio.Event()
    generator_closed = False

    async def hanging_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal generator_closed
        try:
            yield {"type": "token", "content": "Part1"}
            blocked.set()
            await asyncio.sleep(60)
            yield {"type": "token", "content": "Never"}
        finally:
            generator_closed = True

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=hanging_provider))

        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}])
        stream_task = asyncio.create_task(_collect_events(stream_manager.get_stream(msg_id)))

        await asyncio.wait_for(blocked.wait(), timeout=1.0)
        assert stream_manager.cancel_stream(msg_id) is True

        events = await asyncio.wait_for(stream_task, timeout=1.0)

    assert generator_closed is True
    assert not stream_manager.has_active_run(msg_id)
    assert db.messages[msg_id]["status"] == "canceled"
    assert db.messages[msg_id]["content"] == "Part1"
    assert any(e == {"type": "canceled", "message_id": str(msg_id)} for e in events)
    assert events[-1] == {"type": "run_done"}


@pytest.mark.asyncio
async def test_cancel_mid_tool_execution_cancels_only_unfinished_tools():
    """Cancelling during parallel tools marks still-running tools 'canceled', keeps finished tools, and stops the loop."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)
    slow_started = asyncio.Event()

    async def mixed_handler(args: dict) -> ToolResult:
        if args["kind"] == "fast":
            return ToolResult(content="fast-result")
        slow_started.set()
        await asyncio.sleep(60)
        return ToolResult(content="never")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="work", description="Work", parameters={}, handler=mixed_handler))

    provider_calls = 0

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal provider_calls
        provider_calls += 1
        yield {
            "type": "tool_calls",
            "tool_calls": [
                {"id": "c_fast", "type": "function", "function": {"name": "work", "arguments": '{"kind": "fast"}'}},
                {"id": "c_slow", "type": "function", "function": {"name": "work", "arguments": '{"kind": "slow"}'}},
            ],
        }
        yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))

        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Go"}], model="m1", tools=["work"])

        # Deterministically cancel only after the fast tool's 'done' event has been published AND slow has started.
        events: list[dict[str, Any]] = []

        async def consume_and_cancel():
            async for ev in stream_manager.get_stream(asst1_id):
                events.append(ev)
                if ev.get("type") == "done" and ev.get("message_id") != str(asst1_id):
                    await asyncio.wait_for(slow_started.wait(), timeout=1.0)
                    assert stream_manager.cancel_stream(asst1_id) is True

        await asyncio.wait_for(consume_and_cancel(), timeout=1.0)

    assert provider_calls == 1
    fast_id, slow_id = db.created_order
    assert db.messages[fast_id]["status"] == "complete"
    assert db.messages[fast_id]["content"] == "fast-result"
    assert db.messages[slow_id]["status"] == "canceled"
    assert any(e == {"type": "canceled", "message_id": str(slow_id)} for e in events)
    assert events[-1] == {"type": "run_done"}


@pytest.mark.asyncio
async def test_unexpected_error_during_tool_step_cleans_up_pending_tools():
    """A mid-tool-step DB failure leaves the completed assistant intact and marks pending tool rows 'error'."""
    conv_id, asst1_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(asst1_id)

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="echo", description="Echo", parameters={}, handler=AsyncMock(return_value=ToolResult("ok"))))

    async def provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        yield {
            "type": "tool_calls",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "echo", "arguments": "{}"}}],
        }
        yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.tool_registry", test_reg))
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))
        # Fail right after the tool row is created
        stack.enter_context(
            patch("app.core.turn_runner.db_conversations.update_conversation",
                  new_callable=AsyncMock, side_effect=RuntimeError("db down"))
        )

        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Go"}], model="m1", tools=["echo"])
        events = await asyncio.wait_for(_collect_events(stream_manager.get_stream(asst1_id)), timeout=1.0)

    assert not stream_manager.has_active_run(asst1_id)
    (tool_id,) = db.created_order
    assert db.messages[asst1_id]["status"] == "complete"
    assert db.messages[tool_id]["status"] == "error"
    assert db.messages[tool_id]["error_data"]["message"] == "db down"
    assert events[-1] == {"type": "run_done"}


# --- Attachment enrichment ---


@pytest.mark.asyncio
async def test_attachments_deduped_and_enriched_into_history():
    """Duplicate attachment IDs across history are fetched once and injected as raw bytes before calling the provider."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)
    att_id = str(uuid.uuid4())
    blob = b"\x89PNG" + b"\x00" * 8

    history = [
        {"role": "user", "content": "first", "attachments": [
            {"id": att_id, "mime_type": "image/png", "filename": "cat.png", "size": len(blob)}]},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "reuse", "attachments": [
            {"id": att_id, "mime_type": "image/png", "filename": "cat.png", "size": len(blob)}]},
    ]
    captured: dict[str, Any] = {}

    async def provider(h, model=None, parameters=None, tools=None, tool_choice=None):
        captured["history"] = h
        yield {"type": "done", "metadata": {}}

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))
        mock_fetch = stack.enter_context(
            patch("app.core.turn_runner.db_attachments.fetch_attachment_data",
                  new_callable=AsyncMock, return_value={att_id: blob})
        )

        turn_runner.start_turn(conv_id, msg_id, history)
        await asyncio.wait_for(_collect_events(stream_manager.get_stream(msg_id)), timeout=1.0)

    mock_fetch.assert_called_once_with(ids=[uuid.UUID(att_id)])
    assert captured["history"][0]["attachments"][0]["data"] == blob
    assert captured["history"][2]["attachments"][0]["data"] == blob


@pytest.mark.asyncio
async def test_missing_attachment_blob_fails_before_provider():
    """A missing blob fails the assistant row honestly without invoking the provider."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)
    provider_called = False

    async def provider(h, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal provider_called
        provider_called = True
        yield {"type": "done", "metadata": {}}

    history = [{"role": "user", "content": "hi", "attachments": [
        {"id": str(uuid.uuid4()), "mime_type": "image/png", "filename": "cat.png", "size": 4}]}]

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))
        stack.enter_context(
            patch("app.core.turn_runner.db_attachments.fetch_attachment_data", new_callable=AsyncMock, return_value={})
        )

        turn_runner.start_turn(conv_id, msg_id, history)
        await asyncio.wait_for(_collect_events(stream_manager.get_stream(msg_id)), timeout=1.0)

    assert provider_called is False
    assert db.messages[msg_id]["status"] == "error"
    assert "missing from storage" in db.messages[msg_id]["error_data"]["message"]


@pytest.mark.asyncio
async def test_attachment_budget_exceeded_fails_before_db_fetch():
    """Histories exceeding MAX_GENERATION_ATTACHMENT_TOTAL fail before fetching any blobs or calling the provider."""
    conv_id, msg_id = uuid.uuid4(), uuid.uuid4()
    db = FakeDB(msg_id)
    provider_called = False

    async def provider(h, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal provider_called
        provider_called = True
        yield {"type": "done", "metadata": {}}

    history = [{"role": "user", "content": "hi", "attachments": [
        {"id": str(uuid.uuid4()), "mime_type": "image/png", "filename": "big.png", "size": 16}]}]

    with ExitStack() as stack:
        db.patch_runner(stack)
        stack.enter_context(patch("app.core.turn_runner.generate_stream", new=provider))
        mock_fetch = stack.enter_context(
            patch("app.core.turn_runner.db_attachments.fetch_attachment_data", new_callable=AsyncMock)
        )
        stack.enter_context(patch("app.core.turn_runner.MAX_GENERATION_ATTACHMENT_TOTAL", 8))

        turn_runner.start_turn(conv_id, msg_id, history)
        await asyncio.wait_for(_collect_events(stream_manager.get_stream(msg_id)), timeout=1.0)

    assert provider_called is False
    mock_fetch.assert_not_called()
    assert db.messages[msg_id]["status"] == "error"
    assert "generation budget" in db.messages[msg_id]["error_data"]["message"]