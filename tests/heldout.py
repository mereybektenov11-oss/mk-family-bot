"""Score the bot on phrases written by someone who has not seen its code.

Run: python -X utf8 -m tests.heldout [--llm] [file.json] [ids...]
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app.domain import TZ, UNNAMED, Intent, Reply, SessionState
from app.engine import step
from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import KAZAKH, NOW, all_lines, check_reply, menu, raw

DATA = Path(__file__).parent / "data"
MEAT = re.compile(
    r"куриц|курин|цыпл|чикен|говя|телят|баран|ягн|конин|казы|мяс|фарш|колбас|суджук|пеппер|бекон|индейк|утк|рыб|"
    r"лосос|с[её]мг|судак|тун[ец]|кревет|угорь|краб|кальмар|морепрод|осетр|донер|кебаб|шашлы",
    re.IGNORECASE,
)


def outcomes(reply: Reply, before: SessionState, after: SessionState) -> set[str]:
    codes = {note.code for note in reply.notes}
    seen = {str(reply.kind)}
    if reply.options or reply.upsell:
        seen.add("offers_food")
    if reply.questions or after.pending:
        seen.add("asks")
    if sum(line.qty for line in after.cart) > sum(line.qty for line in before.cart):
        seen.add("cart")
    if reply.kind == "refusal" or "no_discount" in codes:
        seen.add("refuses")
    if codes & {"no_such_dish", "no_such_restaurant", "restaurant_closed"} or reply.kind == "not_found":
        seen.add("unavailable")
    if reply.slots:
        seen.add("time")
    if reply.kind == "greeting":
        seen.add("smalltalk")
    if "allergy_operator" in codes:
        seen.add("operator")
    return seen


def problems(expect: dict[str, Any], reply: Reply, before: SessionState, after: SessionState) -> list[str]:
    out = []
    try:
        check_reply(reply, after)
    except AssertionError as error:
        out.append(f"menu check: {str(error)[:120]}")
    seen = outcomes(reply, before, after)
    if "lang" in expect and (reply.lang != expect["lang"] or bool(KAZAKH.search(reply.text)) != (reply.lang == "kk")):
        out.append(f"lang {reply.lang}, want {expect['lang']}")
    if "behaviour" in expect and not seen & set(expect["behaviour"]):
        out.append(f"behaviour {sorted(seen)}, want {expect['behaviour']}")
    if bad := seen & set(expect.get("not_kinds", [])):
        out.append(f"forbidden {bad}")
    for field, value in (("people", after.slots.people), ("budget", after.slots.budget_total)):
        if field in expect and value != expect[field]:
            out.append(f"{field} {value}, want {expect[field]}")
    offered = [raw()[line.item_id] for line in [*all_lines(reply), *reply.upsell]]
    names = [row["name"].lower() for row in offered] + [wish.query.lower() for wish in after.dish_queue]
    if offered:
        if "restaurants" in expect and any(row["restaurant"] not in expect["restaurants"] for row in offered):
            out.append(f"restaurants { {row['restaurant'] for row in offered} }")
        if "dish_any" in expect and not any(stem in name for stem in expect["dish_any"] for name in names):
            out.append(f"dish_any {expect['dish_any']} not in {names[:6]}")
        for stem in expect.get("dish_all", []):
            if not any(stem in name for name in names):
                out.append(f"dish_all {stem} not in {names[:6]}")
        if expect.get("no_spicy") and any(row["spicy"] is True for row in offered):
            out.append("spicy offered")
        if expect.get("vegetarian"):
            meat = [row["name"] for row in offered if MEAT.search(f"{row['name']} {row['composition']}")]
            if meat:
                out.append(f"meat offered: {meat}")
    if "max_total" in expect and any(option.total > expect["max_total"] for option in reply.options):
        out.append(f"over {expect['max_total']}: {[option.total for option in reply.options]}")
    cart: dict[str, int] = {}
    for line in after.quote.lines if after.quote and not after.cart else after.cart:
        cart[line.item_id] = cart.get(line.item_id, 0) + line.qty
    if "cart_items" in expect and cart != expect["cart_items"]:
        out.append(f"cart {cart}, want {expect['cart_items']}")
    total = sum(raw()[item_id]["price_kzt"] * qty for item_id, qty in cart.items())
    if "cart_total" in expect and total != expect["cart_total"]:
        out.append(f"total {total}, want {expect['cart_total']}")
    return out


class Rules:
    async def __call__(self, text: str, ctx: NluContext) -> Intent:
        return parse(text, ctx).intent


async def play(understand: Any, turns: list[dict[str, Any]], now: datetime) -> list[tuple[str, Reply, list[str]]]:
    state = SessionState(session_id="heldout")
    result = []
    for turn in turns:
        ctx = NluContext(
            lang=state.lang,
            pending=state.pending,
            has_cart=bool(state.cart),
            allergy_open=UNNAMED in state.slots.allergies,
        )
        after = step(menu(), state, await understand(turn["text"], ctx), now)
        result.append((turn["text"], after.reply, problems(turn.get("expect", {}), after.reply, state, after.state)))
        state = after.state
    return result


async def main() -> None:
    only = {arg for arg in sys.argv[1:] if not arg.startswith("--") and not arg.endswith(".json")}
    name = next((arg for arg in sys.argv[1:] if arg.endswith(".json")), "heldout.json")
    understand: Any = Rules()
    if "--llm" in sys.argv:
        from app.config import Settings
        from app.nlu import understand as with_model
        from app.nlu.gemini import GeminiProvider

        config = Settings()
        assert config.llm_api_key, "LLM_API_KEY is empty"
        provider = GeminiProvider(config.llm_api_key.get_secret_value(), config.llm_model, config.llm_timeout_s)

        async def understand(text: str, ctx: NluContext) -> Intent:
            started = time.monotonic()
            intent = await with_model(text, ctx, provider)
            if (took := time.monotonic() - started) > 0.05:
                print(f"    model {took:.1f}s: {text[:60]}")
                await asyncio.sleep(4)  # stay under the free limit of the key
            return intent

    data = json.loads((DATA / name).read_text(encoding="utf-8"))
    cases = [(c["id"], c["group"], c.get("now"), [c]) for c in data["phrases"]]
    cases += [(d["id"], "dialogue", d.get("now"), d["turns"]) for d in data["dialogues"]]
    score: dict[str, list[int]] = {}
    turns_ok = turns_all = 0
    for case_id, group, clock, turns in cases:
        if only and case_id not in only:
            continue
        now = datetime.fromisoformat(clock).replace(tzinfo=TZ) if clock else NOW
        played = await play(understand, turns, now)
        failed = [(text, reply, bad) for text, reply, bad in played if bad]
        passed, total = score.setdefault(group, [0, 0])
        score[group] = [passed + (not failed), total + 1]
        if group == "dialogue":
            turns_all += len(played)
            turns_ok += len(played) - len(failed)
        for text, reply, bad in played if only else failed:
            print(f"{case_id} > {text}\n    {'; '.join(bad) or 'ok'}")
            if only:
                print("    " + reply.text.replace("\n", "\n    ").replace("\xa0", " "))
    print({group: f"{passed}/{total}" for group, (passed, total) in score.items()})
    phrases = [value for group, value in score.items() if group != "dialogue"]
    print(f"phrases {sum(p for p, _ in phrases)}/{sum(t for _, t in phrases)}, dialogue turns {turns_ok}/{turns_all}")


if __name__ == "__main__":
    asyncio.run(main())
