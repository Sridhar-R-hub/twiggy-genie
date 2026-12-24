"""Regression checks for provider responses and failure propagation over real MCP."""

import json
import unittest
from contextlib import asynccontextmanager
from functools import partial
from time import time
from unittest.mock import patch
from uuid import uuid4

import anyio
import httpx
from mcp import types
from starlette.applications import Starlette
from starlette.routing import Route

from backend.app.agent.contracts import ChatMessage
from backend.app.agent.orchestrator import DECLARATIONS, safe_args
from backend.app.agent.provider import AgentError, GeminiProvider, read_content
from backend.app.agent.streaming import stream_turn
from backend.app.mcp.gateway import MCPGateway, Principal, authentication_failed, result
from backend.tests.test_genie_agent import model_call


def gateway_app(dispatched):
    """Real MCP transport, synthetic catalog; no model keys or external database."""

    def authenticate(token):
        if token != "synthetic.test.alpha":
            raise authentication_failed()
        return Principal(uuid4(), int(time()) + 60)

    def dispatch(_principal, name, arguments):
        dispatched.append((name, arguments))
        return result({"ok": True, "data": {"items": [{"id": "D0001"}]}})

    gateway = MCPGateway(
        authenticate=authenticate,
        dispatch=dispatch,
        tools=[
            types.Tool(
                name=name,
                description="Synthetic discovery fixture.",
                inputSchema={"type": "object"},
            )
            for name in ("search_restaurants", "get_menu")
        ],
        allowed_hosts=["testserver"],
        allowed_origins=[],
        enabled=True,
    )

    @asynccontextmanager
    async def lifespan(_app):
        async with gateway.run():
            yield

    return Starlette(routes=[Route("/mcp", endpoint=gateway)], lifespan=lifespan)


class TestGeminiRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_provider_uses_bounded_low_thinking_and_keeps_signature(self):
        content = model_call("get_menu", {"restaurant_id": "R001"})
        content["parts"][0]["thoughtSignature"] = "synthetic-signature"
        content["parts"][0]["functionCall"]["id"] = "synthetic-call"
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            self.assertEqual(request.headers["x-goog-api-key"], "synthetic-key")
            self.assertNotIn("synthetic-key", str(request.url))
            return httpx.Response(
                200,
                json={
                    "candidates": [{"finishReason": "STOP", "content": content}],
                },
            )

        original = httpx.AsyncClient
        with patch(
            "backend.app.agent.provider.httpx.AsyncClient",
            side_effect=lambda **kwargs: original(
                transport=httpx.MockTransport(respond), **kwargs
            ),
        ):
            for model in (
                "gemini-3.1-flash-lite",
                "gemini-2.5-flash",
                "models/gemini-3.5-flash-lite",
            ):
                provider = GeminiProvider("synthetic-key", model)
                actual = await provider.generate("fixture", [], DECLARATIONS)
                self.assertEqual(actual, content)

        config = requests[0]["generationConfig"]
        self.assertEqual(config["maxOutputTokens"], 4096)
        self.assertEqual(config["thinkingConfig"], {"thinkingLevel": "LOW"})
        self.assertNotIn("thinkingConfig", requests[1]["generationConfig"])
        self.assertEqual(requests[2]["generationConfig"], config)
        self.assertNotIn("temperature", requests[2]["generationConfig"])
        self.assertEqual(requests[2]["tools"], requests[0]["tools"])
        mode = requests[0]["toolConfig"]["functionCallingConfig"]["mode"]
        self.assertEqual(mode, "AUTO")

    def test_finish_reasons_are_specific_and_do_not_leak_provider_text(self):
        cases = {
            "MAX_TOKENS": "output token limit",
            "MALFORMED_FUNCTION_CALL": "malformed function call",
            "UNEXPECTED_TOOL_CALL": "unexpected function call",
            "SAFETY": "safety reasons",
            "secret-provider-reason": "stopped before completing",
        }
        for reason, expected in cases.items():
            with self.subTest(reason=reason), self.assertRaises(AgentError) as cm:
                read_content(
                    {
                        "candidates": [
                            {
                                "finishReason": reason,
                                "finishMessage": "synthetic-secret",
                            }
                        ]
                    }
                )
            self.assertIn(expected, str(cm.exception))
            self.assertNotIn("synthetic-secret", str(cm.exception))
            self.assertNotIn("secret-provider-reason", str(cm.exception))

    def test_invalid_or_blocked_response_never_looks_complete(self):
        for payload in (
            [],
            {},
            {"promptFeedback": {"blockReason": "SAFETY"}},
            {"candidates": [None]},
            {"candidates": [{"content": {"role": "model", "parts": []}}]},
            {"candidates": [{"content": {"role": "model", "parts": [None]}}]},
        ):
            with self.subTest(payload=payload), self.assertRaises(AgentError):
                read_content(payload)

    async def test_provider_http_diagnostics_do_not_retry(self):
        original = httpx.AsyncClient
        for status, expected in (
            (400, "HTTP 400"),
            (403, "credentials"),
            (404, "HTTP 404"),
            (429, "quota"),
            (500, "HTTP 500"),
            (502, "HTTP 502"),
            (503, "HTTP 503"),
            (504, "HTTP 504"),
            (302, "unexpected HTTP status"),
        ):
            requests = []

            def respond(request, code=status, captured=requests):
                captured.append(request)
                return httpx.Response(code, json={"error": "synthetic-secret"})

            with (
                self.subTest(status=status),
                patch(
                    "backend.app.agent.provider.httpx.AsyncClient",
                    side_effect=partial(
                        original, transport=httpx.MockTransport(respond)
                    ),
                ),
                self.assertRaises(AgentError) as cm,
            ):
                await GeminiProvider("synthetic-key", "gemini-3.1-flash-lite").generate(
                    "fixture", [], DECLARATIONS
                )
            self.assertIn(expected, str(cm.exception))
            self.assertNotIn("synthetic-secret", str(cm.exception))
            self.assertEqual(len(requests), 1)

    async def test_provider_read_timeout_is_bounded_and_not_retried(self):
        original = httpx.AsyncClient
        attempts = []

        def respond(request):
            attempts.append(request.extensions["timeout"]["read"])
            raise httpx.ReadTimeout("synthetic-private-timeout", request=request)

        with (
            patch(
                "backend.app.agent.provider.httpx.AsyncClient",
                side_effect=partial(original, transport=httpx.MockTransport(respond)),
            ),
            self.assertRaisesRegex(AgentError, "individual request timeout"),
        ):
            await GeminiProvider("synthetic-key", "gemini-3.1-flash-lite").generate(
                "fixture", [], DECLARATIONS
            )
        self.assertEqual(attempts, [60.0])

    async def test_wall_clock_deadline_stops_even_a_stalled_transport(self):
        original = httpx.AsyncClient
        attempts = []

        async def respond(_request):
            attempts.append(1)
            await anyio.sleep_forever()

        with (
            patch("backend.app.agent.provider.GEMINI_REQUEST_TIMEOUT_SECONDS", 0.05),
            patch(
                "backend.app.agent.provider.httpx.AsyncClient",
                side_effect=partial(original, transport=httpx.MockTransport(respond)),
            ),
            self.assertRaisesRegex(AgentError, "individual request timeout"),
        ):
            await GeminiProvider("synthetic-key", "gemini-3.1-flash-lite").generate(
                "fixture", [], DECLARATIONS
            )
        self.assertEqual(attempts, [1])

    def test_integer_normalization_rejects_unsafe_coercion(self):
        args = {"limit": 8.0, "max_price_paise": 30000.0, "max_eta_minutes": 30.0}
        normalized = safe_args("search_restaurants", args)
        self.assertEqual(
            normalized, {"limit": 8, "max_price_paise": 30000, "max_eta_minutes": 30}
        )
        self.assertTrue(all(type(value) is int for value in normalized.values()))
        self.assertIs(type(args["limit"]), float)
        for bad in (True, "30000", 30000.5, float("nan"), float("inf"), -1, 2**54):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    safe_args(
                        "get_menu",
                        {
                            "restaurant_id": "R001",
                            "max_price_paise": bad,
                        },
                    )
                )
        self.assertIsNone(safe_args("get_menu", {}))
        self.assertIsNone(safe_args("search_restaurants", {"max_eta_minutes": 0}))
        self.assertIsNone(safe_args("search_restaurants", {"min_spice_level": 6}))
        self.assertIsNone(
            safe_args("search_restaurants", {"exclude_allergens": ["unknown"]})
        )
        self.assertIsNone(
            safe_args("suggest_add", {"dish_id": "D0001", "quantity": 100})
        )
        self.assertIsNone(safe_args("add_to_cart", {}))

    async def collect(self, generate, *, timeout=5):
        dispatched = []
        app = gateway_app(dispatched)
        async with app.router.lifespan_context(app):
            events = [
                event
                async for event in stream_turn(
                    app,
                    "Bearer synthetic.test.alpha",
                    "testserver",
                    [ChatMessage(role="user", text="Find food.")],
                    generate,
                    12,
                    timeout,
                )
            ]
        return events, dispatched

    async def test_rejected_call_then_provider_failure_is_explained(self):
        rounds = 0

        async def generate(*_args):
            nonlocal rounds
            rounds += 1
            if rounds == 1:
                return model_call("search_restaurants", {"max_price_paise": "secret"})
            raise AgentError("Gemini reached its output token limit.")

        events, dispatched = await self.collect(generate)
        self.assertEqual(dispatched, [])
        self.assertEqual(
            events[-1],
            {
                "type": "error",
                "message": "Gemini reached its output token limit.",
            },
        )
        self.assertTrue(any("invalid_arguments" in e.get("text", "") for e in events))
        self.assertNotIn("secret", json.dumps(events))
        self.assertFalse(any(e["type"] == "done" for e in events))

    async def test_actual_mcp_reads_preserve_hard_constraints_and_propose_only(self):
        first = model_call(
            "search_restaurants",
            {
                "diet": "veg",
                "exclude_allergens": ["peanut"],
                "max_price_paise": 30000.0,
                "max_eta_minutes": 30.0,
                "min_spice_level": 3.0,
            },
        )
        first["parts"][0]["thoughtSignature"] = "fixture"
        first["parts"][0]["functionCall"]["id"] = "fixture-id"
        turns = [
            first,
            model_call(
                "get_menu", {"restaurant_id": "R001", "max_price_paise": 40000.0}
            ),
            model_call("suggest_add", {"dish_id": "D0001", "quantity": 1.0}),
            {"role": "model", "parts": [{"text": "Review this suggestion."}]},
        ]
        contexts = []

        async def generate(_instruction, contents, _declarations):
            contexts.append(list(contents))
            return turns.pop(0)

        events, calls = await self.collect(generate)
        self.assertEqual(
            [name for name, _ in calls], ["search_restaurants", "get_menu"]
        )
        for _, arguments in calls:
            self.assertEqual(arguments["diet"], "veg")
            self.assertEqual(arguments["exclude_allergens"], ["peanut"])
            self.assertEqual(arguments["max_price_paise"], 30000)
            self.assertEqual(arguments["max_eta_minutes"], 30)
            self.assertEqual(arguments["min_spice_level"], 3)
        self.assertEqual(contexts[1][1], first)
        response = contexts[1][2]["parts"][0]["functionResponse"]
        self.assertEqual(response["id"], "fixture-id")
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(sum(e["type"] == "tool_start" for e in events), 2)
        suggestion = next(e for e in events if e["type"] == "suggestion")
        self.assertEqual(suggestion["quantity"], 1)

    async def test_timeout_is_not_misreported_as_success(self):
        async def generate(*_args):
            await anyio.sleep_forever()

        events, calls = await self.collect(generate, timeout=0.3)
        self.assertEqual(calls, [])
        self.assertEqual(
            events[-1],
            {
                "type": "error",
                "message": "Genie exceeded the overall turn time limit.",
            },
        )
        self.assertFalse(any(e["type"] == "done" for e in events))
