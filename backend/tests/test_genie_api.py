"""Authenticated Genie API through the real existing commerce gateway."""

import json

from pydantic import SecretStr

from backend.app.agent.provider import AgentError, GeminiProvider
from backend.tests.test_cart_service import cart_service_db as cart_service_db
from backend.tests.test_mcp_commerce import mcp_commerce as mcp_commerce
from backend.tests.test_orders import order_service_db as order_service_db


def test_genie_auth_and_configuration(mcp_commerce):
    client, headers, _, settings = mcp_commerce
    settings.gemini_api_key = None
    settings.gemini_model = None
    payload = {"messages": [{"role": "user", "text": "View cart"}]}
    assert client.post("/api/genie/chat", json=payload).status_code == 401
    assert (
        client.post("/api/genie/chat", json=payload, headers=headers[0]).status_code
        == 503
    )
    assert (
        client.post("/api/genie/action", json={"name": "view_cart"}).status_code == 401
    )
    assert (
        client.post(
            "/api/genie/action", json={"name": "approve_order"}, headers=headers[0]
        ).status_code
        == 422
    )


def test_genie_real_mcp_cart_read(mcp_commerce, monkeypatch):
    client, headers, _, settings = mcp_commerce
    settings.gemini_api_key = SecretStr("synthetic-test-key")
    settings.gemini_model = "gemini-test"
    responses = [
        {
            "role": "model",
            "parts": [{"functionCall": {"name": "view_cart", "args": {}}}],
        },
        {"role": "model", "parts": [{"text": "Review your cart."}]},
    ]

    async def generate(self, instruction, contents, declarations):
        return responses.pop(0)

    monkeypatch.setattr(GeminiProvider, "generate", generate)
    response = client.post(
        "/api/genie/chat",
        headers=headers[0],
        json={"messages": [{"role": "user", "text": "Read my cart"}]},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["type"] == "done"
    result = next(event for event in events if event["type"] == "tool_result")
    assert result["result"]["ok"] is True
    assert "revision" in result["result"]["data"]
    direct = client.post(
        "/api/genie/action", headers=headers[0], json={"name": "view_cart"}
    )
    assert direct.json() == result["result"]


def test_genie_exposes_safe_provider_failure_after_mcp_initializes(
    mcp_commerce, monkeypatch
):
    client, headers, _, settings = mcp_commerce
    settings.gemini_api_key = SecretStr("synthetic-test-key")
    settings.gemini_model = "gemini-test"
    calls = []

    async def generate(self, instruction, contents, declarations):
        calls.append(1)
        if len(calls) == 1:
            return {
                "role": "model",
                "parts": [
                    {
                        "functionCall": {
                            "name": "search_restaurants",
                            "args": {"max_price_paise": "not-an-integer"},
                        },
                    }
                ],
            }
        raise AgentError("Gemini generated a malformed function call.")

    monkeypatch.setattr(GeminiProvider, "generate", generate)
    response = client.post(
        "/api/genie/chat",
        headers=headers[0],
        json={"messages": [{"role": "user", "text": "Find my meal"}]},
    )
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1] == {
        "type": "error",
        "message": "Gemini generated a malformed function call.",
    }
    assert any("invalid_arguments" in event.get("text", "") for event in events)
    assert not any(event["type"] in {"tool_start", "done"} for event in events)
    assert "not-an-integer" not in response.text
    assert len(calls) == 2
