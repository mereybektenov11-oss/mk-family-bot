"""Choosing a restaurant, a set for people and budget, and one honest upsell. Pure functions. Task A."""

from __future__ import annotations

from collections.abc import Set as AbstractSet

from app.domain import CartLine, MenuItem, ProposedSet, ReplyLine, RestaurantName, Slots
from app.menu import Menu


def allowed(menu: Menu, item: MenuItem, slots: Slots) -> bool:
    """Spicy, vegetarian, exclude and allergy filters."""
    raise NotImplementedError


def propose(
    menu: Menu, slots: Slots, limit: int = 2, closed: AbstractSet[RestaurantName] = frozenset()
) -> list[ProposedSet]:
    """Up to `limit` sets that satisfy ALL constraints, best first. [] when impossible. Skips `closed`."""
    raise NotImplementedError


def cheapest(
    menu: Menu, slots: Slots, limit: int = 2, closed: AbstractSet[RestaurantName] = frozenset()
) -> list[ProposedSet]:
    """Cheapest real meal for everybody, ignoring the budget; each option from a different restaurant."""
    raise NotImplementedError


def upsell(menu: Menu, cart: list[CartLine], slots: Slots, limit: int = 1) -> list[ReplyLine]:
    """ONE fitting drink, dessert or salad of the cart's own restaurant. [] when nothing fits."""
    raise NotImplementedError
