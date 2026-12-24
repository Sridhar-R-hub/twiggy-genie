"""Official MCP client through the application's authenticated ASGI HTTP boundary."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


@asynccontextmanager
async def connected_mcp(
    app: Any,
    authorization: str,
    host: str,
) -> AsyncIterator[ClientSession]:
    """Reuse the real /mcp endpoint; no direct commerce-service bypass or SSRF."""
    base = "http://" + host
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=base,
        headers={"Authorization": authorization},
        timeout=30.0,
        follow_redirects=False,
    ) as client:
        async with streamable_http_client(
            base + "/mcp",
            http_client=client,
        ) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session


async def tool_call(session: ClientSession, name: str, args: dict) -> dict:
    response = await session.call_tool(name, args)
    data = response.structuredContent
    if not isinstance(data, dict) or type(data.get("ok")) is not bool:
        return {
            "ok": False,
            "error": {
                "code": "invalid_tool_response",
                "message": "Invalid commerce response.",
            },
        }
    return data
