from collections.abc import Callable
from datetime import UTC, timedelta
from typing import Any

import httpx
import pytest

from app.analytics import calculate, period_start
from app.domain import Event
from app.insights import CALLS_A_DAY, GeminiWriter, Insights
from app.store import EventRow, Store
from tests.helpers import NOW, menu
from tests.test_dashboard import seed


def test_math() -> None:
    db = Store("sqlite://")
    seed(db, "a", NOW)
    db.set_order_status(seed(db, "b", NOW), "cancelled")
    rows = db.orders()
    ids = [x.id for x in menu().items[:2]]

    def event(sid: str, e: Event) -> EventRow:
        return EventRow(session_id=sid, channel="web", event=e, is_test=False, at=NOW)

    events = [event(s, Event(kind="proposed", item_ids=ids)) for s in ("a", "c")]
    events += [
        event("a", Event(kind=k, word="пример")) for k in ("request", "not_found", "upsell_offered", "upsell_accepted")
    ]
    result = calculate(rows, events, menu(), NOW + timedelta(seconds=60), None)
    assert result["new"] == 1 and result["amount"] == result["average"] == rows[1].quote.total
    assert result["conversion"] == 0.5 and result["upsell_rate"] == 1
    assert result["popular"] == result["missing"] == {"пример": 1}
    assert result["sold"][0]["sold"] == 2 and result["unchosen"][0]["proposed"] == 2
    assert result["unsold"] == [] and result["waiting_seconds"] == 60
    assert len(result["restaurants"]) == 8
    assert result["hours"] == {"15:00": 1} and result["days"] == {"2026-12-28": 1}
    assert period_start("today", NOW.astimezone(UTC)) == NOW.replace(hour=0)
    assert period_start("7d", NOW) == NOW.replace(hour=0) - timedelta(days=6)
    assert calculate(rows[1:] * 10, [], menu(), NOW, None)["unsold"]


class Writer:
    def __init__(self, change: Callable[[str], str]) -> None:
        self.change = change
        self.seen: list[list[str]] = []

    def write(self, facts: list[str]) -> list[str]:
        self.seen.append(facts)
        return [self.change(fact) for fact in facts]


def full() -> dict[str, Any]:
    db = Store("sqlite://")
    for name in range(10):
        seed(db, str(name), NOW)
    metrics = calculate(db.orders(), [], menu(), NOW, None)
    return metrics | {"offered": 9, "accepted": 4, "missing": {"секрет гостя 87011234567": 3}}


def test_model_words_the_facts_and_never_sees_a_guest() -> None:
    writer = Writer(lambda fact: "Итог: " + fact)
    service, metrics = Insights(writer), full()
    assert not service.write(metrics | {"count": 9}, NOW) and not writer.seen
    for _ in range(2):
        items = service.write(metrics, NOW)
    assert len(writer.seen) == 1 and "секрет" not in str(writer.seen)
    assert {item["by"] for item in items} == {"model"} and all("[" not in item["text"] for item in items)
    assert any(metrics["sold"][0]["name"] in item["text"] for item in items)
    assert any("секрет гостя 87011234567" in item["text"] for item in items)


@pytest.mark.parametrize(
    "change",
    [
        lambda fact: fact + " Это 90 заказов.",
        lambda fact: fact.replace("4 из", "9 из"),
        lambda fact: "Продажи выросли. " + fact,
        lambda fact: fact + " Это больше обычного.",
        lambda fact: fact.replace("не нашли", "нашли"),
        lambda fact: fact.replace("[A]", "Плов"),
        lambda fact: fact.replace("Чаще всего", "Реже всего"),
        lambda fact: fact.replace("согласились", "ответили отказом"),
        lambda fact: fact.replace("загруженный", "спокойный"),
        lambda fact: fact.replace("₸", "рублей"),
        lambda fact: fact + " Это лучше, чем вчера.",
    ],
)
def test_false_text_is_replaced_by_the_fact(change: Callable[[str], str]) -> None:
    metrics = full()
    plain = Insights(None).write(metrics, NOW)
    for item, fact in zip(Insights(Writer(change)).write(metrics, NOW), plain, strict=True):
        assert (item["by"] == "template" and item["text"] == fact["text"]) or change(fact["text"]) == item["text"]


def test_model_failure_and_daily_cap() -> None:
    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    metrics = full()
    broken = Insights(GeminiWriter("test", "model", 1, httpx.MockTransport(respond)))
    assert {item["by"] for item in broken.write(metrics, NOW)} == {"template"}
    writer = Writer(lambda fact: "Итог: " + fact)
    service = Insights(writer)
    for n in range(CALLS_A_DAY + 5):
        service.write(metrics | {"offered": 100 + n}, NOW)
    assert len(writer.seen) == CALLS_A_DAY
