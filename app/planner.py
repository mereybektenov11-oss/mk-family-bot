"""Meal selection and pairing within one restaurant."""

from __future__ import annotations

import re
from collections.abc import Set as AbstractSet
from math import ceil

from app.domain import CartLine, MenuItem, ProposedSet, ReplyLine, RestaurantName, Slots
from app.menu import Menu
from app.text import roots

_CUISINES: dict[str, tuple[RestaurantName, ...]] = {
    "asian": ("Wok Point", "Afsona Family"),
    "turkish": ("Taksim Fast Food", "NAN Cakes&Bakes"),
    "fastfood": ("Taksim Fast Food", "Friday"),
    "bakery": ("NAN Cakes&Bakes",),
    "eastern": ("AFSONA", "Afsona Family"),
    "kazakh": ("Sarqyt", "AFSONA"),
    "european": ("Traveler's Coffee", "NAN Cakes&Bakes"),
    "coffee": ("Traveler's Coffee",),
}
_SIGNATURE = {
    "kazakh": "бешбармак",
    "eastern": "плов",
    "turkish": "донер",
    "asian": "воккер",
    "fastfood": "бургер",
    "european": "паста",
}

# The restaurants cook several cuisines: these dishes do not answer a request for the given one.
_WESTERN = r"пицц|бургер|burger|сэндвич|паста|стейк|чикен"
_FOREIGN = {
    "asian": _WESTERN + "|кебаб|донер|дурум",
    "kazakh": _WESTERN + r"|турецкая|пиде|дурум|донер|лазан|цезар",
    "eastern": _WESTERN + "|японск|цезар",
    "turkish": _WESTERN + "|азия",
}


def allowed(menu: Menu, item: MenuItem, slots: Slots) -> bool:
    no_meat = any(roots(word) & roots("мясо") for word in (*slots.exclude, *slots.allergies))
    return (
        not (slots.spicy == "no" and item.spicy)
        and (not slots.vegetarian or item.protein == "none")
        # "No meat" without being a vegetarian: a filling we do not know may be meat.
        and not (no_meat and item.group != "drink" and item.protein == "unknown")
        # With an allergy a dish without any description is not offered at all.
        and not (slots.allergies and item.group != "drink" and not f"{item.composition}{item.description}".strip())
        and not any(menu.mentions(item, w) for w in slots.exclude + slots.allergies)
    )


def _names(menu: Menu, slots: Slots) -> tuple[RestaurantName, ...]:
    if slots.restaurant:
        return (slots.restaurant,)
    if slots.cuisine:
        return _CUISINES[slots.cuisine]
    return tuple(r.name for r in menu.restaurants)


def _main(i: MenuItem) -> bool:
    return i.group == "set" or (i.group == "main" and (i.weight_g is None or i.weight_g >= 300))


def _price(i: MenuItem) -> tuple[int, int]:
    return i.price_kzt, -(i.weight_g or 0)


def _has_drink(i: MenuItem) -> bool:
    return i.group == "drink" or (
        i.group == "set"
        and bool(
            roots(i.composition)
            & roots("чай кофе кола cola компот сок вода айран морс лимонад напиток ти спрайт фанта")
        )
    )


def _extras(menu: Menu, items: list[MenuItem], lines: list[ReplyLine], people: int, remaining: int) -> None:
    if not any(_has_drink(menu.get(line.item_id)) for line in lines):
        drinks = [i for i in items if i.group == "drink" and i.price_kzt <= remaining]
        if drinks:

            def portions(i: MenuItem) -> int:
                return ceil(people / max(1, (i.volume_ml or 0) // 250))

            drink = min(drinks, key=lambda i: (i.price_kzt * portions(i), i.price_kzt))
            qty = min(portions(drink), remaining // drink.price_kzt)
            lines.append(menu.line(drink.id, qty))
            remaining -= lines[-1].amount
    sides = [i for i in items if i.group in ("side", "salad") and i.price_kzt <= remaining]
    if sides:
        count = ceil(people / 3)
        side = max(sides, key=lambda i: i.price_kzt * min(count, remaining // i.price_kzt))
        lines.append(menu.line(side.id, min(count, remaining // side.price_kzt)))


def _options(menu: Menu, name: RestaurantName, slots: Slots, lowest: bool) -> list[ProposedSet]:
    children = slots.children or 0
    people = max(slots.people or 1, children)
    adults = people - children
    veg = 0 if slots.vegetarian else min(slots.veg_people or 0, adults)
    budget = None if lowest else slots.budget_total
    items = [i for i in menu.of(name) if allowed(menu, i, slots)]
    kids = sorted((i for i in items if i.group == "kids"), key=_price)
    if children and not kids:
        return []
    child_lines = [menu.line(kids[0].id, children)] if children else []
    child_cost = sum(line.amount for line in child_lines)
    veg_lines = []
    if veg:
        meatless = slots.model_copy(
            update={
                "vegetarian": True,
                "exclude": [*slots.exclude, *(("молоко", "сыр", "яйца") if slots.vegan_part else ())],
            }
        )
        plain = [i for i in items if i.group == "main" and i.serves == 1 and allowed(menu, i, meatless)]
        if not plain and slots.vegan_part:  # the menu has hardly any vegan main dish: a filling salad or a side
            plain = [
                i
                for i in items
                if i.group in ("soup", "salad", "side") and (i.weight_g or 0) >= 150 and allowed(menu, i, meatless)
            ]
        if not plain:
            return []
        # Half of an even share of the budget may go to these dishes, so that the rest of the table is not left out.
        share = budget / people if budget else None
        fair = [i for i in plain if share is None or i.price_kzt <= share] or plain
        veg_lines = [menu.line((max if share else min)(fair, key=_price).id, veg)]
        adults -= veg
        child_lines = [*veg_lines, *child_lines]
        child_cost = sum(line.amount for line in child_lines)
    if budget is not None and child_cost > budget:
        return []
    if not adults:
        return [
            ProposedSet(
                restaurant=name,
                lines=child_lines,
                total=child_cost,
                serves=people,
                veg_items=[line.item_id for line in veg_lines],
                reason="cheapest" if lowest else "kids",
            )
        ]

    def cost(i: MenuItem) -> int:
        return ceil(adults / i.serves) * i.price_kzt

    def fits(i: MenuItem) -> bool:
        return budget is None or child_cost + cost(i) <= budget

    foreign = _FOREIGN.get(slots.cuisine or "") if not slots.restaurant else None

    def suits(i: MenuItem) -> bool:
        return not (foreign and re.search(foreign, f"{i.category} {i.name}".lower()))

    mains = [i for i in items if _main(i) and fits(i) and suits(i)]
    if not mains:
        mains = [i for i in items if i.group == "breakfast" and fits(i)]
    mains.sort(key=lambda i: (cost(i), -(i.weight_g or 0)))
    if lowest:
        mains = mains[:1]
    signature = _SIGNATURE.get(slots.cuisine or "") if not slots.restaurant else None
    ranked: list[tuple[tuple[int, ...], ProposedSet]] = []
    singles = [i for i in mains if i.group == "main" and i.serves == 1]
    for i in mains:
        qty = ceil(adults / i.serves)
        lines = [menu.line(i.id, qty), *child_lines]
        if budget is not None and adults >= 4 and i in singles:
            # Split a group order with another equally suitable, affordable main.
            other = next(
                (j for j in singles if j.spicy == i.spicy and j.price_kzt <= i.price_kzt and j.name != i.name), None
            )
            if other:
                half = adults // 2
                lines = [menu.line(i.id, adults - half), menu.line(other.id, half), *child_lines]
        shared = adults > 1 and adults <= i.serves <= ceil(adults * 1.25)
        reason = "fits_budget" if budget is not None else "meal"
        if slots.restaurant:
            reason = "restaurant_match"
        elif slots.cuisine:
            reason = "cuisine_match"
        if shared:
            reason = "shared_dish"
        if slots.vegetarian:
            reason = "vegetarian"
        if budget is not None:
            _extras(menu, items, lines, people, budget - sum(line.amount for line in lines))
        total = sum(line.amount for line in lines)
        option = ProposedSet(
            restaurant=name,
            lines=lines,
            total=total,
            serves=qty * i.serves + children + veg,
            veg_items=[line.item_id for line in veg_lines],
            per_person=total // people if people >= 4 else None,
            reason="cheapest" if lowest else reason,
        )
        mismatch = int(i.spicy != (slots.spicy == "yes"))
        rank: tuple[int, ...]
        if budget is None:
            featured = bool(signature and roots(signature) & roots(i.name) and i.serves == 1)
            rank = (mismatch, 0 if shared else 1 if featured else 2, option.serves - people, total)
        else:
            balanced = any(line.group in ("drink", "side", "salad") for line in lines)
            drinks = sum(
                line.qty * max(1, (menu.get(line.item_id).volume_ml or 0) // 250)
                for line in lines
                if line.group == "drink"
            )
            rank = (mismatch, int(not balanced), int(i.group == "set" or i.serves > 1), int(drinks < people), -total)
        ranked.append((rank, option))
    ranked.sort(key=lambda pair: pair[0])
    unique: dict[tuple[tuple[str, int], ...], ProposedSet] = {}
    for _, option in ranked:
        content = tuple(sorted((line.item_id, line.qty) for line in option.lines))
        unique.setdefault(content, option)
    return list(unique.values())


def propose(
    menu: Menu, slots: Slots, limit: int = 2, closed: AbstractSet[RestaurantName] = frozenset()
) -> list[ProposedSet]:
    choices = []
    for name in _names(menu, slots):
        if name in closed:
            continue
        options = _options(menu, name, slots, False)
        if not options:
            continue
        if slots.restaurant or slots.cuisine:
            return options[: max(0, limit)]
        choices.append(options[0])

    def rank(o: ProposedSet) -> tuple[bool, bool, bool, int]:
        first = o.lines[0]
        mismatch = menu.get(first.item_id).spicy != (slots.spicy == "yes")
        return (first.group == "breakfast", mismatch, len(o.lines) == 1, -o.total if slots.budget_total else o.total)

    return sorted(choices, key=rank)[: max(0, limit)]


def cheapest(
    menu: Menu, slots: Slots, limit: int = 2, closed: AbstractSet[RestaurantName] = frozenset()
) -> list[ProposedSet]:
    choices = []
    for name in _names(menu, slots):
        if name not in closed and (options := _options(menu, name, slots, True)):
            choices.append(options[0])
            if slots.cuisine:
                break
    return sorted(choices, key=lambda o: (o.total, -(menu.get(o.lines[0].item_id).weight_g or 0)))[: max(0, limit)]


_PAIRINGS = {
    r"плов|бешбармак|мант": ("чай", "компот", "айран"),
    r"донер|дурум|кебаб|шашлы": ("айран", "кола"),
    r"пицц|бургер|burger": ("кола", "лимонад"),
    r"рамен|вок|wok|ролл": ("кола", "ти", "лимонад"),
}


def upsell(menu: Menu, cart: list[CartLine], slots: Slots, limit: int = 1) -> list[ReplyLine]:
    if not cart or limit <= 0:
        return []
    ordered = [menu.get(line.item_id) for line in cart]
    total = sum(menu.line(line.item_id, line.qty).amount for line in cart)
    names = " ".join(i.name + " " + i.composition for i in ordered).lower()
    groups: tuple[str, ...] = ("drink",)
    preferred: tuple[str, ...] = ()
    if any(
        i.group == "breakfast" or roots(i.name) & roots("латте кофе капучино американо раф эспрессо") for i in ordered
    ):
        groups = ("dessert", "pastry", "salad")
    elif any(_has_drink(i) for i in ordered):
        groups = ("dessert", "salad")
    else:
        preferred = next((words for pattern, words in _PAIRINGS.items() if re.search(pattern, names)), ())
        if not preferred and any(i.group == "soup" for i in ordered):
            groups = ("bread", "drink")
    budget = slots.budget_total
    candidates = [
        i for i in menu.of(ordered[0].restaurant) if i.group in groups and i not in ordered and allowed(menu, i, slots)
    ]
    if budget is not None and "drink" not in groups:
        # The set is complete already: a dessert is worth offering only inside the budget.
        candidates = [i for i in candidates if total + i.price_kzt <= budget]
    affordable = [i for i in candidates if i.price_kzt * 5 <= total * 2]

    def kind(i: MenuItem) -> str:
        if i.group != "drink":
            return i.group
        words = roots(i.name)
        if "cola" in words:
            return "кола"
        for word in (*preferred, "чай", "лимонад", "компот", "сок", "вода", "морс", "айран"):
            if roots(word) & words:
                return word
        return i.name.lower().split()[0]

    def rank(i: MenuItem) -> tuple[bool, int, int, int]:
        k = kind(i)
        return (
            budget is not None and total + i.price_kzt > budget,
            groups.index(i.group),
            preferred.index(k) if k in preferred else len(preferred),
            i.price_kzt,
        )

    result: dict[str, ReplyLine] = {}
    for i in sorted(affordable or candidates, key=rank):
        result.setdefault(kind(i), menu.line(i.id, 1))
        if len(result) >= limit:
            break
    return list(result.values())
