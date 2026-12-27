"""Guest text -> Intent. Rules first; the model only fills what the rules did not understand. Task B."""

from __future__ import annotations

import logging
import re
from typing import Protocol

from pydantic import BaseModel, Field

from app.domain import Intent, Lang, Pending
from app.llm.errors import LLMError


class NluContext(BaseModel):
    """What short answers depend on."""

    lang: Lang = "ru"
    pending: list[Pending] = Field(default_factory=list)
    has_cart: bool = False
    allergy_open: bool = Field(default=False, description="An allergy was mentioned, but not to what.")


class Parsed(BaseModel):
    intent: Intent
    confident: bool = Field(description="False: ask the model, if there is one.")


class IntentProvider(Protocol):
    async def extract(self, text: str, ctx: NluContext) -> Intent:
        """Raises app.llm.errors.LLMError on any failure (timeout, rate limit, invalid output)."""
        ...


async def understand(text: str, ctx: NluContext, provider: IntentProvider | None) -> Intent:
    from app.nlu.rules import parse, real_dish

    result = parse(text, ctx)
    base = result.intent
    if provider is None or result.confident or "address" in ctx.pending or base.address:
        return base
    if sum(ch.isdigit() for ch in text) >= 7 or re.search(
        (
            r"\b(?:ул|мкр|пр|д|дом|кв|подъезд|адрес|проспект|улица|көше|үй|пәтер)\b|"
            r"\b[a-zа-яәғқңөұүіһ]{3,}\s*,?\s*\d"
        ),
        text,
        re.I,
    ):
        return base
    try:
        model = await provider.extract(text, ctx)
        if not isinstance(model, Intent):
            raise TypeError
        patch = model.model_dump(
            exclude_defaults=True,
            exclude={"lang", "yes_no", "address", "payment", "option", "consent", "keep_only", "additive"},
        )
        known = base.model_dump(exclude_defaults=True)
        if model.action == "recommend" and model.dish_query and not real_dish(model.dish_query):
            patch.pop("dish_query")  # "мягкое блюдо" is a wish, not a name to look up
        if base.dish_query and not real_dish(base.dish_query) and model.action != "unknown":
            for key in ("action", "dish_query", "quantity"):  # a guess of the rules, the model has read the phrase
                known.pop(key, None)
        elif base.dish_query:
            patch.pop("also", None)  # the rules have already split the dishes
        for key in ("allergies", "exclude"):
            merged = list(dict.fromkeys(known.get(key, []) + patch.get(key, [])))[:10]
            if merged:
                known[key] = merged
        if base.time and "time" in patch:
            known["time"] = patch["time"] | base.time.model_dump(exclude_defaults=True)
        return Intent.model_validate(patch | known | {"lang": base.lang}, strict=True)
    except (LLMError, ValueError, TypeError) as exc:
        logging.getLogger(__name__).warning("%s", type(exc).__name__)
        return base
