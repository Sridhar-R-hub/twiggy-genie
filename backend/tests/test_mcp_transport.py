"""Actual MCP wire tests with injected, database-free authentication adapters."""

import socket
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from threading import Thread
from uuid import uuid4

import anyio
import httpx
import uvicorn
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from backend.app.mcp.gateway import (
    MAX_BODY_BYTES,
    MCPGateway,
    Principal,
    authentication_failed,
    failure,
    result,
)

HEADERS = {
    "Authorization": "Bearer synthetic.test.alpha",
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}


def rpc(method, params=None, *, request_id=1):
    value = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        value["params"] = params
    return value


def application(*, enabled=True, host="testserver"):
    owners = {"synthetic.test.alpha": uuid4(), "synthetic.test.beta": uuid4()}

    def authenticate(token):
        if token not in owners:
            raise authentication_failed()
        return Principal(owners[token], int(time.time()) + 60)

    def dispatch(principal, name, arguments):
        if name == "identity" and not arguments:
            return result({"ok": True, "data": {"subject": str(principal.user_id)}})
        return failure("invalid_tool", "Tool rejected.")

    gateway = MCPGateway(
        authenticate=authenticate,
        dispatch=dispatch,
        tools=[
            types.Tool(
                name="identity",
                description="Synthetic fixture only.",
                inputSchema={"type": "object", "additionalProperties": False},
            )
        ],
        allowed_hosts=[host],
        allowed_origins=["http://localhost:3000"],
        enabled=enabled,
    )

    @asynccontextmanager
    async def lifespan(_app):
        async with gateway.run():
            yield

    app = Starlette(routes=[Route("/mcp", endpoint=gateway)], lifespan=lifespan)
    return app, owners


class TestMCPTransport(unittest.TestCase):
    def test_stateless_initialize_list_and_identity(self):
        app, owners = application()
        with TestClient(app) as client:
            init = client.post(
                "/mcp",
                headers=HEADERS,
                json=rpc(
                    "initialize",
                    {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "transport-test", "version": "1"},
                    },
                ),
            )
            self.assertEqual(init.status_code, 200, init.text)
            self.assertEqual(
                init.json()["result"]["serverInfo"]["name"], "twiggy-genie"
            )
            self.assertNotIn("mcp-session-id", init.headers)
            notification = client.post(
                "/mcp",
                headers=HEADERS,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            self.assertEqual(notification.status_code, 202, notification.text)
            listing = client.post("/mcp", headers=HEADERS, json=rpc("tools/list"))
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertEqual(
                [t["name"] for t in listing.json()["result"]["tools"]], ["identity"]
            )
            for token in (
                "synthetic.test.alpha",
                "synthetic.test.beta",
                "synthetic.test.alpha",
            ):
                response = client.post(
                    "/mcp",
                    headers=HEADERS | {"Authorization": f"Bearer {token}"},
                    json=rpc("tools/call", {"name": "identity", "arguments": {}}),
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                body = response.json()["result"]
                self.assertFalse(body.get("isError", False), body)
                self.assertEqual(
                    body["structuredContent"]["data"]["subject"], str(owners[token])
                )

    def test_http_authentication_and_header_rejections(self):
        app, _ = application()
        with TestClient(app) as client:
            for method in ("GET", "POST", "DELETE", "HEAD"):
                response = client.request(method, "/mcp")
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["www-authenticate"], "Bearer")
            for header in ("Basic a", "Bearer missing", "Bearer wrong.test.token"):
                response = client.post(
                    "/mcp",
                    headers={"Authorization": header},
                    json=rpc("tools/list"),
                )
                self.assertEqual(response.status_code, 401)
            response = client.post(
                "/mcp",
                headers=[
                    ("Authorization", HEADERS["Authorization"]),
                    ("Authorization", HEADERS["Authorization"]),
                ],
                json=rpc("tools/list"),
            )
            self.assertEqual(response.status_code, 401)
            for bad in ({"Host": "evil.test"}, {"Origin": "https://evil.test"}):
                response = client.post(
                    "/mcp", headers=HEADERS | bad, json=rpc("tools/list")
                )
                self.assertEqual(response.status_code, 403)
            self.assertEqual(
                client.post(
                    "/mcp",
                    headers=HEADERS | {"Origin": "http://localhost:3000"},
                    json=rpc("tools/list"),
                ).status_code,
                200,
            )
            self.assertEqual(
                client.post(
                    "/mcp?unexpected=value", headers=HEADERS, json=rpc("tools/list")
                ).status_code,
                400,
            )
            self.assertEqual(client.get("/mcp", headers=HEADERS).status_code, 405)
            self.assertEqual(client.delete("/mcp", headers=HEADERS).status_code, 405)

    def test_malformed_and_oversized_input_is_not_reflected(self):
        app, _ = application()
        sentinel = "private-test-value"
        with TestClient(app) as client:
            for content in (
                b"{",
                b'{"jsonrpc":"2.0","jsonrpc":"2.0"}',
                (
                    b'{"jsonrpc":"2.0","id":1,"method":"tools/call",'
                    b'"params":{"name":null,"arguments":'
                    b'{"password":"private-test-value"}}}'
                ),
                b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":1e999}}',
                b" " * (MAX_BODY_BYTES + 1),
            ):
                response = client.post(
                    "/mcp",
                    headers=HEADERS | {"Content-Type": "application/json"},
                    content=content,
                )
                self.assertIn(response.status_code, (400, 413), response.text)
                self.assertNotIn(sentinel, response.text)
            response = client.post(
                "/mcp",
                headers=HEADERS,
                json=rpc("tools/call", {"name": sentinel, "arguments": {}}),
            )
            self.assertTrue(response.json()["result"]["isError"])
            self.assertNotIn(sentinel, response.text)
            response = client.post("/mcp", headers=HEADERS, json=rpc(sentinel))
            self.assertEqual(response.json()["error"]["code"], -32601)
            self.assertNotIn(sentinel, response.text)
            response = client.post(
                "/mcp", headers=HEADERS | {"Content-Type": "text/plain"}, content="x"
            )
            self.assertEqual(response.status_code, 415)

    def test_disabled_and_repeated_lifespan(self):
        app, _ = application(enabled=False)
        with TestClient(app) as client:
            self.assertEqual(client.post("/mcp", headers=HEADERS).status_code, 404)
        app, _ = application()
        for _ in range(2):
            with TestClient(app) as client:
                response = client.post("/mcp", headers=HEADERS, json=rpc("tools/list"))
                self.assertEqual(response.status_code, 200)

    def test_concurrent_request_identity_isolation(self):
        app, owners = application()
        with TestClient(app) as client:

            def check(token):
                response = client.post(
                    "/mcp",
                    headers=HEADERS | {"Authorization": f"Bearer {token}"},
                    json=rpc("tools/call", {"name": "identity", "arguments": {}}),
                )
                self.assertEqual(response.status_code, 200)
                actual = response.json()["result"]["structuredContent"]["data"]
                self.assertEqual(actual["subject"], str(owners[token]))

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(check, list(owners) * 4))

    async def _verify_sdk(self, url, http, expected):
        async with streamable_http_client(url, http_client=http) as (
            reader,
            writer,
            get_session_id,
        ):
            async with ClientSession(reader, writer) as session:
                initialized = await session.initialize()
                self.assertEqual(initialized.serverInfo.name, "twiggy-genie")
                self.assertIsNone(get_session_id())
                listing = await session.list_tools()
                self.assertEqual([t.name for t in listing.tools], ["identity"])
                response = await session.call_tool("identity", {})
                self.assertFalse(response.isError, response)
                self.assertEqual(
                    response.structuredContent["data"]["subject"], str(expected)
                )

    def test_official_client_roundtrip(self):
        async def run():
            app, owners = application()
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    headers={"Authorization": HEADERS["Authorization"]},
                ) as http:
                    await self._verify_sdk(
                        "http://testserver/mcp", http, owners["synthetic.test.alpha"]
                    )

        anyio.run(run)

    def test_official_client_real_loopback_http(self):
        """Verify TCP/HTTP with Uvicorn, still using only synthetic identity data."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            app, owners = application(host=f"127.0.0.1:{port}")
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=port,
                    lifespan="on",
                    log_level="critical",
                    access_log=False,
                    timeout_graceful_shutdown=5,
                )
            )
            thread = Thread(
                target=server.run, kwargs={"sockets": [listener]}, daemon=True
            )
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started and thread.is_alive():
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.02)
                self.assertTrue(server.started, "Loopback Uvicorn failed to start.")

                async def run():
                    url = f"http://127.0.0.1:{port}/mcp"
                    async with httpx.AsyncClient(
                        headers={"Authorization": HEADERS["Authorization"]},
                        trust_env=False,
                        timeout=10,
                    ) as http:
                        with anyio.fail_after(15):
                            await self._verify_sdk(
                                url, http, owners["synthetic.test.alpha"]
                            )

                anyio.run(run)
            finally:
                server.should_exit = True
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive(), "Loopback server did not stop.")
