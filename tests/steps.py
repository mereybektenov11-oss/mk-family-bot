"""Every step of an order said in many ways, then random whole orders made of the same phrases.

The phrases are written by someone who has not seen the code.
Run: python -X utf8 -m tests.steps bank_dev.json [--quiet] [--llm]
--llm asks the real model about the phrases that the rules alone get wrong.
"""

from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tests import helpers
from tests.helpers import Chat, at, menu

DATA = Path(__file__).parent / "data"
LLM_SAMPLE = 5
LLM_ORDERS = 15
NOON = at(13, 0)
# One dish with a plain name from several restaurants.
DISHES = ["MK059", "MK033", "MK107", "MK544", "MK445"]
READY = ["доставка", "город, ул. Примерная 5, кв 12", "в 18:00", "картой"]
KINDS = {"cash": "cash", "card": "card", "kaspi": "kaspi"}


def ordered(seed: int, qty: int = 2) -> Chat:
    item = menu().get(DISHES[seed % len(DISHES)])
    chat = Chat(now=NOON)
    chat.say(f"{item.restaurant}: {item.name}, {qty} шт")
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [(item.id, qty)], item.name
    return chat


def at_step(seed: int, *said: str, qty: int = 2) -> Chat:
    chat = ordered(seed, qty)
    if chat.state.pending == ["upsell"]:
        chat.say("нет")
    for text in said:
        chat.say(text)
    return chat


def check(category: str, phrase: Any, seed: int) -> bool:
    text = phrase["text"] if isinstance(phrase, dict) else phrase
    if category == "people":
        chat = Chat(now=NOON)
        chat.say(text)
        return bool(chat.state.slots.people == phrase["people"])
    if category == "decline_extra":
        chat = next(c for c in (ordered(seed + k) for k in range(5)) if c.state.pending == ["upsell"])
    elif category in ("confirm", "not_confirm"):
        chat = at_step(seed, *READY)
        assert chat.state.pending == ["confirm"]
    elif category == "time" or category in KINDS:
        chat = at_step(seed, *READY[:2])
    elif category == "address":
        chat = at_step(seed, READY[0])
    else:
        chat = at_step(seed, qty=3 if category == "make_two" else 2)
    cart = [(line.item_id, line.qty) for line in chat.state.cart]
    reply = chat.say(text)
    state, slots = chat.state, chat.state.slots
    after = [(line.item_id, line.qty) for line in state.cart]
    if category == "confirm":
        return len(chat.orders) == 1
    if category == "not_confirm":
        return not chat.orders
    if category == "cancel":
        return state.stage == "cancelled"
    if category == "one_more":
        return after == [(cart[0][0], cart[0][1] + 1)]
    if category == "make_two":
        return after == [(cart[0][0], 2)]
    calm = after == cart and state.stage != "cancelled" and "dish_choice" not in state.pending
    calm = calm and "switch_restaurant" not in state.pending
    if category == "decline_extra":
        return calm and state.pending != ["upsell"]
    if category == "done":
        return calm and reply.kind != "fallback"
    if category in ("delivery", "pickup"):
        return calm and slots.fulfilment == category
    if category == "address":
        return calm and phrase["house"] in (slots.address or "") and slots.zone == "city"
    if category == "time":
        return calm and bool(slots.time and slots.time.at == phrase["at"])
    return calm and slots.payment == KINDS[category]


def whole_order(bank: dict[str, Any], lang: str, seed: int) -> tuple[bool, list[str]]:
    rng = random.Random(seed)
    pick: Callable[[str], Any] = lambda name: rng.choice(bank[name][lang])  # noqa: E731
    chat = ordered(seed)
    cart = chat.state.cart
    said: list[str] = []
    when, pay = pick("time"), rng.choice(sorted(KINDS))
    turns = [pick("decline_extra")] if chat.state.pending == ["upsell"] else []
    pickup = rng.random() < 0.4
    turns += [pick("pickup")] if pickup else [pick("delivery"), pick("address")["text"]]
    turns += [when["text"], pick(pay)] if rng.random() < 0.5 else [f"{when['text']}, {pick(pay)}"]
    for text in [*turns, pick("confirm")]:
        reply = chat.say(text)
        said.append(f"{text}  ->  {reply.kind} {chat.state.pending}")
    if len(chat.orders) != 1:
        return False, said
    order = chat.orders[0]
    lines = [(line.item_id, line.qty) for line in order.lines]
    good = lines == [(line.item_id, line.qty) for line in cart] and order.payment == pay
    good = good and order.slot.at == at(*map(int, when["at"].split(":")))
    return good and (order.slot.fulfilment == "pickup") == pickup, said


def with_model() -> None:
    """The chat in tests.helpers reads phrases through the same function as the running bot."""
    from app.config import Settings
    from app.nlu import NluContext, Parsed, understand
    from app.nlu.gemini import GeminiProvider

    config = Settings()
    assert config.llm_api_key, "LLM_API_KEY is empty"
    provider = GeminiProvider(config.llm_api_key.get_secret_value(), config.llm_model, config.llm_timeout_s)
    loop = asyncio.new_event_loop()

    def read(text: str, ctx: NluContext) -> Parsed:
        started = time.monotonic()
        intent = loop.run_until_complete(understand(text, ctx, provider))
        if time.monotonic() - started > 0.05:
            time.sleep(4)  # stay under the free limit of the key
        return Parsed(intent=intent, confident=True)

    helpers.parse = read  # type: ignore[attr-defined]


def main() -> None:
    bank = json.loads((DATA / sys.argv[1]).read_text(encoding="utf-8"))
    quiet = "--quiet" in sys.argv
    right = total = 0
    for category, languages in bank.items():
        for lang, phrases in languages.items():
            failed = [p for seed, p in enumerate(phrases) if not check(category, p, seed)]
            if "--llm" in sys.argv and failed:
                rules, tried = helpers.parse, failed[:LLM_SAMPLE]  # type: ignore[attr-defined]
                with_model()
                still = [p for p in tried if not check(category, p, phrases.index(p))]
                helpers.parse = rules  # type: ignore[attr-defined]
                print(f"{category:14} {lang} model fixed {len(tried) - len(still)} of {len(tried)}", flush=True)
                for phrase in () if quiet else still:
                    print("       still wrong:", phrase)
                continue
            right, total = right + len(phrases) - len(failed), total + len(phrases)
            print(f"{category:14} {lang} {len(phrases) - len(failed)}/{len(phrases)}")
            for phrase in () if quiet else failed:
                print("      ", phrase)
    if "--llm" in sys.argv:
        with_model()
        for lang in ("ru", "kk"):
            done = [whole_order(bank, lang, seed) for seed in range(LLM_ORDERS)]
            print(f"whole orders with the model {lang} {sum(ok for ok, _ in done)}/{LLM_ORDERS}", flush=True)
            for _, said in [r for r in done if not r[0]][: 0 if quiet else 6]:
                print("   ---", *said, sep="\n      ")
        return
    print(f"phrases {right}/{total}")
    for lang in ("ru", "kk"):
        results = [whole_order(bank, lang, seed) for seed in range(100)]
        print(f"whole orders {lang} {sum(ok for ok, _ in results)}/100")
        for _, said in [r for r in results if not r[0]][: 0 if quiet else 6]:
            print("   ---", *said, sep="\n      ")


if __name__ == "__main__":
    main()
