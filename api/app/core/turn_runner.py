# Let's just wish for this messy crack to work...

import asyncio
import logging
import time
import uuid
from typing import Any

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
    current_msg_id: uuid.UUID | None = assistant_msg_id
    accumulated_content = ""
    accumulated_reasoning = ""
    history = list(messages_history)
    allowed_tools = set(enabled_tools)

    try:
        tool_schemas = tool_registry.get_openai_schemas(enabled_tools) if enabled_tools else None

        for iteration in range(MAX_TOOL_ITERATIONS + 1):
            accumulated_content = ""
            accumulated_reasoning = ""
            assembled_tool_calls: list[dict[str, Any]] | None = None
            start_time = time.time()

            await db_messages.update_message(current_msg_id, status="streaming")
            logger.info("Stream generation started for message %s (iteration %d)", current_msg_id, iteration)

            if iteration == 0:
                await _enrich_attachments(history, current_msg_id)

            if run.cancel_requested:
                await db_messages.update_message(
                    current_msg_id,
                    status="canceled",
                    content=accumulated_content,
                    reasoning=accumulated_reasoning,
                )
                stream_manager.publish(run, {
                    "type": "canceled",
                    "message_id": str(current_msg_id),
                })
                return

            # Keep tools identical on the final iteration to preserve prompt cache,
            # but constrain decoding with tool_choice="none" so the model wraps up.
            is_final_pass = bool(tool_schemas) and iteration == MAX_TOOL_ITERATIONS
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
            try:
                async for event in stream_gen:
                    if run.cancel_requested:
                        await db_messages.update_message(
                            current_msg_id,
                            status="canceled",
                            content=accumulated_content,
                            reasoning=accumulated_reasoning,
                        )
                        stream_manager.publish(run, {
                            "type": "canceled",
                            "message_id": str(current_msg_id),
                        })
                        return

                    event_type = event.get("type")

                    if event_type == "token":
                        content = event.get("content", "")
                        accumulated_content += content
                        stream_manager.publish(run, {
                            "type": "token",
                            "message_id": str(current_msg_id),
                            "content": content,
                        })

                    elif event_type == "reasoning":
                        content = event.get("content", "")
                        accumulated_reasoning += content
                        stream_manager.publish(run, {
                            "type": "reasoning",
                            "message_id": str(current_msg_id),
                            "content": content,
                        })

                    elif event_type == "tool_calls":
                        assembled_tool_calls = event["tool_calls"]
                        stream_manager.publish(run, {
                            "type": "tool_calls",
                            "message_id": str(current_msg_id),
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

                        await db_messages.update_message(current_msg_id, **update_kwargs)
                        stream_manager.publish(run, {
                            "type": "done",
                            "message_id": str(current_msg_id),
                            "metadata": metadata,
                        })
                        break

                    elif event_type == "error":
                        error_data = event.get("error_data", {})
                        await db_messages.update_message(
                            current_msg_id,
                            status="error",
                            content=accumulated_content,
                            reasoning=accumulated_reasoning,
                            error_data=error_data,
                        )
                        stream_manager.publish(run, {
                            "type": "error",
                            "message_id": str(current_msg_id),
                            "error_data": error_data,
                        })
                        return
            finally:
                await stream_gen.aclose()

            if run.cancel_requested or not assembled_tool_calls or is_final_pass:
                return

            # Current assistant message is already committed as 'complete';
            # clear current_msg_id so a later step failure cannot overwrite it.
            parent_id = current_msg_id
            current_msg_id = None

            # Append completed assistant message to in-memory history
            history.append({
                "role": "assistant",
                "content": accumulated_content,
                "tool_calls": assembled_tool_calls,
            })

            # Create all tool rows up front, chained linearly in tool_calls order
            tool_entries: list[tuple[uuid.UUID, dict[str, Any]]] = []
            for tc in assembled_tool_calls:
                fn = tc.get("function") or {}
                tool_name = fn.get("name", "")
                tool_msg_id = await db_messages.create_message(
                    conversation_id=conversation_id,
                    role="tool",
                    parent_id=parent_id,
                    content=None,
                    tool_call_id=tc["id"],
                    status="pending",
                    creation_data={"source": "tool", "tool_name": tool_name},
                )
                stream_manager.register_message(run, tool_msg_id)
                tool_record = await db_messages.fetch_message(tool_msg_id)
                if tool_record:
                    stream_manager.publish(run, {
                        "type": "message_created",
                        "message": MessageResponse.model_validate(tool_record).model_dump(mode="json"),
                    })
                tool_entries.append((tool_msg_id, tc))
                parent_id = tool_msg_id

            await db_conversations.update_conversation(conversation_id, active_leaf_id=parent_id)
            await db_conversations.touch_conversation(conversation_id)

            # Execute all tool calls concurrently, racing completion against cancellation
            tool_tasks: list[asyncio.Task[str]] = []
            task_to_msg_id: dict[asyncio.Task[str], uuid.UUID] = {}
            for tool_msg_id, tc in tool_entries:
                fn = tc.get("function") or {}
                task = asyncio.create_task(
                    _run_single_tool(
                        run,
                        tool_msg_id,
                        fn.get("name", ""),
                        fn.get("arguments", ""),
                        allowed_tools,
                    )
                )
                tool_tasks.append(task)
                task_to_msg_id[task] = tool_msg_id

            all_tools = asyncio.gather(*tool_tasks)
            cancel_waiter = asyncio.create_task(run.cancel_event.wait())
            try:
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
                            tid = task_to_msg_id[t]
                            await db_messages.update_message(tid, status="canceled", content="")
                            stream_manager.publish(run, {
                                "type": "canceled",
                                "message_id": str(tid),
                            })
                    return

                tool_contents = await all_tools
            finally:
                cancel_waiter.cancel()
                for t in tool_tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tool_tasks, cancel_waiter, all_tools, return_exceptions=True)

            if run.cancel_requested:
                return

            for (_, tc), tool_content in zip(tool_entries, tool_contents):
                history.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": tool_content,
                })

            # Create the follow-up assistant row for the next iteration
            next_creation_data: dict[str, Any] = {
                "source": "model",
                "model": model,
                "parameters": parameters or {},
            }
            if enabled_tools:
                next_creation_data["tools"] = enabled_tools

            next_msg_id = await db_messages.create_message(
                conversation_id=conversation_id,
                role="assistant",
                parent_id=parent_id,
                content=None,
                status="pending",
                creation_data=next_creation_data,
            )
            await db_conversations.update_conversation(conversation_id, active_leaf_id=next_msg_id)
            await db_conversations.touch_conversation(conversation_id)

            stream_manager.register_message(run, next_msg_id)
            next_record = await db_messages.fetch_message(next_msg_id)
            if next_record:
                stream_manager.publish(run, {
                    "type": "message_created",
                    "message": MessageResponse.model_validate(next_record).model_dump(mode="json"),
                })

            current_msg_id = next_msg_id

    except Exception as e:
        logger.error("Unexpected error in turn execution for %s: %s", current_msg_id, e)
        if current_msg_id is not None:
            error_data = {"message": str(e), "type": type(e).__name__}
            await db_messages.update_message(
                current_msg_id,
                status="error",
                content=accumulated_content,
                reasoning=accumulated_reasoning,
                error_data=error_data,
            )
            stream_manager.publish(run, {
                "type": "error",
                "message_id": str(current_msg_id),
                "error_data": error_data,
            })

    finally:
        stream_manager.publish(run, {"type": "run_done"})
        stream_manager.close_run(run)
        logger.info("Turn cleaned up for initial message %s", assistant_msg_id)