from datetime import UTC, timedelta

import httpx

from app.analytics import calculate, period_start
from app.domain import Event
from app.insights import GeminiWriter, Insights, TemplateWriter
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
    assert result["hours"] == {"15:00": 2} and result["days"] == {"2026-12-28": 2}
    assert period_start("today", NOW.astimezone(UTC)) == NOW.replace(hour=0)
    assert period_start("7d", NOW) == NOW.replace(hour=0) - timedelta(days=6)
    assert calculate(rows[1:] * 10, [], menu(), NOW, None)["unsold"]


def test_writer() -> None:
    calls = []

    def respond(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '["Чек 999","Всего 10"]'}]}}]})

    service = Insights(GeminiWriter("test", "model", 1, httpx.MockTransport(respond)))
    assert not service.write(9, 100, NOW) and not calls
    for _ in range(2):
        assert service.write(10, 100, NOW) == Insights(TemplateWriter()).write(10, 100, NOW)
    assert len(calls) == 1
