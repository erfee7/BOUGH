import asyncio
import uuid
import pytest

from app.core import stream_manager
from app.core.stream_manager import _active_runs


async def collect_events(stream_gen):
    """Helper to consume an async generator into a list."""
    events = []
    async for event in stream_gen:
        events.append(event)
    return events

@pytest.mark.asyncio
async def test_run_lifecycle_and_register_message():
    """create_run, register_message, has_active_run, and close_run manage _active_runs cleanly."""
    msg1 = uuid.uuid4()
    msg2 = uuid.uuid4()

    run = stream_manager.create_run(msg1)
    assert stream_manager.has_active_run(msg1) is True
    assert stream_manager.has_active_run(msg2) is False

    stream_manager.register_message(run, msg2)
    assert stream_manager.has_active_run(msg2) is True
    assert _active_runs[msg1] is _active_runs[msg2]

    stream_manager.close_run(run)
    assert stream_manager.has_active_run(msg1) is False
    assert stream_manager.has_active_run(msg2) is False


@pytest.mark.asyncio
async def test_catch_up_and_live_fanout_multiple_clients():
    """Concurrent and staggered late listeners each get accurate atomic catch-up plus live events."""
    msg_id = uuid.uuid4()
    mid = str(msg_id)
    run = stream_manager.create_run(msg_id)

    try:
        stream_manager.publish(run, {"type": "reasoning", "message_id": mid, "content": "A"})
        stream_manager.publish(run, {"type": "token", "message_id": mid, "content": "1"})

        # Two clients join together after "1" / "A"
        task1 = asyncio.create_task(collect_events(stream_manager.get_stream(msg_id)))
        task2 = asyncio.create_task(collect_events(stream_manager.get_stream(msg_id)))
        await asyncio.sleep(0)

        stream_manager.publish(run, {"type": "reasoning", "message_id": mid, "content": "B"})
        stream_manager.publish(run, {"type": "token", "message_id": mid, "content": "2"})

        # A third client joins later and should catch up "12" / "AB"
        task3 = asyncio.create_task(collect_events(stream_manager.get_stream(msg_id)))
        await asyncio.sleep(0)

        stream_manager.publish(run, {"type": "token", "message_id": mid, "content": "3"})
        stream_manager.publish(run, {"type": "done", "message_id": mid, "metadata": {}})
        stream_manager.publish(run, {"type": "run_done"})
        stream_manager.close_run(run)

        events1, events2, events3 = await asyncio.gather(task1, task2, task3)

        expected_early = [
            {"type": "catch_up", "message_id": mid, "content": "1", "reasoning": "A"},
            {"type": "reasoning", "message_id": mid, "content": "B"},
            {"type": "token", "message_id": mid, "content": "2"},
            {"type": "token", "message_id": mid, "content": "3"},
            {"type": "done", "message_id": mid, "metadata": {}},
            {"type": "run_done"},
        ]
        assert events1 == expected_early
        assert events2 == expected_early
        assert events3 == [
            {"type": "catch_up", "message_id": mid, "content": "12", "reasoning": "AB"},
            {"type": "token", "message_id": mid, "content": "3"},
            {"type": "done", "message_id": mid, "metadata": {}},
            {"type": "run_done"},
        ]
    finally:
        stream_manager.close_run(run)

@pytest.mark.asyncio
async def test_done_clears_catch_up_buffer():
    """Once a message finishes, its buffer is cleared so later reconnectors don't get stale catch-up."""
    msg1 = uuid.uuid4()
    msg2 = uuid.uuid4()
    run = stream_manager.create_run(msg1)
    stream_manager.register_message(run, msg2)

    try:
        stream_manager.publish(run, {"type": "token", "message_id": str(msg1), "content": "first"})
        stream_manager.publish(run, {"type": "done", "message_id": str(msg1), "metadata": {}})
        stream_manager.publish(run, {"type": "token", "message_id": str(msg2), "content": "second"})

        # Connect via msg1 (already complete) — should still attach to the active run and catch up msg2 only
        gen = stream_manager.get_stream(msg1)

        async def finish():
            await asyncio.sleep(0.02)
            stream_manager.publish(run, {"type": "run_done"})
            stream_manager.close_run(run)

        _, events = await asyncio.gather(finish(), collect_events(gen))
        assert events == [
            {"type": "done", "message_id": str(msg1), "metadata": {}, "content": "first"},
            {"type": "catch_up", "message_id": str(msg2), "content": "second", "reasoning": ""},
            {"type": "run_done"},
        ]
    finally:
        stream_manager.close_run(run)


@pytest.mark.asyncio
async def test_cancel_stream_sets_flag_and_event():
    """cancel_stream flips cancel_requested and sets cancel_event idempotently."""
    msg1 = uuid.uuid4()
    msg2 = uuid.uuid4()
    run = stream_manager.create_run(msg1)
    stream_manager.register_message(run, msg2)

    try:
        assert run.cancel_event.is_set() is False
        assert stream_manager.cancel_stream(msg2) is True
        assert run.cancel_requested is True
        assert run.cancel_event.is_set() is True
        # Idempotent second call returns False
        assert stream_manager.cancel_stream(msg1) is False
    finally:
        stream_manager.close_run(run)


@pytest.mark.asyncio
async def test_get_stream_unknown_message_returns_immediately():
    """Listening to a non-existent run yields nothing."""
    events = await collect_events(stream_manager.get_stream(uuid.uuid4()))
    assert events == []

@pytest.mark.asyncio
async def test_milestones_replay_before_catch_up_and_live_events():
    """Late joiners receive prior milestones in order, then active catch-up, then live events."""
    asst1 = uuid.uuid4()
    tool1 = uuid.uuid4()
    asst2 = uuid.uuid4()
    run = stream_manager.create_run(asst1)

    try:
        # Live client connects from the start
        live_task = asyncio.create_task(collect_events(stream_manager.get_stream(asst1)))
        await asyncio.sleep(0)

        # Step 1: assistant_1 streams, emits tool_calls, finishes
        tc_payload = [{"id": "call_1", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]
        stream_manager.publish(run, {"type": "reasoning", "message_id": str(asst1), "content": "thinking"})
        stream_manager.publish(run, {"type": "token", "message_id": str(asst1), "content": "checking"})
        stream_manager.publish(run, {"type": "tool_calls", "message_id": str(asst1), "tool_calls": tc_payload})
        stream_manager.publish(run, {"type": "done", "message_id": str(asst1), "metadata": {"tokens": 10}})

        # Step 2: tool_1 created and finishes with its own content
        stream_manager.register_message(run, tool1)
        tool_msg = {"id": str(tool1), "role": "tool", "status": "pending"}
        stream_manager.publish(run, {"type": "message_created", "message": tool_msg})
        stream_manager.publish(run, {"type": "done", "message_id": str(tool1), "content": "search result", "metadata": {}})

        # Step 3: assistant_2 created and starts streaming
        stream_manager.register_message(run, asst2)
        asst2_msg = {"id": str(asst2), "role": "assistant", "status": "pending"}
        stream_manager.publish(run, {"type": "message_created", "message": asst2_msg})
        stream_manager.publish(run, {"type": "token", "message_id": str(asst2), "content": "Hello "})

        # Late client joins mid-assistant_2
        late_task = asyncio.create_task(collect_events(stream_manager.get_stream(asst1)))
        await asyncio.sleep(0)

        # Live tail
        stream_manager.publish(run, {"type": "token", "message_id": str(asst2), "content": "world"})
        stream_manager.publish(run, {"type": "done", "message_id": str(asst2), "metadata": {}})
        stream_manager.publish(run, {"type": "run_done"})
        stream_manager.close_run(run)

        live_events, late_events = await asyncio.gather(live_task, late_task)

        # Live client received the lean done event (no duplicated buffered text)
        asst1_live_done = next(e for e in live_events if e.get("type") == "done" and e.get("message_id") == str(asst1))
        assert "content" not in asst1_live_done
        assert "reasoning" not in asst1_live_done

        # Late client gets milestones -> catch_up -> live tail in exact order
        assert late_events == [
            {"type": "tool_calls", "message_id": str(asst1), "tool_calls": tc_payload},
            {"type": "done", "message_id": str(asst1), "metadata": {"tokens": 10}, "content": "checking", "reasoning": "thinking"},
            {"type": "message_created", "message": tool_msg},
            {"type": "done", "message_id": str(tool1), "content": "search result", "metadata": {}},
            {"type": "message_created", "message": asst2_msg},
            {"type": "catch_up", "message_id": str(asst2), "content": "Hello ", "reasoning": ""},
            {"type": "token", "message_id": str(asst2), "content": "world"},
            {"type": "done", "message_id": str(asst2), "metadata": {}},
            {"type": "run_done"},
        ]
    finally:
        stream_manager.close_run(run)