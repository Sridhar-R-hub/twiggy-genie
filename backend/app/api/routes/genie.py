"""Streaming conversational route and explicit human-action MCP bridge."""

import json
from collections.abc import AsyncIterator

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend.app.agent.contracts import ActionRequest, ChatRequest
from backend.app.agent.mcp_client import connected_mcp, tool_call
from backend.app.agent.provider import GeminiProvider
from backend.app.agent.streaming import stream_turn
from backend.app.api.dependencies import CurrentUser
from backend.app.core.exceptions import ApplicationError

router = APIRouter(prefix="/api/genie", tags=["genie"])
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def transport(request: Request) -> tuple[str, str]:
    settings = request.app.state.settings
    if not settings.mcp_enabled:
        raise ApplicationError("MCP is disabled.", status_code=503, code="mcp_disabled")
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise ApplicationError(
            "Authentication failed.",
            status_code=401,
            code="authentication_failed",
        )
    return headers[0], settings.mcp_allowed_hosts[0]


def encode(event: dict) -> bytes:
    return (json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n").encode()


@router.post("/chat")
async def chat(payload: ChatRequest, request: Request, user: CurrentUser):
    """Stream progress, real tool results, suggestions and the final answer."""
    authorization, host = transport(request)
    settings = request.app.state.settings
    if settings.gemini_api_key is None or settings.gemini_model is None:
        raise ApplicationError(
            "Genie AI is not configured. Set Gemini key and model.",
            status_code=503,
            code="genie_unavailable",
        )
    provider = GeminiProvider(
        settings.gemini_api_key.get_secret_value(),
        settings.gemini_model,
    )

    generate = provider.generate
    budget = getattr(request.app.state, "public_model_budget", None)
    if budget is not None:
        generate = budget.wrap(generate)

    async def events() -> AsyncIterator[bytes]:
        async for event in stream_turn(
            request.app,
            authorization,
            host,
            payload.messages,
            generate,
            settings.mcp_max_tool_calls,
            settings.genie_turn_timeout_seconds,
        ):
            yield encode(event)

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers=HEADERS,
    )


@router.post("/action")
async def action(payload: ActionRequest, request: Request, user: CurrentUser):
    """Explicit user action; approval is deliberately NOT in this allowlist."""
    authorization, host = transport(request)
    if len(json.dumps(payload.arguments)) > 32_000:
        raise ApplicationError(
            "Action arguments are too large.",
            status_code=422,
            code="invalid_arguments",
        )
    try:
        with anyio.fail_after(45):
            async with connected_mcp(request.app, authorization, host) as session:
                result = await tool_call(session, payload.name, payload.arguments)
    except Exception:
        raise ApplicationError(
            "Action could not be confirmed. Refresh state before retrying.",
            status_code=503,
            code="mcp_unavailable",
        ) from None
    return JSONResponse(result, headers=HEADERS)
