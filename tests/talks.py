"""Whole conversations written by someone who has not seen the code, read by the rules and the real model.

Run: python -X utf8 -m tests.talks talks.json [--rules] [--quiet] [ids]
--quiet prints only ids and which expectation failed, never a phrase: for a set that must stay unseen.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

from app import engine, nlu
from app.config import Settings
from app.domain import Quote, SessionState
from app.nlu import NluContext, understand
from app.nlu.gemini import GeminiProvider
from tests.helpers import at, menu

NOON = at(13, 0)
CHOICES = ("proposal", "dish_choice", "switch_restaurant")
DETAILS = ("fulfilment", "zone", "address", "time", "payment")


class Guest:
    def __init__(self, talk: dict[str, Any], provider: Any) -> None:
        self.talk, self.provider = talk, provider
        self.state = SessionState(session_id=talk["id"])
        self.orders: list[Quote] = []
        self.log: list[str] = []
        self.seconds: list[float] = []

    def context(self) -> NluContext:
        make = getattr(nlu, "context", None)  # the runner also measures older versions
        if make:
            ctx: NluContext = make(menu(), self.state)
            return ctx
        return NluContext(lang=self.state.lang, pending=self.state.pending, has_cart=bool(self.state.cart))

    async def say(self, text: str) -> None:
        started = time.monotonic()
        ctx = self.context()
        intent = await understand(text, ctx, self.provider)
        self.seconds.append(time.monotonic() - started)
        result = engine.step(menu(), self.state, intent, NOON)
        self.state = result.state
        if hasattr(nlu, "private") and not nlu.private(text, ctx, intent):
            self.state.recent = [*self.state.recent, text[:200]][-2:]
        if result.order:
            self.orders.append(result.order)
        self.log.append(f"  > {text}\n  < {result.reply.kind} {self.state.pending} " + result.reply.text[:300])

    async def run(self) -> None:
        for text in self.talk["opening"]:
            await self.say(text)
        answers, edits = self.talk["answers"], list(self.talk.get("edits", []))
        for _ in range(22):
            if self.orders or self.state.stage == "cancelled":
                return
            asked = self.state.pending[0] if self.state.pending else ""
            step = "confirm" if asked == "confirm" else "details" if asked in DETAILS else ""
            due = next((edit for edit in edits if edit["when"] == step and self.state.cart), None)
            if due:
                edits.remove(due)
                await self.say(due["text"])
                continue
            text = answers.get("choice" if asked in CHOICES else asked)
            if not text:
                self.log.append(f"  ! no answer for {asked!r}")
                return
            await self.say(text)
            if asked == "confirm" and not self.orders:
                return

    def wrong(self) -> list[str]:
        want = self.talk["expect"]
        if not want["placed"]:
            return ["placed"] if self.orders else []
        if not self.orders:
            return ["not placed"]
        order = self.orders[0]
        lines = {line.item_id: line.qty for line in order.lines}
        mains = sum(line.qty for line in order.lines if line.group in ("main", "set", "breakfast", "kids"))
        checks = {
            "items": lambda v: lines == v,
            "restaurant": lambda v: order.restaurant == v,
            "fulfilment": lambda v: order.slot.fulfilment == v,
            "time": lambda v: f"{order.slot.at:%H:%M}" == v,
            "payment": lambda v: order.payment == v,
            "people": lambda v: order.people == v,
            "allergy": lambda v: v == any(note.startswith("Аллергия") for note in order.operator_notes),
            "max_total": lambda v: order.total <= v,
            "min_mains": lambda v: mains >= v,
        }
        return [key for key, value in want.items() if key in checks and not checks[key](value)]


def providers(config: Settings) -> Any:
    assert config.llm_api_key, "LLM_API_KEY is empty"
    key = config.llm_api_key.get_secret_value()
    names = [config.llm_model, getattr(config, "llm_spare_model", None)]
    return [GeminiProvider(key, name, config.llm_timeout_s) for name in names if name]


async def main() -> None:
    from app import service

    paths = [Path(a) for a in sys.argv[1:] if a.endswith(".json")]
    ids = {a for a in sys.argv[1:] if not a.startswith("--") and not a.endswith(".json")}
    talks = json.loads(paths[0].read_text(encoding="utf-8"))
    provider: Any = None
    if "--rules" not in sys.argv:
        clients = providers(Settings())
        meter = getattr(service, "Meter", None)
        provider = meter(clients, 14) if meter else service._Meter(clients[0], 14, time.monotonic)  # type: ignore[attr-defined]
    good: dict[str, list[int]] = {}
    slow: list[float] = []
    for talk in talks:
        if ids and talk["id"] not in ids:
            continue
        guest = Guest(talk, provider)
        await guest.run()
        failed = guest.wrong()
        slow += guest.seconds
        score = good.setdefault(talk["lang"], [0, 0])
        score[0] += not failed
        score[1] += 1
        if failed:
            print(talk["id"], talk["lang"], ", ".join(failed), flush=True)
            if "--quiet" not in sys.argv:
                print("\n".join(guest.log), "\n  want", talk["expect"], flush=True)
        if provider:  # a real evening is slower than this script: do not run out of the free minute
            await asyncio.sleep(max(0.0, len(guest.seconds) * 2.2 - sum(guest.seconds)))
    print({lang: f"{right}/{total}" for lang, (right, total) in good.items()})
    print("right", sum(r for r, _ in good.values()), "of", sum(t for _, t in good.values()))
    asked = sorted(s for s in slow if s > 0.05)
    if asked:
        print(
            f"model answers {len(asked)} of {len(slow)} messages, median {asked[len(asked) // 2]:.1f} s, "
            f"p95 {asked[int(len(asked) * 0.95)]:.1f} s, longest {asked[-1]:.1f} s"
        )
        print(dict(getattr(provider, "counts", {})))


if __name__ == "__main__":
    asyncio.run(main())
