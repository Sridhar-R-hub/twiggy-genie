"""Preserve safe agent failures across the official MCP client's task groups."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import anyio

from backend.app.agent.contracts import ChatMessage
from backend.app.agent.mcp_client import connected_mcp, tool_call
from backend.app.agent.orchestrator import run_turn
from backend.app.agent.provider import AgentError

logger = logging.getLogger(__name__)


async def stream_turn(
    app: Any,
    authorization: str,
    host: str,
    messages: list[ChatMessage],
    generate: Callable[..., Awaitable[dict]],
    max_calls: int,
    timeout_seconds: float,
) -> AsyncIterator[dict]:
    """Keep the entire turn bounded and report a single terminal outcome."""
    yield {"type": "status", "text": "Genie is reviewing your request."}
    stage = "MCP initialization"
    failure = None
    terminal = None
    try:
        with anyio.fail_after(timeout_seconds):
            async with connected_mcp(app, authorization, host) as session:

                async def invoke(name: str, args: dict) -> dict:
                    return await tool_call(session, name, args)

                stage = "model/tool orchestration"
                try:
                    async for event in run_turn(messages, generate, invoke, max_calls):
                        if event["type"] == "done":
                            terminal = event
                        else:
                            yield event
                except AgentError as exc:
                    # Catch here: letting it escape the MCP client's AnyIO task
                    # groups wraps it in ExceptionGroup and loses the public category.
                    failure = str(exc)
                stage = "MCP session cleanup"
    except TimeoutError:
        failure = "Genie exceeded the overall turn time limit."
    except AgentError as exc:
        failure = str(exc)
    except Exception as exc:
        # Do not log exception contents or traceback: they may contain credentials.
        logger.warning("Genie failed stage=%s type=%s", stage, type(exc).__name__)
        if failure is None:
            failure = f"Genie failed during {stage}."

    if failure is not None:
        yield {"type": "error", "message": failure}
    elif terminal is None:
        yield {"type": "error", "message": "Genie stream ended without completion."}
    else:
        # Do not emit success until the official client has closed successfully.
        yield terminal
