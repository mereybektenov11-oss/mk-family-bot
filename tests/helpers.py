"""A guest for tests: rules-only NLU + engine, with every reply checked against the raw menu file."""

from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache
from typing import Any

from app.config import ROOT
from app.domain import TZ, CartLine, ProposedSet, Quote, Reply, ReplyLine, SessionState, SlotInfo, Stage
from app.engine import step
from app.menu import Menu, load_menu
from app.nlu import context
from app.nlu.rules import parse

NOW = datetime(2026, 12, 28, 15, 0, tzinfo=TZ)
KAZAKH = re.compile(r"[әғқңөұүһі]", re.IGNORECASE)
MONEY = re.compile(r"(\d[\d \u00a0\u202f]*)\s*(?:₸|тг|тенге|теңге)")


@lru_cache
def menu() -> Menu:
    return load_menu()


@lru_cache
def raw() -> dict[str, dict[str, Any]]:
    """The untouched file: tests must not trust our own loader for prices and tags."""
    data = json.loads((ROOT / "data" / "menu.json").read_text(encoding="utf-8"))
    return {row["id"]: row for row in data["menu"]}


def at(hour: int, minute: int = 0, day: int = 28) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def check_lines(lines: list[ReplyLine], total: int | None) -> None:
    for line in lines:
        row = raw()[line.item_id]
        assert (line.name, line.unit_price) == (row["name"], row["price_kzt"])
        assert line.amount == line.unit_price * line.qty
    assert len({raw()[line.item_id]["restaurant"] for line in lines}) <= 1, "one order = one restaurant"
    if total is not None:
        assert total == sum(line.amount for line in lines)


def check_reply(reply: Reply, state: SessionState | None = None) -> None:
    """Every dish and price in the structure is real, and every sum of money in the text comes from the structure."""
    assert reply.text.strip()
    assert len(reply.text) <= 4096
    check_lines(reply.lines, reply.total)
    for line in reply.later:
        row = raw()[line.item_id]
        assert (line.name, line.amount) == (row["name"], row["price_kzt"] * line.qty)
    for option in reply.options:
        check_lines(option.lines, option.total)
        assert {raw()[line.item_id]["restaurant"] for line in option.lines} == {option.restaurant}
    known: set[int] = {600, 7000, 15000}
    groups = [reply.lines, reply.later, reply.upsell, *(option.lines for option in reply.options)]
    known |= {value for group in groups for line in group for value in (line.unit_price, line.amount)}
    known |= {option.total for option in reply.options}
    known |= {option.per_person for option in reply.options if option.per_person}
    for option in reply.options:
        assert option.per_person is None or option.per_person <= option.total
    known |= {value for value in (reply.total,) if value is not None}
    for name in {raw()[x.item_id]["restaurant"] for x in reply.later}:
        known.add(sum(x.amount for x in reply.later if raw()[x.item_id]["restaurant"] == name))
    known.add(sum(x.amount for x in reply.later))
    known |= {note.amount for note in reply.notes if note.amount is not None}
    known |= {reply.data["budget"]} if reply.data.get("budget") else set()
    if reply.data.get("steps"):  # "до 10 000 ₸" is a numbered answer, not a price
        known |= {5000, 10000, 20000, 50000}
    if reply.delivery:
        known |= {reply.delivery.missing, reply.delivery.subtotal, reply.delivery.free_from}
    if state and state.slots.budget_kzt:
        known |= {state.slots.budget_kzt, state.slots.budget_total or 0}
    for match in MONEY.finditer(reply.text):
        assert int(re.sub(r"\D", "", match[1])) in known, f"{match[0]!r} is not in the reply structure: {reply.text}"


class Chat:
    def __init__(self, now: datetime = NOW, state: SessionState | None = None) -> None:
        self.now = now
        self.state = state or SessionState(session_id="test")
        self.orders: list[Quote] = []

    def say(self, text: str, now: datetime | None = None) -> Reply:
        ctx = context(menu(), self.state)
        before = self.state.model_copy(deep=True)
        previous = self.state
        result = step(menu(), self.state, parse(text, ctx).intent, now or self.now)
        assert previous == before, "step() must not mutate its input"
        self.state = result.state
        if result.order:
            self.orders.append(result.order)
        check_reply(result.reply, self.state)
        return result.reply


def cart_chat(*lines: tuple[str, int], stage: Stage = "details", now: datetime = NOW, **slots: Any) -> Chat:
    """A chat that starts with a filled cart, so a test does not depend on how the cart was built."""
    restaurant = raw()[lines[0][0]]["restaurant"]
    state = SessionState(session_id="test", stage=stage, upsell_offered=stage != "collecting")
    state = SessionState.model_validate(
        state.model_dump()
        | {
            "cart": [CartLine(item_id=item_id, qty=qty) for item_id, qty in lines],
            "slots": {"restaurant": restaurant, **slots},
        }
    )
    return Chat(now=now, state=state)


def all_lines(reply: Reply) -> list[ReplyLine]:
    return [*reply.lines, *(line for option in reply.options for line in option.lines)]


def note_codes(reply: Reply) -> set[str]:
    return {note.code for note in reply.notes}


def slot_of(reply: Reply, fulfilment: str) -> SlotInfo:
    return next(slot for slot in reply.slots if slot.fulfilment == fulfilment)


def words_of(item_id: str) -> str:
    row = raw()[item_id]
    return f"{row['name']} {row['composition']} {row['description']}".lower()


def propose_after(chat: Chat, first: str, *answers: str) -> list[ProposedSet]:
    """Say `first`, answer at most two rounds of questions, return the options."""
    reply = chat.say(first)
    for answer in answers:
        if reply.options:
            break
        assert reply.questions
        reply = chat.say(answer)
    assert reply.options, reply.text
    return reply.options
