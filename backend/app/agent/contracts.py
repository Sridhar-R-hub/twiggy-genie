"""Bounded, untrusted conversational input; no credentials in chat fields."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[ChatMessage] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def validate_conversation(self) -> "ChatRequest":
        if self.messages[-1].role != "user":
            raise ValueError("The final message must be from the user.")
        if sum(len(message.text) for message in self.messages) > 16000:
            raise ValueError("Conversation is too long.")
        for index, message in enumerate(self.messages):
            if message.role != ("user" if index % 2 == 0 else "assistant"):
                raise ValueError("Messages must alternate starting with the user.")
        return self


class ActionRequest(BaseModel):
    """Explicit customer-initiated MCP action, not a model dispatch surface."""

    model_config = ConfigDict(extra="forbid")

    name: Literal[
        "search_restaurants",
        "get_menu",
        "view_cart",
        "add_to_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    ]
    arguments: dict[str, Any] = Field(default_factory=dict, max_length=32)
