"""Guest text -> Intent. Rules first; the model only fills what the rules did not understand. Task B."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, Field

from app.domain import Intent, Lang, Pending


class NluContext(BaseModel):
    """What short answers depend on."""

    lang: Lang = "ru"
    pending: list[Pending] = Field(default_factory=list)
    has_cart: bool = False


class Parsed(BaseModel):
    intent: Intent
    confident: bool = Field(description="False: ask the model, if there is one.")


class IntentProvider(Protocol):
    async def extract(self, text: str, ctx: NluContext) -> Intent:
        """Raises app.llm.errors.LLMError on any failure (timeout, rate limit, invalid output)."""
        ...


async def understand(text: str, ctx: NluContext, provider: IntentProvider | None) -> Intent:
    raise NotImplementedError
