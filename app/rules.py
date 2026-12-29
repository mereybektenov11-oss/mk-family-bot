"""Absolute branch hours and delivery terms."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from app.domain import Branch, DeliveryInfo, Fulfilment, Restaurant, SlotInfo, TimeWish, Zone

_DAY = timedelta(days=1)


def delivery_info(subtotal: int, zone: Zone) -> DeliveryInfo:
    threshold = 7000 if zone == "city" else 15000
    return DeliveryInfo(
        zone=zone,
        subtotal=subtotal,
        free_from=threshold,
        free=subtotal >= threshold,
        missing=max(0, threshold - subtotal),
    )


def _clock(day: datetime, value: str) -> datetime:
    hours, minutes = map(int, value.split(":"))
    return day + timedelta(hours=hours, minutes=minutes)


def _intervals(branch: Branch | None, today: datetime, delivery: bool, days: int) -> list[tuple[datetime, datetime]]:
    windows = []
    for offset in range(-1, days + 1):
        day = today + _DAY * offset
        start = _clock(day, branch.opens) if branch else day
        end = _clock(day, branch.closes) if branch else day + _DAY
        if end <= start:
            end += _DAY
        if not delivery:
            windows.append((start, end))
            continue
        for date in (day, day + _DAY):
            left, right = max(start, date + timedelta(hours=10)), min(end, date + _DAY)
            if left < right:
                windows.append((left, right))
    return windows


def open_now(restaurant: Restaurant, now: datetime) -> bool:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return any(
        start <= now < end for branch in restaurant.branches for start, end in _intervals(branch, today, False, 1)
    )


def find_slot(restaurant: Restaurant | None, fulfilment: Fulfilment, now: datetime, wish: TimeWish | None) -> SlotInfo:
    """Choose the earliest feasible branch, preserving branch order on ties."""
    wish = wish or TimeWish()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    minimum = now + timedelta(hours=1)
    earliest = minimum.replace(minute=minimum.minute // 5 * 5, second=0, microsecond=0)
    if earliest < minimum:
        earliest += timedelta(minutes=5)
    target = earliest
    opening = False
    if not wish.asap:
        if wish.at:
            target = _clock(today, wish.at)
            if wish.day == "tomorrow" or (wish.day is None and now.hour >= 5 > target.hour):
                target += _DAY
            elif wish.vague and target < minimum:
                target += timedelta(hours=12)  # "в 8" said in the afternoon
            elif wish.day is None and target < now and target.hour < 12 <= now.hour:
                target += _DAY  # "в пять утра" said in the afternoon
        elif wish.in_minutes is not None:
            # A whole minute, rounded up: the confirmation compares the promised time by the minute.
            later = now + timedelta(minutes=wish.in_minutes, seconds=59, microseconds=999_999)
            target = later.replace(second=0, microsecond=0)
        elif wish.day == "tomorrow":
            opening = True
            target = today + _DAY
    too_soon = target < minimum and not opening
    wanted = earliest if too_soon else max(target, minimum)
    choices: list[SlotInfo] = []
    branches: tuple[Branch | None, ...] = restaurant.branches if restaurant else (None,)
    for branch in branches:
        windows = _intervals(branch, today, fulfilment == "delivery", max(2, (wanted - today).days + 1))
        for start, end in windows:
            if end <= wanted or (opening and start < target):
                continue
            at = max(start, wanted)
            reason: Literal["ok", "min_60", "after_close", "before_open"] = "ok"
            if too_soon and at == wanted:
                reason = "min_60"
            elif at > wanted and not opening:
                missed = any(now <= close <= wanted for _, close in windows)
                reason = "after_close" if missed or start.date() > wanted.date() else "before_open"
            choices.append(
                SlotInfo(
                    restaurant=restaurant.name if restaurant else None,
                    branch=branch.address if branch and fulfilment == "pickup" else None,
                    fulfilment=fulfilment,
                    at=at,
                    adjusted=reason != "ok",
                    reason=reason,
                )
            )
            break
    return min(choices, key=lambda choice: choice.at)
