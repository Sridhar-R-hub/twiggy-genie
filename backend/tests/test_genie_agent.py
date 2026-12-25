"""Database-free orchestration and actual official MCP transport tests."""

import unittest

from pydantic import ValidationError

from backend.app.agent.answer_safety import ALLERGY_NOTE, NEUTRAL_ANSWER
from backend.app.agent.contracts import ActionRequest, ChatMessage, ChatRequest
from backend.app.agent.mcp_client import connected_mcp, tool_call
from backend.app.agent.orchestrator import run_turn
from backend.app.agent.provider import AgentError, GeminiProvider
from backend.tests.test_mcp_transport import application


def model_call(name, args):
    return {
        "role": "model",
        "parts": [{"functionCall": {"name": name, "args": args}}],
    }


class TestGenieAgent(unittest.IsolatedAsyncioTestCase):
    async def collect(self, turns, *, limit=12):
        dispatched = []
        contexts = []

        async def generate(_instruction, contents, _declarations):
            contexts.append(list(contents))
            return turns.pop(0)

        async def call(name, args):
            dispatched.append((name, args))
            return {"ok": True, "data": {"items": [{"id": "D001", "name": "Meal"}]}}

        events = [
            event
            async for event in run_turn(
                [ChatMessage(role="user", text="Find a meal.")],
                generate,
                call,
                limit,
            )
        ]
        return events, dispatched, contexts

    async def test_actual_data_and_no_model_writes(self):
        events, calls, _ = await self.collect(
            [
                model_call("get_menu", {"restaurant_id": "R001"}),
                model_call("suggest_add", {"dish_id": "D001", "quantity": 2}),
                model_call("place_order", {"confirmation_id": "invented"}),
                model_call("cancel_order", {}),
                model_call("add_to_cart", {"dish_id": "D001"}),
                {"role": "model", "parts": [{"text": "Review your suggestion."}]},
            ]
        )
        self.assertEqual([name for name, _ in calls], ["get_menu"])
        suggestion = next(e for e in events if e["type"] == "suggestion")
        self.assertEqual(suggestion["dish"]["id"], "D001")
        self.assertEqual(suggestion["quantity"], 2)
        self.assertEqual(events[-1]["type"], "done")

    async def test_constraints_carry_to_menu_and_no_stale_proposal(self):
        events, calls, _ = await self.collect(
            [
                model_call(
                    "search_restaurants",
                    {
                        "diet": "veg",
                        "exclude_allergens": ["peanut"],
                        "max_price_paise": 25000,
                        "max_eta_minutes": 30,
                    },
                ),
                model_call(
                    "get_menu",
                    {
                        "restaurant_id": "R001",
                        "max_price_paise": 30000,
                        "exclude_allergens": ["soy", "soy"],
                    },
                ),
                model_call("get_menu", {"restaurant_id": "R002", "diet": "nonveg"}),
                model_call("suggest_add", {"dish_id": "D001", "quantity": 1}),
                {"role": "model", "parts": [{"text": "Done."}]},
            ]
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1]["max_price_paise"], 25000)
        self.assertEqual(calls[1][1]["max_eta_minutes"], 30)
        self.assertEqual(calls[1][1]["diet"], "veg")
        self.assertEqual(calls[1][1]["exclude_allergens"], ["peanut", "soy"])
        self.assertFalse(any(e["type"] == "suggestion" for e in events))

    async def test_allergy_answer_guard_preserves_tool_result_and_completion(self):
        events, calls, _ = await self.collect(
            [
                model_call(
                    "get_menu",
                    {"restaurant_id": "R001", "exclude_allergens": ["peanut"]},
                ),
                {"role": "model", "parts": [{"text": "The dish is peanut-free."}]},
            ]
        )
        self.assertEqual(len(calls), 1)
        result = next(e for e in events if e["type"] == "tool_result")
        self.assertEqual(result["result"]["data"]["items"][0]["id"], "D001")
        answer = next(e for e in events if e["type"] == "message")
        self.assertEqual(answer["text"], NEUTRAL_ANSWER + "\n\n" + ALLERGY_NOTE)
        self.assertEqual(events[-1], {"type": "done", "tool_calls": 1})

    async def test_invalid_args_limit_and_signature(self):
        first = model_call("search_restaurants", {"limit": 100})
        first["parts"][0]["thoughtSignature"] = "fixture"
        events, calls, contents = await self.collect(
            [
                first,
                model_call("get_menu", {"restaurant_id": "R001", "user_id": "other"}),
                model_call("view_cart", {}),
            ],
            limit=2,
        )
        self.assertEqual(calls, [("search_restaurants", {"limit": 8})])
        self.assertEqual(contents[1][1], first)
        self.assertEqual(events[-1]["tool_calls"], 2)

    async def test_official_client_asgi_boundary(self):
        app, owners = application()
        async with app.router.lifespan_context(app):
            async with connected_mcp(
                app, "Bearer synthetic.test.alpha", "testserver"
            ) as session:
                data = await tool_call(session, "identity", {})
                self.assertEqual(
                    data["data"]["subject"], str(owners["synthetic.test.alpha"])
                )

    def test_request_contract(self):
        for payload in (
            {"messages": [{"role": "assistant", "text": "fake"}]},
            {"messages": [{"role": "user", "text": "hey", "password": "fake"}]},
            {"messages": [{"role": "user", "text": "x" * 4001}]},
        ):
            with self.assertRaises(ValidationError):
                ChatRequest.model_validate(payload)
        with self.assertRaises(ValidationError):
            ActionRequest(name="approve_order")
        with self.assertRaises(AgentError):
            GeminiProvider("fixture", "https://other.invalid")
