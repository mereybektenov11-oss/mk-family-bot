"""Pure owner metrics over a bounded, time-filtered snapshot."""

from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Literal

from app.domain import TZ
from app.menu import Menu
from app.store import EventRow, OrderRow

Period = Literal["today", "7d", "30d", "all"]
LABELS = {"today": "Сегодня", "7d": "За 7 дней", "30d": "За 30 дней", "all": "За всё время"}
MIN_ORDERS = 10
PRODUCT_KEYS = ("sold", "unsold", "unchosen", "unsold_total", "product_note")
SHOWN = 20  # a list of 700 dishes helps nobody, the total is shown next to it
CUISINES = {
    "turkish": "Турецкая",
    "asian": "Азиатская",
    "fastfood": "Фастфуд",
    "bakery": "Выпечка",
    "eastern": "Восточная",
    "kazakh": "Казахская",
    "european": "Европейская",
    "coffee": "Кофе",
}


def period_start(period: Period, now: datetime) -> datetime | None:
    if period == "all":
        return None
    midnight = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days={"today": 0, "7d": 6, "30d": 29}[period])


def ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def summary(rows: list[OrderRow], now: datetime) -> dict[str, Any]:
    active = [o for o in rows if o.status != "cancelled"]
    amount = sum(o.quote.total for o in active)
    waits = [int((now - o.created_at).total_seconds()) for o in rows if o.status == "new"]
    return dict(
        new=len(waits),
        amount=amount,
        average=ratio(amount, len(active)),
        count=len(active),
        waiting_seconds=max(waits, default=None),
    )


def by_hour(rows: list[OrderRow]) -> dict[str, int]:
    active = [o for o in rows if o.status != "cancelled"]
    return dict(sorted(Counter(o.created_at.astimezone(TZ).strftime("%H:00") for o in active).items()))


def calculate(
    rows: list[OrderRow], events: list[EventRow], menu: Menu, now: datetime, restaurant: str | None
) -> dict[str, Any]:
    selected = [o for o in rows if not restaurant or o.quote.restaurant == restaurant]
    result = summary(selected, now)
    locations = {i.id: i.restaurant for i in menu.items}
    proposed: Counter[str] = Counter()
    sold: Counter[str] = Counter()
    popular: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    sessions: set[str] = set()
    for row in events:
        e = row.event
        ids = {i for i in e.item_ids if not restaurant or locations.get(i) == restaurant}
        if restaurant and not ids and e.restaurant != restaurant:
            continue
        kinds[e.kind] += 1
        if e.kind == "proposed":
            sessions.add(row.session_id)
        if e.kind in ("proposed", "upsell_offered"):
            proposed.update(ids)
        if e.kind == "request" and e.cuisine:
            popular[CUISINES[e.cuisine]] += 1
        if e.word and e.kind in ("request", "not_found"):
            word = " ".join(e.word.casefold().split())
            if word:
                (popular if e.kind == "request" else missing)[word] += 1
    active = [o for o in selected if o.status != "cancelled"]
    for order in active:
        for line in order.quote.lines:
            sold[line.item_id] += line.qty
    ordered = {line.item_id for order in selected for line in order.quote.lines}  # cancelled ones too
    products = []
    for item in menu.items:
        if restaurant and item.restaurant != restaurant:
            continue
        line = menu.line(item.id, 1)
        products.append(
            dict(
                item_id=item.id,
                name=line.name,
                price=line.unit_price,
                restaurant=item.restaurant,
                sold=sold[item.id],
                proposed=proposed[item.id],
            )
        )
    zero = sorted((p for p in products if not p["sold"]), key=lambda p: proposed[str(p["item_id"])], reverse=True)
    enough = result["count"] >= MIN_ORDERS
    locations_report = []
    for r in menu.restaurants:
        group = [o for o in rows if o.quote.restaurant == r.name]
        locations_report.append(dict(restaurant=r.name, menu_size=len(menu.of(r.name)), **summary(group, now)))
    accepted, offered = kinds["upsell_accepted"], kinds["upsell_offered"]
    converted = len(sessions.intersection(o.session_id for o in active))
    return result | dict(
        offered=offered,
        accepted=accepted,
        upsell_rate=ratio(accepted, offered),
        converted=converted,
        dialogs=len(sessions),
        conversion=ratio(converted, len(sessions)),
        popular=dict(popular.most_common(30)),
        missing=dict(missing.most_common(30)),
        sold=sorted((p for p in products if p["sold"]), key=lambda p: sold[str(p["item_id"])], reverse=True),
        unsold=zero[:SHOWN] if enough else [],
        unsold_total=len(zero) if enough else None,
        unchosen=[p for p in zero if p["proposed"] and p["item_id"] not in ordered][:SHOWN],
        product_note=None if enough else "Мало данных для вывода",
        restaurants=locations_report,
        hours=by_hour(selected),
        days=dict(sorted(Counter(o.created_at.astimezone(TZ).date().isoformat() for o in active).items())),
    )
