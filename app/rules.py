"""Opening hours, delivery terms and the 60 minute rule. Pure functions, `now` is a parameter. Task A."""

from __future__ import annotations

from datetime import datetime

from app.domain import DeliveryInfo, Fulfilment, Restaurant, SlotInfo, TimeWish, Zone


def delivery_info(subtotal: int, zone: Zone) -> DeliveryInfo:
    raise NotImplementedError


def find_slot(restaurant: Restaurant | None, fulfilment: Fulfilment, now: datetime, wish: TimeWish | None) -> SlotInfo:
    """The slot to promise. `restaurant=None`: only the delivery hours are known."""
    raise NotImplementedError
