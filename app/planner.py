"""Choosing a restaurant, a set for people and budget, and one honest upsell. Pure functions. Task A."""

from __future__ import annotations

from app.domain import CartLine, MenuItem, ProposedSet, ReplyLine, Slots
from app.menu import Menu


def allowed(menu: Menu, item: MenuItem, slots: Slots) -> bool:
    """Spicy, vegetarian, exclude and allergy filters."""
    raise NotImplementedError


def propose(menu: Menu, slots: Slots, limit: int = 2) -> list[ProposedSet]:
    """Up to `limit` sets that satisfy ALL constraints, best first. [] when impossible."""
    raise NotImplementedError


def cheapest(menu: Menu, slots: Slots, limit: int = 2) -> list[ProposedSet]:
    """Cheapest real meal for everybody, ignoring the budget; each option from a different restaurant."""
    raise NotImplementedError


def upsell(menu: Menu, cart: list[CartLine], slots: Slots, limit: int = 2) -> list[ReplyLine]:
    """Drinks (then dessert) of the cart's own restaurant, qty 1. [] when nothing fits."""
    raise NotImplementedError
