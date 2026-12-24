"""Bounded, single-worker admission controls for the public competition demo.

Limits are shared across all callers, not keyed by untrusted proxy headers.
They reset on process restart and are not a distributed quota or a WAF.
"""

from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from math import ceil
from threading import Lock
from time import monotonic
from typing import Any

import anyio
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Each group has (maximum accepted requests, rolling seconds) limits.
Window = tuple[int, int]
DEFAULT_WINDOWS: dict[str, tuple[Window, ...]] = {
    "all": ((180, 60),),
    "auth": ((20, 60),),
    "signup": ((5, 60), (40, 86400)),
    "evaluation": ((5, 60), (50, 86400)),
    "chat": ((4, 60), (24, 3600), (48, 86400)),
    "action": ((30, 60),),
    "mcp": ((120, 60),),
}
DEFAULT_CONCURRENCY = {"all": 16, "auth": 2, "chat": 2, "mcp": 6}
MAX_BODY_BYTES = 262_144
AUTH_BODY_BYTES = 16_384
MCP_BODY_BYTES = 65_536
BODY_TIMEOUT_SECONDS = 10


class RollingLimits:
    """Atomically check all applicable rolling windows before recording a hit."""

    def __init__(
        self,
        windows: Mapping[str, tuple[Window, ...]],
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._clock = clock
        self._lock = Lock()
        self._windows = dict(windows)
        self._history: dict[tuple[str, int], deque[float]] = {
            (group, seconds): deque()
            for group, rules in windows.items()
            for _, seconds in rules
        }

    def acquire(self, groups: tuple[str, ...]) -> int:
        """Return zero on admission, otherwise seconds until another admission."""
        with self._lock:
            now = self._clock()
            histories = []
            retry = 0
            for group in groups:
                for limit, seconds in self._windows.get(group, ()):
                    history = self._history[group, seconds]
                    while history and history[0] <= now - seconds:
                        history.popleft()
                    if len(history) >= limit:
                        retry = max(retry, ceil(history[0] + seconds - now), 1)
                    histories.append(history)
            if not retry:
                for history in histories:
                    history.append(now)
            return retry


class ModelBudget:
    """Limit actual outbound model attempts, including failed attempts."""

    def __init__(self, per_minute: int, per_day: int) -> None:
        self._limits = RollingLimits({"model": ((per_minute, 60), (per_day, 86400))})

    def wrap(
        self, generate: Callable[..., Awaitable[dict]]
    ) -> Callable[..., Awaitable[dict]]:
        from backend.app.agent.provider import AgentError

        async def bounded(*args: Any, **kwargs: Any) -> dict:
            if self._limits.acquire(("model",)):
                raise AgentError("Genie demo model budget reached. Try again later.")
            return await generate(*args, **kwargs)

        return bounded


def _groups(path: str) -> tuple[str, ...]:
    path = path.rstrip("/")
    if path == "/api/auth/signup":
        return ("all", "auth", "signup")
    # Checkout approval also runs Argon2 and shares the auth concurrency cap.
    if path in ("/api/auth/login", "/api/eval/token", "/api/orders/approve"):
        return (
            ("all", "auth", "evaluation")
            if path.endswith("/token")
            else ("all", "auth")
        )
    if path == "/api/genie/chat":
        return ("all", "chat")
    if path == "/api/genie/action":
        return ("all", "action")
    if path == "/mcp":
        return ("all", "mcp")
    return ("all",)


class PublicGuard:
    """ASGI guard that bounds requests without buffering streaming responses."""

    def __init__(
        self,
        app: ASGIApp,
        windows: Mapping[str, tuple[Window, ...]] | None = None,
        concurrency: Mapping[str, int] | None = None,
        body_timeout: float = BODY_TIMEOUT_SECONDS,
    ) -> None:
        self.app = app
        self.rates = RollingLimits(DEFAULT_WINDOWS if windows is None else windows)
        self.concurrency = dict(
            DEFAULT_CONCURRENCY if concurrency is None else concurrency
        )
        self.body_timeout = body_timeout
        self.active: dict[str, int] = dict.fromkeys(self.concurrency, 0)
        self.lock = Lock()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # The cheap liveness probe must remain available if the API is saturated.
        if scope["path"] == "/health" and scope["method"] == "GET":
            await self.app(scope, receive, send)
            return

        async def reject(status: int, code: str, detail: str, retry: int = 0) -> None:
            headers = {"Cache-Control": "no-store"}
            if retry:
                headers["Retry-After"] = str(retry)
            await JSONResponse(
                {"error": {"code": code, "message": detail}},
                status_code=status,
                headers=headers,
            )(scope, receive, send)

        groups = _groups(scope["path"])
        slots = tuple(group for group in groups if group in self.concurrency)
        with self.lock:
            busy = any(self.active[group] >= self.concurrency[group] for group in slots)
            retry = 1 if busy else self.rates.acquire(groups)
            if not retry:
                for group in slots:
                    self.active[group] += 1
        if retry:
            await reject(
                429,
                "rate_limited",
                "Demo request limit reached. Try again later.",
                retry,
            )
            return

        try:
            limit = (
                AUTH_BODY_BYTES
                if "auth" in groups
                else MCP_BODY_BYTES
                if "mcp" in groups
                else MAX_BODY_BYTES
            )
            lengths = [
                value
                for key, value in scope["headers"]
                if key.lower() == b"content-length"
            ]
            if len(lengths) > 1 or (
                lengths and (not lengths[0].isdigit() or len(lengths[0]) > 12)
            ):
                await reject(400, "invalid_content_length", "Invalid request length.")
                return
            declared = int(lengths[0]) if lengths else None
            if declared is not None and declared > limit:
                await reject(413, "request_too_large", "Request body is too large.")
                return
            body = bytearray()
            overflow = False
            try:
                with anyio.fail_after(self.body_timeout):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        if len(body) + len(chunk) > limit:
                            overflow = True
                            break
                        body.extend(chunk)
                        if not message.get("more_body", False):
                            break
            except TimeoutError:
                await reject(408, "request_timeout", "Request body timed out.")
                return
            if overflow:
                await reject(413, "request_too_large", "Request body is too large.")
                return
            if declared is not None and declared != len(body):
                await reject(400, "invalid_content_length", "Invalid request length.")
                return
            data = bytes(body)
            delivered = False

            async def replay() -> Message:
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": data, "more_body": False}
                # Preserve normal streaming disconnect/cancellation semantics.
                return await receive()

            await self.app(scope, replay, send)
        finally:
            with self.lock:
                for group in slots:
                    self.active[group] -= 1
