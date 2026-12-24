"""Production demo limits, streaming and official MCP guard regressions."""

import asyncio
import json
import secrets
from collections import deque
from types import SimpleNamespace

import anyio
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from starlette.responses import JSONResponse

from backend.app.agent.provider import AgentError, GeminiProvider
from backend.app.core.config import Settings
from backend.app.core.public_guard import (
    AUTH_BODY_BYTES,
    ModelBudget,
    PublicGuard,
    RollingLimits,
)
from backend.app.main import create_app
from backend.app.security.tokens import create_access_token
from backend.tests.test_cart_service import cart_service_db as cart_service_db
from backend.tests.test_mcp_commerce import NOW, freeze_clock, make_headers
from backend.tests.test_orders import order_service_db as order_service_db


def test_rolling_windows_are_atomic_and_expire():
    clock = [0.0]
    limits = RollingLimits({"all": ((3, 60),), "auth": ((1, 10),)}, lambda: clock[0])
    assert limits.acquire(("all", "auth")) == 0
    assert limits.acquire(("all", "auth")) == 10
    assert limits.acquire(("all",)) == 0
    clock[0] = 10
    assert limits.acquire(("all", "auth")) == 0
    assert limits.acquire(("all",)) == 50
    clock[0] = 60
    assert limits.acquire(("all", "auth")) == 0


def test_production_guard_limits_auth_even_with_spoofed_forwarded_headers():
    app = create_app(Settings(_env_file=None, app_env="production", mcp_enabled=False))
    with TestClient(app) as client:
        for number in range(5):
            response = client.post(
                "/api/auth/signup",
                json={},
                headers={"X-Forwarded-For": f"192.0.2.{number}"},
            )
            assert response.status_code != 429
        response = client.post(
            "/api/auth/signup/",
            json={},
            headers={
                "X-Forwarded-For": "192.0.2.200",
                "Origin": "http://localhost:3000",
            },
        )
        assert response.status_code == 429
        assert response.headers["retry-after"].isdigit()
        assert (
            response.headers["access-control-allow-origin"] == "http://localhost:3000"
        )
        assert response.json()["error"]["code"] == "rate_limited"
        assert client.get("/health").status_code == 200


def test_testing_guard_is_not_enabled():
    app = create_app(Settings(_env_file=None, app_env="testing", mcp_enabled=False))
    assert app.state.public_model_budget is None
    with TestClient(app) as client:
        for _ in range(8):
            assert client.post("/api/auth/signup", json={}).status_code != 429


def test_content_length_rejected_before_validation_and_cors_retained():
    app = create_app(Settings(_env_file=None, app_env="production", mcp_enabled=False))
    with TestClient(app) as client:
        result = client.post(
            "/api/auth/login",
            content=b"x" * (AUTH_BODY_BYTES + 1),
            headers={"Origin": "http://localhost:3000"},
        )
        assert result.status_code == 413
        assert result.headers["access-control-allow-origin"] == "http://localhost:3000"
        assert result.json()["error"]["code"] == "request_too_large"


async def _invoke(guard, messages, headers=(), path="/api/auth/login"):
    queue = deque(messages)
    sent = []

    async def receive():
        if queue:
            return queue.popleft()
        await anyio.sleep_forever()

    async def send(message):
        sent.append(message)

    await guard(
        {"type": "http", "path": path, "method": "POST", "headers": list(headers)},
        receive,
        send,
    )
    return sent


async def _echo(scope, receive, send):
    body = (await receive())["body"]
    await JSONResponse({"bytes": len(body)})(scope, receive, send)


@pytest.mark.parametrize(
    "chunks",
    [
        [b"x" * (AUTH_BODY_BYTES + 1)],
        [b"x" * AUTH_BODY_BYTES, b"y"],
        [b"x" * AUTH_BODY_BYTES, b"y", b"z"],
    ],
)
def test_chunked_overflow_including_final_chunk(chunks):
    messages = [
        {"type": "http.request", "body": value, "more_body": index < len(chunks) - 1}
        for index, value in enumerate(chunks)
    ]
    guard = PublicGuard(_echo)
    sent = asyncio.run(_invoke(guard, messages))
    assert sent[0]["status"] == 413
    assert guard.active["all"] == 0


def test_chunked_body_replayed_exactly_at_limit():
    guard = PublicGuard(_echo)
    messages = [
        {"type": "http.request", "body": b"x", "more_body": True},
        {"type": "http.request", "body": b"y" * (AUTH_BODY_BYTES - 1)},
    ]
    sent = asyncio.run(_invoke(guard, messages))
    assert sent[0]["status"] == 200
    assert json.loads(sent[1]["body"]) == {"bytes": AUTH_BODY_BYTES}


@pytest.mark.parametrize(
    "headers",
    [
        [(b"content-length", b"nonsense")],
        [(b"content-length", b"1"), (b"content-length", b"1")],
        [(b"content-length", b"5")],
    ],
)
def test_invalid_body_length(headers):
    sent = asyncio.run(
        _invoke(
            PublicGuard(_echo),
            [
                {"type": "http.request", "body": b"x"},
            ],
            headers,
        )
    )
    assert sent[0]["status"] == 400


def test_body_timeout_and_disconnect_release_slot():
    async def scenario():
        guard = PublicGuard(_echo, body_timeout=0.01)
        assert (await _invoke(guard, []))[0]["status"] == 408
        assert guard.active["auth"] == 0
        assert await _invoke(guard, [{"type": "http.disconnect"}]) == []
        assert guard.active["auth"] == 0

    asyncio.run(scenario())


def test_concurrency_guard_releases_slot_after_response():
    async def scenario():
        entered = anyio.Event()
        release = anyio.Event()
        results = []

        async def blocking(scope, receive, send):
            entered.set()
            await release.wait()
            await _echo(scope, receive, send)

        guard = PublicGuard(blocking, concurrency={"all": 1})
        messages = [{"type": "http.request", "body": b"x"}]

        async def call():
            results.extend(await _invoke(guard, messages))

        async with anyio.create_task_group() as tg:
            tg.start_soon(call)
            await entered.wait()
            assert (await _invoke(guard, messages))[0]["status"] == 429
            release.set()
        assert results[0]["status"] == 200
        assert guard.active["all"] == 0
        assert (await _invoke(guard, messages))[0]["status"] == 200

    asyncio.run(scenario())


def test_model_budget_counts_failed_attempts_and_stops_next_call():
    calls = []

    async def fail():
        calls.append(1)
        raise AgentError("Synthetic provider failure.")

    async def scenario():
        generate = ModelBudget(1, 2).wrap(fail)
        with pytest.raises(AgentError, match="Synthetic provider failure"):
            await generate()
        with pytest.raises(AgentError, match="demo model budget"):
            await generate()

    asyncio.run(scenario())
    assert len(calls) == 1


@pytest.mark.parametrize("per_minute,per_day", [(10, 0), (0, 60), (121, 60)])
def test_model_budget_config_bounds(per_minute, per_day):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            public_model_calls_per_minute=per_minute,
            public_model_calls_per_day=per_day,
        )


@pytest.mark.parametrize("limit,final_event", [(10, "done"), (1, "error")])
def test_production_stream_and_real_mcp_with_model_budget(
    order_service_db, monkeypatch, limit, final_event
):
    factory, owners, _ = order_service_db
    freeze_clock(monkeypatch, NOW)
    settings = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key=secrets.token_urlsafe(48),
        mcp_allowed_hosts=["testserver"],
        mcp_enabled=True,
        evaluation_endpoint_enabled=False,
        gemini_api_key=SecretStr("synthetic-test-key"),
        gemini_model="gemini-test",
        public_model_calls_per_minute=limit,
        public_model_calls_per_day=10,
    )
    app = create_app(settings)
    generated = []

    async def generate(self, instruction, contents, declarations):
        generated.append(1)
        if len(generated) == 1:
            return {
                "role": "model",
                "parts": [
                    {"functionCall": {"name": "view_cart", "args": {}}},
                ],
            }
        return {"role": "model", "parts": [{"text": "Review your cart."}]}

    monkeypatch.setattr(GeminiProvider, "generate", generate)
    with TestClient(app) as client:
        app.state.db = SimpleNamespace(session_factory=factory)
        try:
            headers = make_headers(create_access_token(owners[0], settings))
            response = client.post(
                "/api/genie/chat",
                headers=headers,
                json={"messages": [{"role": "user", "text": "Read my cart"}]},
            )
            assert response.status_code == 200
            events = [json.loads(line) for line in response.text.splitlines()]
            assert any(
                event["type"] == "tool_result" and event["result"]["ok"]
                for event in events
            )
            assert events[-1]["type"] == final_event
            assert len(generated) == (2 if limit == 10 else 1)
            if final_event == "error":
                assert "demo model budget" in events[-1]["message"]
        finally:
            app.state.db = None


def test_checkout_password_approval_shares_auth_rate_limit():
    async def scenario():
        guard = PublicGuard(_echo, windows={"auth": ((1, 60),)})
        body = [{"type": "http.request", "body": b"x"}]
        assert (await _invoke(guard, body))[0]["status"] == 200
        assert (await _invoke(guard, body, path="/api/orders/approve"))[0][
            "status"
        ] == 429

    asyncio.run(scenario())
