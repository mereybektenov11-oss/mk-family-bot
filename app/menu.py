"""Menu loading, derived tags and search. Task A."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from app.config import ROOT
from app.domain import MenuItem, ReplyLine, Restaurant, RestaurantName

MENU_PATH = ROOT / "data" / "menu.json"
OVERRIDES_PATH = ROOT / "data" / "menu_overrides.json"


class Menu:
    def __init__(self, items: Iterable[MenuItem], restaurants: Iterable[Restaurant]) -> None:
        self.items: tuple[MenuItem, ...] = tuple(items)
        self.restaurants: tuple[Restaurant, ...] = tuple(restaurants)
        self._by_id = {item.id: item for item in self.items}

    def get(self, item_id: str) -> MenuItem:
        """KeyError when the id is unknown."""
        return self._by_id[item_id]

    def restaurant(self, name: RestaurantName) -> Restaurant:
        raise NotImplementedError

    def of(self, name: RestaurantName) -> tuple[MenuItem, ...]:
        raise NotImplementedError

    def line(self, item_id: str, qty: int) -> ReplyLine:
        """The only place where a priced line is created."""
        raise NotImplementedError

    def mentions(self, item: MenuItem, word: str) -> bool:
        """True when name, composition or description contains the word in any form (stem of a WORD, not a substring)."""
        raise NotImplementedError

    def search(self, query: str, restaurant: RestaurantName | None = None, limit: int = 5) -> list[MenuItem]:
        """Dishes that satisfy EVERY meaningful word of the query, best first. [] when none does."""
        raise NotImplementedError

    def similar(self, query: str, limit: int = 3) -> list[MenuItem]:
        """Nearest real dishes when search() is empty: same dish noun, then cheaper, then heavier."""
        raise NotImplementedError


def load_menu(path: Path = MENU_PATH, overrides: Path = OVERRIDES_PATH) -> Menu:
    raise NotImplementedError
