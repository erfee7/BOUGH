import asyncio
import uuid
from datetime import datetime, timezone
import pytest
from unittest.mock import patch, AsyncMock

from app.core import turn_runner, stream_manager
from app.tools.base import Tool, ToolResult
from app.tools.registry import ToolRegistry

MOCK_METADATA = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}

def _fake_db_record(msg_id: uuid.UUID, role: str, parent_id: uuid.UUID | None, **extra) -> dict:
    return {
        "id": msg_id,
        "parent_id": parent_id,
        "role": role,
        "content": extra.get("content"),
        "reasoning": None,
        "attachments": [],
        "tool_calls": extra.get("tool_calls"),
        "tool_call_id": extra.get("tool_call_id"),
        "status": extra.get("status", "pending"),
        "error_data": None,
        "creation_data": extra.get("creation_data"),
        "metadata": None,
        "created_at": datetime.now(timezone.utc),
    }

async def _collect_events(gen):
    events = []
    async for ev in gen:
        events.append(ev)
    return events

@pytest.mark.asyncio
async def test_single_step_turn_success_and_db_save():
    """Plain non-tool turn forwards model/parameters, streams tokens, saves DB with generation_time, and skips blob fetch."""
    conv_id = uuid.uuid4()
    msg_id = uuid.uuid4()

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        assert model == "m1"
        assert parameters == {"temperature": 0.2}
        assert tools is None
        assert tool_choice is None
        yield {"type": "reasoning", "content": "A"}
        yield {"type": "token", "content": "Hello"}
        await asyncio.sleep(0.02)
        yield {"type": "token", "content": " world"}
        yield {"type": "done", "metadata": dict(MOCK_METADATA)}

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.db_attachments.fetch_attachment_data", new_callable=AsyncMock) as mock_fetch, \
         patch("app.core.turn_runner.generate_stream", new=mock_provider):
        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}], model="m1", parameters={"temperature": 0.2})
        events = await _collect_events(stream_manager.get_stream(msg_id))

    assert not stream_manager.has_active_run(msg_id)
    mock_fetch.assert_not_called()
    mock_update.assert_any_call(msg_id, status="streaming")

    types = [e["type"] for e in events]
    assert types == ["reasoning", "token", "token", "done", "run_done"]
    assert all(e["message_id"] == str(msg_id) for e in events if e["type"] != "run_done")

    complete_calls = [c for c in mock_update.call_args_list if c.kwargs.get("status") == "complete"]
    assert len(complete_calls) == 1
    assert complete_calls[0].kwargs["content"] == "Hello world"
    assert complete_calls[0].kwargs["reasoning"] == "A"
    assert "generation_time" in complete_calls[0].kwargs["metadata"]["server_metrics"]

@pytest.mark.asyncio
async def test_provider_error_saves_partial():
    """A provider error event mid-stream saves partial content/reasoning and error_data to DB."""
    conv_id = uuid.uuid4()
    msg_id = uuid.uuid4()
    error_data = {"message": "API Failed", "type": "APIError"}

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        yield {"type": "reasoning", "content": "Part"}
        yield {"type": "token", "content": "Partial"}
        yield {"type": "error", "error_data": error_data}

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.generate_stream", new=mock_provider):
        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}])
        events = await _collect_events(stream_manager.get_stream(msg_id))

    assert not stream_manager.has_active_run(msg_id)
    mock_update.assert_any_call(
        msg_id,
        status="error",
        content="Partial",
        reasoning="Part",
        error_data=error_data,
    )
    assert any(e == {"type": "error", "message_id": str(msg_id), "error_data": error_data} for e in events)
    assert events[-1] == {"type": "run_done"}

@pytest.mark.asyncio
async def test_multi_step_parallel_tool_loop():
    """Parallel tool calls execute concurrently, chain in original order, and feed into follow-up LLM call."""
    conv_id = uuid.uuid4()
    asst1_id = uuid.uuid4()
    created_records: dict[uuid.UUID, dict] = {}
    created_order: list[uuid.UUID] = []

    async def fake_create_message(**kwargs):
        mid = uuid.uuid4()
        created_records[mid] = _fake_db_record(mid, **kwargs)
        created_order.append(mid)
        return mid

    async def fake_fetch_message(mid):
        return created_records.get(mid)

    # Tool B finishes faster than Tool A to prove deterministic ordering
    async def search_handler(args: dict) -> ToolResult:
        q = args["q"]
        await asyncio.sleep(0.05 if q == "A" else 0.01)
        return ToolResult(content=f"result-{q}")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="search", description="Search", parameters={}, handler=search_handler))

    call_count = 0
    seen_histories: list[list[dict]] = []

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal call_count
        call_count += 1
        seen_histories.append(list(history))
        if call_count == 1:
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

    with patch("app.core.turn_runner.tool_registry", test_reg), \
         patch("app.core.turn_runner.generate_stream", new=mock_provider), \
         patch("app.core.turn_runner.db_messages.create_message", side_effect=fake_create_message), \
         patch("app.core.turn_runner.db_messages.fetch_message", side_effect=fake_fetch_message), \
         patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock), \
         patch("app.core.turn_runner.db_conversations.update_conversation", new_callable=AsyncMock), \
         patch("app.core.turn_runner.db_conversations.touch_conversation", new_callable=AsyncMock):
        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Compare"}], model="m1", tools=["search"])
        events = await _collect_events(stream_manager.get_stream(asst1_id))

    assert call_count == 2
    assert len(created_order) == 3
    t1_id, t2_id, asst2_id = created_order
    assert created_records[t1_id]["parent_id"] == asst1_id
    assert created_records[t2_id]["parent_id"] == t1_id
    assert created_records[asst2_id]["parent_id"] == t2_id

    assert [m["role"] for m in seen_histories[1]] == ["user", "assistant", "tool", "tool"]
    assert seen_histories[1][2] == {"role": "tool", "tool_call_id": "c1", "content": "result-A"}
    assert seen_histories[1][3] == {"role": "tool", "tool_call_id": "c2", "content": "result-B"}

    created_events = [e for e in events if e["type"] == "message_created"]
    assert [e["message"]["id"] for e in created_events] == [str(t1_id), str(t2_id), str(asst2_id)]
    assert events[-1] == {"type": "run_done"}

@pytest.mark.asyncio
async def test_tool_error_and_disallowed_tool_still_continue_loop():
    """Tool errors and hallucinated disallowed tools record status='error' and feed back to the LLM."""
    conv_id = uuid.uuid4()
    asst1_id = uuid.uuid4()

    async def fail_handler(args: dict) -> ToolResult:
        return ToolResult(content="HTTP 404", is_error=True)

    async def secret_handler(args: dict) -> ToolResult:
        return ToolResult(content="should never run")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="fetch", description="Fetch", parameters={}, handler=fail_handler))
    test_reg.register(Tool(name="shell", description="Shell", parameters={}, handler=secret_handler))

    call_count = 0
    seen_histories: list[list[dict]] = []

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal call_count
        call_count += 1
        seen_histories.append(list(history))
        if call_count == 1:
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

    async def fake_create(**kwargs):
        return uuid.uuid4()

    with patch("app.core.turn_runner.tool_registry", test_reg), \
         patch("app.core.turn_runner.generate_stream", new=mock_provider), \
         patch("app.core.turn_runner.db_messages.create_message", side_effect=fake_create), \
         patch("app.core.turn_runner.db_messages.fetch_message", new_callable=AsyncMock, return_value=None), \
         patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.db_conversations.update_conversation", new_callable=AsyncMock), \
         patch("app.core.turn_runner.db_conversations.touch_conversation", new_callable=AsyncMock):
        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Try"}], model="m1", tools=["fetch"])
        await _collect_events(stream_manager.get_stream(asst1_id))

    assert call_count == 2
    assert seen_histories[1][2]["content"] == "HTTP 404"
    assert "not enabled" in seen_histories[1][3]["content"]
    error_updates = [c for c in mock_update.call_args_list if c.kwargs.get("status") == "error"]
    assert len(error_updates) == 2

@pytest.mark.asyncio
async def test_max_tool_iterations_forces_tool_choice_none():
    """On the final iteration, tools stay intact (preserving cache) and tool_choice='none' wraps up."""
    conv_id = uuid.uuid4()
    asst1_id = uuid.uuid4()

    async def echo_handler(args: dict) -> ToolResult:
        return ToolResult(content="ok")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="echo", description="Echo", parameters={}, handler=echo_handler))

    calls_seen: list[tuple[object, object]] = []

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        calls_seen.append((tools, tool_choice))
        if tool_choice != "none":
            yield {
                "type": "tool_calls",
                "tool_calls": [{"id": f"c{len(calls_seen)}", "type": "function", "function": {"name": "echo", "arguments": "{}"}}],
            }
            yield {"type": "done", "metadata": {}}
        else:
            yield {"type": "token", "content": "Summary"}
            yield {"type": "done", "metadata": {}}

    with patch("app.core.turn_runner.MAX_TOOL_ITERATIONS", 2), \
         patch("app.core.turn_runner.tool_registry", test_reg), \
         patch("app.core.turn_runner.generate_stream", new=mock_provider), \
         patch("app.core.turn_runner.db_messages.create_message", new_callable=AsyncMock, side_effect=lambda **kw: uuid.uuid4()), \
         patch("app.core.turn_runner.db_messages.fetch_message", new_callable=AsyncMock, return_value=None), \
         patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock), \
         patch("app.core.turn_runner.db_conversations.update_conversation", new_callable=AsyncMock), \
         patch("app.core.turn_runner.db_conversations.touch_conversation", new_callable=AsyncMock):
        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Loop"}], model="m1", tools=["echo"])
        await _collect_events(stream_manager.get_stream(asst1_id))

    # 2 normal iterations + 1 final pass with tools preserved and tool_choice='none'
    assert len(calls_seen) == 3
    assert all(tools is not None for tools, _ in calls_seen)
    assert [tc for _, tc in calls_seen] == [None, None, "none"]

@pytest.mark.asyncio
async def test_cancel_mid_llm_stream_saves_partial_and_closes_generator():
    """Cancelling mid-LLM stream saves partial text as 'canceled' and closes the provider generator."""
    conv_id = uuid.uuid4()
    msg_id = uuid.uuid4()
    chunk_emitted = asyncio.Event()
    generator_closed = False

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal generator_closed
        try:
            yield {"type": "token", "content": "Part1"}
            chunk_emitted.set()
            await asyncio.sleep(0.1)
            yield {"type": "token", "content": "Part2"}
            yield {"type": "done", "metadata": {}}
        finally:
            generator_closed = True

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.generate_stream", new=mock_provider):
        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}])
        stream_task = asyncio.create_task(_collect_events(stream_manager.get_stream(msg_id)))

        await asyncio.wait_for(chunk_emitted.wait(), timeout=1.0)
        assert stream_manager.cancel_stream(msg_id) is True

        events = await asyncio.wait_for(stream_task, timeout=1.0)

    assert generator_closed is True
    mock_update.assert_any_call(msg_id, status="canceled", content="Part1", reasoning="")
    assert any(e == {"type": "canceled", "message_id": str(msg_id)} for e in events)
    assert events[-1] == {"type": "run_done"}

@pytest.mark.asyncio
async def test_cancel_mid_tool_execution_cancels_pending_and_keeps_finished():
    """Cancelling during parallel tools marks still-running tools 'canceled' and stops the loop."""
    conv_id = uuid.uuid4()
    asst1_id = uuid.uuid4()
    slow_started = asyncio.Event()
    fast_done = asyncio.Event()

    async def mixed_handler(args: dict) -> ToolResult:
        if args["kind"] == "fast":
            fast_done.set()
            return ToolResult(content="fast-result")
        slow_started.set()
        await asyncio.sleep(60)
        return ToolResult(content="never")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="work", description="Work", parameters={}, handler=mixed_handler))

    provider_calls = 0

    async def mock_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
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

    created_ids: list[uuid.UUID] = []

    async def fake_create(**kwargs):
        mid = uuid.uuid4()
        created_ids.append(mid)
        return mid

    with patch("app.core.turn_runner.tool_registry", test_reg), \
         patch("app.core.turn_runner.generate_stream", new=mock_provider), \
         patch("app.core.turn_runner.db_messages.create_message", side_effect=fake_create), \
         patch("app.core.turn_runner.db_messages.fetch_message", new_callable=AsyncMock, return_value=None), \
         patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.db_conversations.update_conversation", new_callable=AsyncMock), \
         patch("app.core.turn_runner.db_conversations.touch_conversation", new_callable=AsyncMock):
        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Go"}], model="m1", tools=["work"])
        stream_task = asyncio.create_task(_collect_events(stream_manager.get_stream(asst1_id)))

        await asyncio.wait_for(fast_done.wait(), timeout=1.0)
        await asyncio.wait_for(slow_started.wait(), timeout=1.0)
        await asyncio.sleep(0.02)
        assert stream_manager.cancel_stream(asst1_id) is True

        events = await asyncio.wait_for(stream_task, timeout=1.0)

    assert provider_calls == 1
    assert len(created_ids) == 2
    fast_id, slow_id = created_ids
    mock_update.assert_any_call(slow_id, status="canceled", content="")
    assert any(e.get("type") == "canceled" and e.get("message_id") == str(slow_id) for e in events)
    assert any(e.get("type") == "done" and e.get("message_id") == str(fast_id) for e in events)
    assert not any(e.get("type") == "canceled" and e.get("message_id") == str(fast_id) for e in events)

# --- Attachment loading tests ---

@pytest.mark.asyncio
async def test_turn_loads_and_enriches_attachment_blobs():
    """Attachment ids are deduped, fetched once, and enriched with raw bytes before hitting the provider."""
    conv_id = uuid.uuid4()
    message_id = uuid.uuid4()
    att_id = str(uuid.uuid4())
    blob = b"\x89PNG" + b"\x00" * 8

    history = [
        {"role": "user", "content": "first", "attachments": [
            {"id": att_id, "mime_type": "image/png", "filename": "cat.png", "size": len(blob)}]},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "forked reuse", "attachments": [
            {"id": att_id, "mime_type": "image/png", "filename": "cat.png", "size": len(blob)}]},
    ]

    captured = {}

    async def capturing_mock(h, model=None, parameters=None, tools=None, tool_choice=None):
        captured["history"] = h
        yield {"type": "done", "metadata": {}}

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock), \
         patch("app.core.turn_runner.generate_stream", new=capturing_mock), \
         patch("app.core.turn_runner.db_attachments.fetch_attachment_data",
               new_callable=AsyncMock, return_value={att_id: blob}) as mock_fetch:
        turn_runner.start_turn(conv_id, message_id, history)
        await _collect_events(stream_manager.get_stream(message_id))

        mock_fetch.assert_called_once()
        assert mock_fetch.call_args.kwargs["ids"] == [uuid.UUID(att_id)]
        assert captured["history"][0]["attachments"][0]["data"] == blob
        assert captured["history"][2]["attachments"][0]["data"] == blob


@pytest.mark.asyncio
async def test_turn_missing_blob_fails_honest():
    """A blob absent from storage fails the turn honestly; provider is never called."""
    conv_id = uuid.uuid4()
    message_id = uuid.uuid4()
    history = [{"role": "user", "content": "hi", "attachments": [
        {"id": str(uuid.uuid4()), "mime_type": "image/png", "filename": "cat.png", "size": 4}]}]

    provider_called = False

    async def never_called_mock(h, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal provider_called
        provider_called = True
        yield {"type": "done", "metadata": {}}

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.generate_stream", new=never_called_mock), \
         patch("app.core.turn_runner.db_attachments.fetch_attachment_data", new_callable=AsyncMock, return_value={}):
        turn_runner.start_turn(conv_id, message_id, history)
        await _collect_events(stream_manager.get_stream(message_id))

    assert provider_called is False
    error_calls = [c for c in mock_update.call_args_list if c.kwargs.get("status") == "error"]
    assert len(error_calls) == 1
    assert "missing from storage" in error_calls[0].kwargs["error_data"]["message"]

@pytest.mark.asyncio
async def test_turn_attachment_budget_guard():
    """Histories whose snapshot sizes exceed the total budget fail before any blob fetch."""
    conv_id = uuid.uuid4()
    message_id = uuid.uuid4()
    history = [{"role": "user", "content": "hi", "attachments": [
        {"id": str(uuid.uuid4()), "mime_type": "image/png", "filename": "big.png", "size": 16}]}]

    provider_called = False

    async def never_called_mock(h, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal provider_called
        provider_called = True
        yield {"type": "done", "metadata": {}}

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.generate_stream", new=never_called_mock), \
         patch("app.core.turn_runner.db_attachments.fetch_attachment_data", new_callable=AsyncMock) as mock_fetch, \
         patch("app.core.turn_runner.MAX_GENERATION_ATTACHMENT_TOTAL", 8):
        turn_runner.start_turn(conv_id, message_id, history)
        await _collect_events(stream_manager.get_stream(message_id))

    assert provider_called is False
    mock_fetch.assert_not_called()
    error_calls = [c for c in mock_update.call_args_list if c.kwargs.get("status") == "error"]
    assert len(error_calls) == 1
    assert "generation budget" in error_calls[0].kwargs["error_data"]["message"]


@pytest.mark.asyncio
async def test_cancel_during_slow_ttft_aborts_immediately():
    """Cancelling while waiting for the first token aborts immediately and closes the generator."""
    conv_id = uuid.uuid4()
    msg_id = uuid.uuid4()
    provider_entered = asyncio.Event()
    generator_closed = False

    async def slow_ttft_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        nonlocal generator_closed
        provider_entered.set()
        try:
            await asyncio.sleep(60)
            yield {"type": "token", "content": "never"}
        finally:
            generator_closed = True

    with patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update, \
         patch("app.core.turn_runner.generate_stream", new=slow_ttft_provider):
        turn_runner.start_turn(conv_id, msg_id, [{"role": "user", "content": "Hi"}])
        stream_task = asyncio.create_task(_collect_events(stream_manager.get_stream(msg_id)))

        await asyncio.wait_for(provider_entered.wait(), timeout=1.0)
        assert stream_manager.cancel_stream(msg_id) is True

        events = await asyncio.wait_for(stream_task, timeout=1.0)

    assert generator_closed is True
    mock_update.assert_any_call(msg_id, status="canceled", content="", reasoning="")
    assert any(e == {"type": "canceled", "message_id": str(msg_id)} for e in events)
    assert events[-1] == {"type": "run_done"}


@pytest.mark.asyncio
async def test_final_pass_ignores_stubborn_tool_calls():
    """If a model ignores tool_choice='none' on the final pass, tool_calls are dropped so the leaf stays valid."""
    conv_id = uuid.uuid4()
    asst1_id = uuid.uuid4()

    async def echo_handler(args: dict) -> ToolResult:
        return ToolResult(content="ok")

    test_reg = ToolRegistry()
    test_reg.register(Tool(name="echo", description="Echo", parameters={}, handler=echo_handler))

    async def stubborn_provider(history, model=None, parameters=None, tools=None, tool_choice=None):
        yield {"type": "token", "content": "Done anyway"}
        yield {
            "type": "tool_calls",
            "tool_calls": [{"id": "c_bad", "type": "function", "function": {"name": "echo", "arguments": "{}"}}],
        }
        yield {"type": "done", "metadata": {}}

    with patch("app.core.turn_runner.MAX_TOOL_ITERATIONS", 0), \
         patch("app.core.turn_runner.tool_registry", test_reg), \
         patch("app.core.turn_runner.generate_stream", new=stubborn_provider), \
         patch("app.core.turn_runner.db_messages.create_message", new_callable=AsyncMock) as mock_create, \
         patch("app.core.turn_runner.db_messages.update_message", new_callable=AsyncMock) as mock_update:
        turn_runner.start_turn(conv_id, asst1_id, [{"role": "user", "content": "Loop"}], model="m1", tools=["echo"])
        events = await _collect_events(stream_manager.get_stream(asst1_id))

    mock_create.assert_not_called()
    assert not any(e.get("type") == "tool_calls" for e in events)
    complete_calls = [c for c in mock_update.call_args_list if c.kwargs.get("status") == "complete"]
    assert len(complete_calls) == 1
    assert "tool_calls" not in complete_calls[0].kwargs