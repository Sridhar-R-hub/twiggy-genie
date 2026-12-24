"""Guarded PostgreSQL MCP verification, using the exact existing isolation gate."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID

import anyio
import httpx
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import delete, func, select

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.models import Cart, Dish, Order, User
from backend.app.security.tokens import create_access_token, decode_access_token
from backend.tests.auth_integration.test_orders_live import NOW
from backend.tests.auth_integration.test_orders_live import order_live as order_live
from backend.tests.test_mcp_commerce import (
    NAMES,
    call,
    freeze_clock,
    make_headers,
    request,
)


def test_pg_mcp_checkout_concurrent_exact_retries(order_live, monkeypatch):
    database, owners, dish = order_live
    freeze_clock(monkeypatch, NOW)
    settings = Settings(
        _env_file=None,
        app_env="testing",
        jwt_secret_key=secrets.token_urlsafe(48),
        mcp_allowed_hosts=["testserver"],
        mcp_enabled=True,
        evaluation_endpoint_enabled=True,
        evaluation_order_consent_enabled=True,
        order_simulation_enabled=True,
        high_value_order_threshold=0,
        confirmation_expiry_seconds=300,
    )
    app = create_app(settings)
    headers = [make_headers(create_access_token(owner, settings)) for owner in owners]
    with TestClient(app) as client:
        app.state.db = database
        try:
            assert request(client, {}, "tools/list").status_code == 401
            response = request(client, headers[0], "tools/list")
            assert response.status_code == 200
            listing = response.json()["result"]["tools"]
            assert {tool["name"] for tool in listing} == NAMES
            with database.session() as session:
                restaurant_id = session.get(Dish, dish).restaurant_id
            menu = call(
                client,
                headers[0],
                "get_menu",
                {
                    "restaurant_id": restaurant_id,
                    "limit": 100,
                },
            )
            assert dish in {item["id"] for item in menu["items"]}
            current = call(
                client,
                headers[0],
                "add_to_cart",
                {
                    "expected": {"cart_id": None, "version": 0},
                    "dish_id": dish,
                    "quantity": 1,
                },
            )
            with database.transaction() as session:
                session.get(Cart, UUID(current["revision"]["cart_id"])).created_at = NOW
            assert call(client, headers[1], "view_cart")["items"] == []
            quote = call(
                client, headers[0], "preview_order", {"expected": current["revision"]}
            )
            fields = {
                key: quote[key]
                for key in ("confirmation_id", "quote_hash", "total_paise")
            }
            place = fields | {"idempotency_key": "pg-mcp-exact-retry"}
            call(
                client, headers[0], "place_order", place, error="confirmation_required"
            )
            call(
                client, headers[1], "place_order", place, error="confirmation_not_found"
            )
            for offset, stage in enumerate(("first", "additional"), start=1):
                freeze_clock(monkeypatch, NOW + timedelta(seconds=offset))
                approved = client.post(
                    "/api/orders/approve",
                    headers=headers[0],
                    json=fields
                    | {
                        "confirmed": True,
                        "stage": stage,
                        "evaluation_acknowledged": True,
                    },
                )
                assert approved.status_code == 200, approved.text
                if stage == "first":
                    call(
                        client,
                        headers[0],
                        "place_order",
                        place,
                        error="additional_approval_required",
                    )

            def attempt(_):
                return call(client, headers[0], "place_order", place)

            with ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(attempt, range(3)))
            assert len({item["id"] for item in results}) == 1
            target = {"order_id": results[0]["id"]}
            with database.session() as session:
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(Order)
                        .where(Order.user_id == owners[0])
                    )
                    == 1
                )
            call(client, headers[1], "track_order", target, error="order_not_found")
            call(client, headers[1], "cancel_order", target, error="order_not_found")
            assert call(client, headers[0], "track_order", target)["status"] == "placed"
            cancelled = call(client, headers[0], "cancel_order", target)
            assert cancelled["status"] == "cancelled"
        finally:
            app.state.db = None


def test_pg_official_client_with_real_evaluation_token(auth_test_database):
    database = auth_test_database
    settings = Settings(
        _env_file=None,
        app_env="testing",
        jwt_secret_key=secrets.token_urlsafe(48),
        mcp_allowed_hosts=["testserver"],
        mcp_enabled=True,
        evaluation_endpoint_enabled=True,
        evaluation_order_consent_enabled=False,
    )
    app = create_app(settings)

    async def verify():
        identity = None
        async with app.router.lifespan_context(app):
            app.state.db = database
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as http:
                    token_response = await http.post(
                        "/api/eval/token",
                        json={
                            "diet": "veg",
                            "allergens": ["peanut"],
                            "city": "Bengaluru",
                            "budget": 500,
                        },
                    )
                    assert token_response.status_code == 200
                    token = token_response.json()["token"]
                    identity = UUID(decode_access_token(token, settings)["sub"])
                    http.headers["Authorization"] = f"Bearer {token}"
                    async with streamable_http_client(
                        "http://testserver/mcp",
                        http_client=http,
                    ) as (reader, writer, get_session_id):
                        async with ClientSession(reader, writer) as session:
                            initialized = await session.initialize()
                            assert initialized.serverInfo.name == "twiggy-genie"
                            assert get_session_id() is None
                            listing = await session.list_tools()
                            assert {tool.name for tool in listing.tools} == NAMES
                            view = await session.call_tool("view_cart", {})
                            assert not view.isError
                            view_data = view.structuredContent["data"]
                            assert view_data["default_budget_paise"] == 50000
                            assert view.structuredContent["data"]["items"] == []
                            search = await session.call_tool(
                                "search_restaurants",
                                {
                                    "city": "Bengaluru",
                                    "open_only": False,
                                    "limit": 3,
                                },
                            )
                            assert not search.isError
                            page = search.structuredContent["data"]["pagination"]
                            assert page["limit"] == 3
            finally:
                app.state.db = None
                if identity is not None:
                    # This test only reads commerce; delete only the exact evaluator
                    # identity generated above, on the isolated fixture database.
                    with database.transaction() as db_session:
                        db_session.execute(delete(User).where(User.id == identity))

    anyio.run(verify)
