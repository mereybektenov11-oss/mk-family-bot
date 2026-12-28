"""Numbers for the owner's panel. Every one is counted from saved orders and events, the model takes no part."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from app.menu import Menu
from app.store import EventRow, OrderRow

TOP = 8
ENOUGH_ORDERS = 10  # fewer orders say nothing about dishes that do not sell
CUISINES = {
    "turkish": "Турецкая кухня",
    "asian": "Азиатская кухня",
    "fastfood": "Фастфуд",
    "bakery": "Выпечка",
    "eastern": "Восточная кухня",
    "kazakh": "Казахская кухня",
    "european": "Европейская кухня",
    "coffee": "Кофе и десерты",
}


def period_start(now: datetime, days: int) -> datetime:
    """Midnight of the first day. One day means today."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)


def _top(names: Iterable[str]) -> list[dict[str, Any]]:
    ranked = sorted(Counter(names).items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"name": name, "count": count} for name, count in ranked[:TOP]]


def analytics(orders: Sequence[OrderRow], events: Sequence[EventRow], menu: Menu) -> dict[str, Any]:
    kept = [order for order in orders if order.status != "cancelled"]
    revenue = sum(order.quote.total for order in kept)
    by_kind: dict[str, list[EventRow]] = defaultdict(list)
    for row in events:
        by_kind[row.event.kind].append(row)

    asked = []
    for row in by_kind["request"]:
        if row.event.cuisine:
            asked.append(CUISINES[row.event.cuisine])
        if row.event.word:
            asked.append(row.event.word.lower())

    sold: Counter[str] = Counter()
    names = {}
    for order in kept:
        for line in order.quote.lines:
            sold[line.item_id] += line.qty
            names[line.item_id] = f"{line.name}, {order.quote.restaurant}"
    bought = {line.item_id for order in kept for line in order.quote.lines}
    offered = Counter(item for row in by_kind["proposed"] for item in set(row.event.item_ids))
    known = {item.id: item for item in menu.items}
    unsold = [
        {"id": item, "name": f"{known[item].name}, {known[item].restaurant}", "count": count}
        for item, count in sorted(offered.items(), key=lambda pair: (-pair[1], pair[0]))
        if item in known and item not in bought
    ]

    talks = {row.session_id for row in by_kind["proposed"]}
    ordered = {row.session_id for row in by_kind["order_confirmed"]}
    return {
        "new": sum(order.status == "new" for order in orders),
        "orders": len(kept),
        "revenue": revenue,
        "average": round(revenue / len(kept)) if kept else None,
        "upsell": {"offered": len(by_kind["upsell_offered"]), "accepted": len(by_kind["upsell_accepted"])},
        "reached": {"talks": len(talks | ordered), "ordered": len(ordered)},
        "asked": _top(asked),
        "missing": _top(row.event.word.lower() for row in by_kind["not_found"] if row.event.word),
        "sold": [{"id": item, "name": names[item], "count": count} for item, count in sold.most_common(TOP)],
        "unsold": unsold[:TOP] if len(kept) >= ENOUGH_ORDERS else None,
    }
