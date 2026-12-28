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


def may_answer(model: Intent, base: Intent, text: str, ctx: NluContext) -> bool:
    from app.nlu.rules import objects

    asked = ctx.pending[0] if ctx.pending else ""
    if model.yes_no == "no":
        return asked in ("upsell", "proposal", "dish_choice", "switch_restaurant", "confirm")
    if asked not in ("upsell", "confirm"):
        return False
    said = (model.model_dump(exclude_defaults=True).keys() | base.model_dump(exclude_defaults=True).keys()) - {
        "lang", "action", "yes_no", "choice_words",
    }  # fmt: skip
    return not said and not objects(text) and model.action in ("answer", "checkout", "thanks", "unknown")


def personal(text: str) -> bool:
    """Looks like a phone or an address: such a text never goes to the model."""
    return sum(ch.isdigit() for ch in text) >= 7 or bool(
        re.search(
            (
                r"\b(?:ул|мкр|пр|д|дом|кв|подъезд|адрес|проспект|улица|көше|үй|пәтер)\b|"
                r"\b[a-zа-яәғқңөұүіһ]{3,}\s*,?\s*\d"
            ),
            text,
            re.I,
        )
    )


async def understand(text: str, ctx: NluContext, provider: IntentProvider | None) -> Intent:
    from app.nlu.rules import parse, real_dish

    result = parse(text, ctx)
    base = result.intent
    if provider is None or result.confident or "address" in ctx.pending or base.address or personal(text):
        return base
    try:
        model = await provider.extract(text, ctx)
        if not isinstance(model, Intent):
            raise TypeError
        patch = model.model_dump(
            exclude_defaults=True,
            exclude={"lang", "address", "option", "consent", "keep_only"},
        )
        # The model answers only the question that was asked, and a yes to the order must pass the rules too.
        if "payment" not in ctx.pending:
            patch.pop("payment", None)
        if model.yes_no and not may_answer(model, base, text, ctx):
            patch.pop("yes_no")
        if not ctx.has_cart:
            patch.pop("additive", None)
            patch.pop("corrected", None)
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
