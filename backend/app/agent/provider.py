"""Bounded Gemini REST function calling with client-safe diagnostics."""

import re
from typing import Any

import anyio
import httpx

GEMINI_REQUEST_TIMEOUT_SECONDS = 60.0


class AgentError(Exception):
    """Static, client-safe failure category."""


_FINISH_ERRORS = {
    "MAX_TOKENS": "Gemini reached its output token limit.",
    "MALFORMED_FUNCTION_CALL": "Gemini generated a malformed function call.",
    "UNEXPECTED_TOOL_CALL": "Gemini generated an unexpected function call.",
    "SAFETY": "Gemini blocked the response for safety reasons.",
    "BLOCKLIST": "Gemini blocked the response.",
    "PROHIBITED_CONTENT": "Gemini blocked the response.",
    "SPII": "Gemini blocked the response for privacy reasons.",
    "RECITATION": "Gemini stopped due to a recitation restriction.",
}


def read_content(data: Any) -> dict[str, Any]:
    """Accept only a complete candidate; never expose provider-controlled errors."""
    if not isinstance(data, dict):
        raise AgentError("Gemini returned an invalid response.")
    feedback = data.get("promptFeedback")
    if isinstance(feedback, dict) and feedback.get("blockReason") not in (
        None,
        "BLOCK_REASON_UNSPECIFIED",
    ):
        raise AgentError("Gemini blocked the request.")
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise AgentError("Gemini returned no response candidates.")
    candidate = candidates[0]
    if not isinstance(candidate, dict):
        raise AgentError("Gemini returned an invalid response.")
    reason = candidate.get("finishReason")
    if reason is not None and reason != "STOP":
        message = _FINISH_ERRORS.get(reason) if isinstance(reason, str) else None
        raise AgentError(message or "Gemini stopped before completing its response.")
    content = candidate.get("content")
    if (
        not isinstance(content, dict)
        or content.get("role") != "model"
        or not isinstance(content.get("parts"), list)
        or not content["parts"]
        or any(not isinstance(part, dict) for part in content["parts"])
    ):
        raise AgentError("Gemini returned an invalid or empty response.")
    # Preserve the raw parts, including function-call IDs and thought signatures.
    return content


class GeminiProvider:
    def __init__(self, api_key: str, model: str):
        model = model.removeprefix("models/")
        if not re.fullmatch(r"gemini-[A-Za-z0-9._-]{1,120}", model):
            raise AgentError("Invalid Gemini model configuration.")
        self.api_key = api_key
        self.model = model

    async def generate(
        self,
        instruction: str,
        contents: list[dict[str, Any]],
        declarations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        config: dict[str, Any] = {
            "candidateCount": 1,
            "maxOutputTokens": 4096,
        }
        # Use a documented low-thinking setting for the selected model only.
        # Other configured models retain their existing temperature setting.
        if self.model in {
            "gemini-3.1-flash-lite",
            "gemini-3.1-flash-lite-preview",
            "gemini-3.5-flash-lite",
        }:
            config["thinkingConfig"] = {"thinkingLevel": "LOW"}
        else:
            config["temperature"] = 0.2

        body = {
            "systemInstruction": {"parts": [{"text": instruction}]},
            "contents": contents,
            "tools": [{"functionDeclarations": declarations}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
            "generationConfig": config,
        }
        try:
            # An HTTPX timeout alone is an inactivity limit. Also enforce a
            # wall-clock deadline for the complete provider exchange.
            with anyio.fail_after(GEMINI_REQUEST_TIMEOUT_SECONDS):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(GEMINI_REQUEST_TIMEOUT_SECONDS, connect=10.0),
                    follow_redirects=False,
                ) as client:
                    response = await client.post(
                        "https://generativelanguage.googleapis.com/v1beta/models/"
                        f"{self.model}:generateContent",
                        headers={"x-goog-api-key": self.api_key},
                        json=body,
                    )
            if response.status_code == 429:
                raise AgentError("Gemini rate or quota limit reached. Try again later.")
            if response.status_code in {401, 403}:
                raise AgentError("Gemini rejected the API credentials.")
            if response.status_code == 400:
                raise AgentError(
                    "Gemini rejected the request or tool schema (HTTP 400)."
                )
            if response.status_code == 404:
                raise AgentError("Configured Gemini model is unavailable (HTTP 404).")
            if response.status_code in {500, 502, 503, 504}:
                raise AgentError(
                    f"Gemini service is unavailable (HTTP {response.status_code})."
                )
            if not response.is_success:
                raise AgentError("Gemini service returned an unexpected HTTP status.")
            if len(response.content) > 2_000_000:
                raise AgentError("Gemini response exceeded the processing limit.")
            return read_content(response.json())
        except AgentError:
            raise
        except (httpx.TimeoutException, TimeoutError):
            raise AgentError(
                "Gemini exceeded its individual request timeout."
            ) from None
        except httpx.HTTPError:
            raise AgentError("Gemini network request failed.") from None
        except (KeyError, IndexError, TypeError, ValueError):
            raise AgentError("Gemini returned an invalid response.") from None
