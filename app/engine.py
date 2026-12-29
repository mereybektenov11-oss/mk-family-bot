"""Deterministic transitions for a single restaurant order."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from functools import lru_cache
from math import ceil
from typing import Literal, cast

from app import planner, replies, rules
from app.domain import (
    SPICE,
    UNNAMED,
    Button,
    CartLine,
    DishWish,
    Event,
    HeldCart,
    Intent,
    MenuItem,
    Note,
    NoteCode,
    Pending,
    ProposedSet,
    Quote,
    Reply,
    ReplyKind,
    Restaurant,
    RestaurantName,
    SessionState,
    Slot,
    SlotInfo,
    Slots,
    StepResult,
    TimeWish,
)
from app.menu import Menu
from app.nlu import address as address_parts
from app.nlu.rules import ingredient
from app.steps import CHOICES, FIRST
from app.text import fold, roots, tokens


@lru_cache(maxsize=256)
def _plan(menu: Menu, key: str, closed: frozenset[RestaurantName], cheap: bool, more: bool) -> list[ProposedSet]:
    slots = Slots.model_validate_json(key)
    fn = planner.cheapest if cheap else planner.propose
    return fn(menu, slots, limit=len(menu.items) if more else 2, closed=closed)


# A session is stored whole on every turn, so a guest must not be able to grow it without end.
MAX_WORDS, MAX_WORD, MAX_NOTES = 20, 40, 30


# "без лука": the kitchen reads the wish as a sentence.
OF = {"лук": "лука", "чеснок": "чеснока", "перец": "перца", "сыр": "сыра", "соус": "соуса", "майонез": "майонеза"}
NAMED_BY = {form: name for name, form in OF.items()}
# A kind of dish a restaurant sells under other names: its cakes are cheesecakes and sponge rolls.
KINDS = {"торт": r"чизкейк|бисквит"}


@lru_cache(maxsize=512)
def _search(menu: Menu, query: str, name: RestaurantName | None = None) -> list[MenuItem]:
    """ "обычный" asks for the plainest variant, "-темпура" rules a variant out."""
    unwanted = roots(" ".join(re.findall(r"(?<!\S)-(\w+)", query)))
    found = menu.search(_shown(query), name, len(menu.items))
    found = [item for item in found if not unwanted & roots(item.name)]
    if not found and name and (kind := KINDS.get(_shown(query))):
        found = [item for item in menu.of(name) if re.search(kind, f"{item.name} {item.description}", re.I)]
    exact = [item for item in found if roots(item.name) == roots(_shown(query))]
    alike = [item for item in found if roots(item.name.split()[0]) & roots(_shown(query))]
    if exact and exact == alike:
        return exact  # "симит" is a dish of its own, not every dish served with it
    if "обычный" in query.split() and found:
        shortest = min(len(tokens(item.name)) for item in found)
        found = [item for item in found if len(tokens(item.name)) == shortest]
    return found


def _shown(query: str) -> str:
    """The guest's words without our own marks."""
    words = [word for word in query.split() if word != "обычный" and not word.startswith("-")]
    while len(words) > 1 and words[-1] in ("из", "в", "во", "у"):  # left over from "донер из таксима"
        words.pop()
    return " ".join(words)


def one_each(words: list[str]) -> list[str]:
    """ "свинины" and "свинина" are one ingredient."""
    return list({min(roots(word), default=word): word for word in words}.values())


def _facts(item: MenuItem) -> str:
    """Whole sentences of the menu text, up to about 200 characters."""
    text = " ".join((item.composition or item.description).split())
    cut = max((text.rfind(mark, 0, 200) for mark in ".!?…"), default=-1)
    return text if len(text) <= 200 else text[: cut + 1] or text[: text.rfind(" ", 0, 200)] + "…"


def _meats(text: str) -> set[int]:
    return {
        i
        for i, p in enumerate(("куриц|курин|цыпл", "говяд|телят", "баран|ягн", "рыб|лосос|судак|семг|сёмг"))
        if re.search(r"\b(?:" + p + ")", text, re.I)
    }


def _word(value: str | None) -> str | None:
    if (
        value
        and re.fullmatch(r"[\w '’\-]+", value)
        and not re.search(r"\d|\b(?:ул|улица|дом|адрес|кв|мкр|проспект|көше|үй|пәтер)\b", value, re.I)
    ):
        return value
    return None


def _day(date: str, now: datetime) -> Literal["today", "tomorrow"] | None:
    """Orders are taken for today and tomorrow. A named date or weekday may be one of them."""
    for name, day in (("today", now), ("tomorrow", now + timedelta(days=1))):
        if date in (f"{day.day}-{day.month}", f"wd{day.isoweekday()}"):
            return cast(Literal["today", "tomorrow"], name)
    return None


SLOT = {"budget": "budget_kzt"}
MEALS = ("main", "set", "breakfast")  # what "самое дорогое" is about when no dish is named
FOR_PEOPLE = re.compile(r"\bна (?:одного|двоих|троих|четверых|компанию)|\d+ (?:персон|человек|чел)|на \d+")


# Dishes a person eats whole: for a group each guest needs one, unless a number was named.
PERSONAL = ("main", "set", "soup", "breakfast", "kids")


def _portions(item: MenuItem, qty: int | None, people: int | None) -> int:
    if qty:
        return qty
    if people and people > 1 and item.group in PERSONAL:
        return min(100, ceil(people / item.serves))
    return 1


def _choices(items: list[MenuItem], menu: Menu, qty: int | None, people: int | None = None) -> list[ProposedSet]:
    # One dish per restaurant first, so that the guest compares places and not sizes of the same cup.
    seen: set[tuple[str, str]] = set()
    first: list[MenuItem] = []
    rest: list[MenuItem] = []
    for item in items:
        keys = {("place", item.restaurant), ("dish", " ".join(tokens(item.name)[:2]))}
        (rest if keys & seen else first).append(item)
        seen |= keys
    result = []
    for item in [*first, *rest][:3]:
        line = menu.line(item.id, _portions(item, qty, people))
        result.append(
            ProposedSet(restaurant=item.restaurant, lines=[line], total=line.amount, serves=item.serves * line.qty)
        )
    return result


# A quote waits for the answer while its time is still this far ahead.
ANSWER_TIME = timedelta(minutes=45)


class _Turn:
    def __init__(self, menu: Menu, state: SessionState, intent: Intent, now: datetime) -> None:
        self.menu = menu
        self.s = state
        self.i = intent
        self.now = now
        self.x = state.slots
        self.r = Reply(kind="fallback", lang=intent.lang, data={"now": now.isoformat()})
        self.events: list[Event] = []
        self.order: Quote | None = None
        self.cart_before = [line.model_copy() for line in state.cart]
        self.pending_before = state.pending.copy()
        self.unsure: str | None = None  # an address to repeat to the guest

    def note(
        self, code: NoteCode, item: MenuItem | None = None, word: str | None = None, amount: int | None = None
    ) -> None:
        n = Note(code=code, item_id=item.id if item else None, word=word, amount=amount)
        if n not in self.r.notes:
            self.r.notes.append(n)

    def add(self, item_id: str, qty: int) -> None:
        """The same dish added twice is one line; a line holds at most 100."""
        self.s.last_item = item_id
        for line in self.s.cart:
            if line.item_id == item_id and line.qty < 100:
                taken = min(qty, 100 - line.qty)
                line.qty += taken
                qty -= taken
        while qty > 0:
            self.s.cart.append(CartLine(item_id=item_id, qty=min(100, qty)))
            qty -= 100

    def park(self, item_id: str, qty: int) -> None:
        """Another restaurant: the dish waits in the basket for its own order."""
        for line in self.s.later:
            if line.item_id == item_id:
                line.qty = min(100, line.qty + qty)
                break
        else:
            self.s.later.append(CartLine(item_id=item_id, qty=min(100, qty)))
        self.s.options = []
        self.note("second_order", self.menu.get(item_id))

    def promote(self) -> None:
        """The next restaurant of the basket becomes the current order."""
        s = self.s
        name = self.menu.get(s.later[0].item_id).restaurant
        s.cart = [x for x in s.later if self.menu.get(x.item_id).restaurant == name]
        s.later = [x for x in s.later if self.menu.get(x.item_id).restaurant != name]
        s.slots.restaurant = self.x.restaurant = name
        s.quote, s.counted_for = None, None

    def waiting(self, query: str) -> list[CartLine]:
        """Lines of other restaurants that the words name, unless the current order has such a dish."""
        if self.matches(query):
            return []
        return [line for line in self.s.later if self.menu.named(self.menu.get(line.item_id), query)]

    def focus(self, item_id: str) -> None:
        """Make the restaurant of this waiting dish the current order; the current one waits."""
        s = self.s
        current, s.cart = s.cart, []
        name = self.menu.get(item_id).restaurant
        s.later = [*s.later, *current]
        s.cart = [x for x in s.later if self.menu.get(x.item_id).restaurant == name]
        s.later = [x for x in s.later if self.menu.get(x.item_id).restaurant != name]
        s.slots.restaurant = self.x.restaurant = name
        s.quote, s.counted_for, s.options, s.deferred_choices, s.pending = None, None, [], [], []

    def edit_waiting(self) -> StepResult | None:
        """Edits work on the current order, so bring the named waiting dish there first."""
        s, i = self.s, self.i
        assert i.dish_query
        if i.keep_only:
            queries = [i.dish_query, *(wish.query for wish in i.also)]

            def kept(lines: list[CartLine]) -> list[CartLine]:
                return [x for x in lines if any(self.menu.named(self.menu.get(x.item_id), q) for q in queries)]

            cart, later = kept(s.cart), kept(s.later)
            if cart or later:
                s.cart, s.later = cart, later
                return self.details()
            return None
        if i.action == "remove":
            wishes = [DishWish(query=i.dish_query, quantity=i.quantity), *i.also]
            left = []
            for wish in wishes:
                if not (found := self.waiting(wish.query)):
                    left.append(wish)
                    continue
                cart, s.cart = s.cart, s.later
                self.take_out(wish.query, wish.quantity)
                s.later, s.cart = s.cart, cart
            if len(left) == len(wishes):
                return None
            if not left:
                return self.details()
            self.i = i.model_copy(update={"dish_query": left[0].query, "quantity": left[0].quantity, "also": left[1:]})
            return None
        if found := self.waiting(i.replace or i.dish_query):
            self.focus(found[0].item_id)
        return None

    def take_out(self, query: str, quantity: int | None = None) -> int:
        """Remove a dish, or only some portions of it. Returns how many portions went."""
        in_cart = Menu((self.menu.get(line.item_id) for line in self.s.cart), self.menu.restaurants)
        ids = {item.id for item in _search(in_cart, query)}
        removed = 0
        left: dict[str, int] = {}
        for line in self.s.cart:
            if line.item_id in ids and (quantity is None or removed < quantity):
                taken = line.qty if quantity is None else min(line.qty, quantity - removed)
                removed += taken
                left[line.item_id] = line.qty - taken
        self.s.cart = [
            line.model_copy(update={"qty": left.get(line.item_id, line.qty)})
            for line in self.s.cart
            if left.get(line.item_id, line.qty) > 0
        ]
        return removed

    def matches(self, query: str) -> list[CartLine]:
        return [line for line in self.s.cart if self.menu.named(self.menu.get(line.item_id), query)]

    def cart_request(self, i: Intent, selected: str | None = None) -> StepResult | None:
        s = self.s
        assert i.dish_query
        wishes = [DishWish(query=i.replace or i.dish_query, quantity=i.quantity, additive=i.additive), *i.also]
        new: list[DishWish] = []
        kept: list[CartLine] = []
        for index, wish in enumerate(wishes):
            matches = self.matches(wish.query)
            if selected and index == 0:
                matches = [line for line in matches if line.item_id == selected]
            if len(matches) > 1:
                s.cart_edit = Intent(
                    action=i.action,
                    dish_query=i.dish_query if i.replace else wish.query,
                    quantity=wish.quantity,
                    replace=i.replace,
                    additive=wish.additive,
                    corrected=i.corrected,
                    keep_only=i.keep_only,
                    also=[
                        *new,
                        *([DishWish(query=self.menu.get(k.item_id).name) for k in kept] if i.keep_only else []),
                        *wishes[index + 1 :],
                    ],
                )
                options = [_choices([self.menu.get(line.item_id)], self.menu, line.qty)[0] for line in matches[:3]]
                return self.offer(options, "dish_choice", "dish_choice")
            if not matches and i.action == "remove" and wish.query.startswith("напит"):
                matches = [line for line in s.cart if self.menu.get(line.item_id).group == "drink"]
                if len(matches) > 1:
                    options = [_choices([self.menu.get(k.item_id)], self.menu, k.qty)[0] for k in matches[:3]]
                    s.cart_edit = Intent(action="remove", dish_query=wish.query)
                    return self.offer(options, "dish_choice", "dish_choice")
            if not matches:
                if i.action == "remove" or i.replace:
                    if s.cart != self.cart_before:
                        return self.details()
                    self.r.data["absent"] = True
                    self.cart()
                    return self.finish("cart")
                new.append(wish)
                continue
            line = matches[0]
            if i.action == "remove":
                if wish.quantity and wish.quantity < line.qty:
                    line.qty -= wish.quantity
                    s.last_item = line.item_id
                else:
                    s.cart.remove(line)
                if not s.cart:
                    s.quote = None
                    s.stage = "collecting"
                    s.pending = []
                    return self.finish("cart")
                continue
            if i.replace:
                self.i.action = "add"
                self.i.quantity = i.quantity or line.qty
                noun = self.menu.get(line.item_id).name.split()[0]
                specific = f"{noun} {i.dish_query}"
                if not roots(noun) & roots(i.dish_query) and _search(self.menu, specific, self.x.restaurant):
                    return self.dish(specific, line.item_id)
                return self.dish(i.dish_query, line.item_id)
            kept.append(line)
            if wish.additive and not i.corrected:
                self.add(line.item_id, wish.quantity or 1)
            elif wish.quantity and line.qty != wish.quantity:
                line.qty = wish.quantity
                s.last_item = line.item_id
        if i.keep_only and not kept:  # "оставьте только колу", and there is none: nothing is added or taken out
            s.pending = []  # the next "да" shows the whole order again before anything is placed
            self.r.data["absent"] = True
            self.cart()
            return self.finish("cart")
        if i.keep_only:
            s.cart = [line for line in s.cart if line in kept]
            s.options = []
            s.pending = []
            s.deferred_choices = []
            s.dish_queue = []
        if new:
            self.i.dish_query, self.i.quantity = new[0].query, new[0].quantity
            self.i.also = new[1:]
            if selected:
                s.dish_queue = new[1:]
                return self.dish(new[0].query)
            return None
        if (
            i.consent
            and s.pending == ["confirm"]
            and s.quote
            and s.cart == self.cart_before
            and not (i.corrected or i.keep_only or i.allergies or i.exclude or i.kitchen or i.additive)
        ):
            return self.confirm(s.quote.model_copy(update={"operator_notes": self.notes_for(s.cart)}))
        if s.pending == ["dish_choice"] and i.yes_no != "no":
            self.cart()
            return self.offer(s.options, "dish_choice", "dish_choice")
        return self.details()

    def merge(self) -> None:
        x, i = self.x, self.i
        for key in Slots.model_fields:
            value = getattr(i, key)
            if key in ("exclude", "allergies", "vegetarian", "spicy"):
                continue
            if (
                key == "time"
                and value
                and value.day == "today"
                and not (value.at or value.asap or value.in_minutes is not None)
                and x.time
                and (x.time.asap or x.time.in_minutes is not None)
            ):
                continue  # "today" adds nothing to "as soon as possible"
            if key == "time" and value and value.at and not value.day and x.time and x.time.day:
                x.time = value.model_copy(update={"day": x.time.day})  # "tomorrow", then "better at 13:00"
            elif key == "time" and value and value.day and not (value.at or value.asap) and x.time and x.time.at:
                x.time = x.time.model_copy(update={"day": value.day})  # "at 18:00", then "no, tomorrow"
            elif value is not None and value != "unknown":
                setattr(x, key, value)
        if i.address and not x.fulfilment:
            x.fulfilment = "delivery"
        if i.address and not x.zone:
            x.zone = "city"  # `parse` finds suburb names even inside an address; the quote states the zone
        if i.zone == "city":
            x.town = None
        if x.town and x.address and x.town.lower() not in x.address.lower():
            x.address = f"{x.town}, {x.address}"[:300]
        if self.s.cart:
            x.restaurant = self.menu.get(self.s.cart[0].item_id).restaurant
        elif x.restaurant and x.cuisine and x.restaurant not in planner._CUISINES[x.cuisine]:
            if i.restaurant:
                x.cuisine = None
            else:
                x.restaurant = None
        if i.payment:
            self.note("payment_simulated")

    def remember_diet(self) -> None:
        """A quick answer (halal, hours, refusal) must not lose an allergy named in the same message."""
        i, x, s = self.i, self.x, self.s
        old = x.model_copy(deep=True)
        if i.spicy != "unknown":
            x.spicy = i.spicy
        if i.vegetarian is not None:
            x.vegetarian = i.vegetarian
        for key, value in (("exclude", i.exclude), ("allergies", i.allergies)):
            words = [word[:MAX_WORD] for word in value]
            too_many = "Аллергенов названо больше, чем помещается в заказ: уточнить у гостя"
            overflow = key == "allergies" and len({*x.allergies, *words}) > MAX_WORDS
            if overflow and too_many not in self.s.operator_notes:
                self.s.operator_notes.append(too_many)
            setattr(x, key, list(dict.fromkeys(getattr(x, key) + words))[:MAX_WORDS])
        if len(x.allergies) > 1 and UNNAMED in x.allergies and UNNAMED not in i.allergies:
            x.allergies.remove(UNNAMED)
            self.s.operator_notes = [note for note in self.s.operator_notes if UNNAMED not in note]
        for word in (allergy[:MAX_WORD] for allergy in i.allergies):
            msg = f"Аллергия: {word}"
            if msg not in self.s.operator_notes and len(self.s.operator_notes) < MAX_NOTES:
                self.s.operator_notes.append(msg)
            self.note("allergy_operator", word=word)
        if old != x and s.quote and s.stage == "quote":
            s.quote = None
            s.pending = []
            s.stage = "details"

    def pickup_place(self, rest: Restaurant) -> Restaurant:
        house = self.x.pickup_house
        if house and len(rest.branches) > 1:
            matches = tuple(b for b in rest.branches if house in tokens(fold(b.address)))
            if len(matches) == 1:
                return rest.model_copy(update={"branches": matches})
        return rest

    def times(self, name: RestaurantName | None) -> None:
        rest = self.menu.restaurant(name) if name else None
        d = rules.find_slot(rest, "delivery", self.now, self.x.time)
        p = rules.find_slot(self.pickup_place(rest), "pickup", self.now, self.x.time) if rest else None
        mode = self.x.fulfilment
        self.r.data["nearest"] = self.x.time is None
        if mode != "pickup":
            self.r.slots.append(d)
        if p and (mode != "delivery" or (d.adjusted and p.at < d.at)):
            self.r.slots.append(p)

    def warnings(self) -> None:
        r, x = self.r, self.x
        lines = [*r.lines, *r.upsell, *(line for o in r.options for line in o.lines)]
        for line in lines:
            item = self.menu.get(line.item_id)
            if item.spicy_warning:
                self.note("spicy_warning", item, item.spicy_warning)
            if item.spicy and not x.spicy:
                self.note("spicy_dish", item)
            if item.serves_estimated:
                self.note("serves_estimated", item)
            if _meats(item.name) and _meats(item.description) - _meats(item.name):
                self.note("same_text_operator", item)
        for note in self.s.operator_notes:  # "без лука", and the dish says it has onion: say so before the order
            if said := note.partition(": без ")[2]:
                word = NAMED_BY.get(said, said)
                for line in r.lines:
                    item = self.menu.get(line.item_id)
                    if roots(note.partition(":")[0]) & roots(item.name) and self.menu.mentions(item, word):
                        self.note("contains", item, word)
        told = any(n.code == "allergy_operator" for n in r.notes)
        # "етсіз" is one wish: the diet warning below covers it. An allergy is never dropped this way.
        diet = x.vegetarian
        exclude = [word for word in x.exclude if not (diet and re.match("мяс|рыб|куриц|морепрод", word))]
        unknown = one_each([*exclude, *([] if told else x.allergies)])
        if r.options and unknown and not r.data.get("restricted"):
            self.note("composition_unknown", word=", ".join(unknown))
        if r.options and (x.vegetarian or any(o.veg_items for o in r.options)) and not r.data.get("restricted"):
            self.note("diet_unknown")
        if (
            any(line.group == "drink" for line in r.upsell)
            and any(re.search("плов|бешбармак", line.name, re.I) for line in r.lines)
            and x.restaurant
            and not any(
                re.search(r"\bчай\b", item.name, re.I) for item in self.menu.of(x.restaurant) if item.group == "drink"
            )
        ):
            self.note("drink_replaced", word="чай")

    def finish(self, kind: ReplyKind) -> StepResult:
        r, s, i, x = self.r, self.s, self.i, self.x
        if kind == "cart" and s.later and not s.cart:
            return self.details()  # the order was emptied, the next restaurant of the basket takes its place
        if s.deferred_choices and not s.options and kind in ("not_found", "cart", "question"):
            return self.resume_choice()
        r.kind = kind
        names = {o.restaurant for o in r.options}
        name = next(iter(names)) if len(names) == 1 else x.restaurant
        asks_time = i.fulfilment or i.time or kind == "time"
        placed = name or x.fulfilment != "pickup"  # pickup hours depend on the restaurant
        if not r.slots and asks_time and placed and kind not in ("refusal", "cancelled"):
            self.times(name)
        if not r.slots and r.options and kind in ("dish_choice", "proposal"):
            first = name or r.options[0].restaurant
            mode = x.fulfilment or "delivery"
            if rules.find_slot(self.menu.restaurant(first), mode, self.now, x.time).adjusted:
                self.times(first)
        if r.options:
            ids = [line.item_id for o in r.options for line in o.lines]
            self.events.append(Event(kind="proposed", item_ids=ids, restaurant=name, cuisine=x.cuisine))
        r.data.update(
            pending=s.pending.copy(),
            people=x.people,
            budget=x.budget_total,
            spicy=x.spicy,
            vegetarian=x.vegetarian,
            veg_people=x.veg_people if not x.vegetarian else None,
            children=x.children,
            exclude=[w for w in one_each(x.exclude) if not (x.vegetarian and roots(w) & roots("мясо рыба"))],
            vegan_part=x.vegan_part,
            cart_changed=self.cart_before != s.cart,
            zone_changed=bool(i.zone),
            address_given=bool(i.address),
            say_payment="payment" in s.pending and "payment" not in self.pending_before,
            repeat=s.misses > 1,
            cuisines={rest.name: rest.cuisine_text for rest in self.menu.restaurants},
        )
        self.warnings()
        buttons = {
            "fulfilment": [("доставка", "Доставка", "Жеткізу"), ("самовывоз", "Самовывоз", "Алып кету")],
            "zone": [("город", "Город", "Қала"), ("пригород", "Пригород", "Қала сырты")],
            "payment": [
                ("наличными", "Наличными", "Қолма-қол"),
                ("картой", "Картой", "Картамен"),
                ("Kaspi", "Kaspi", "Kaspi"),
            ],
        }
        pending = s.pending[0] if s.pending else ""
        if unclear := r.data.get("count_unclear"):
            r.buttons = [
                Button(id=f"{unclear} порции", title=f"{unclear} порции"),
                Button(id=f"нас {unclear}", title=f"{unclear} адам" if s.lang == "kk" else f"Нас {unclear}"),
            ]
            r.text = replies.render(r)
            return StepResult(state=s, reply=r, events=self.events, order=self.order)
        if s.guided and pending and kind not in ("confirmed", "cancelled"):
            if pending not in ("proposal", "dish_choice"):
                s.pending = [pending]
                r.questions = []
            r.data["pending"] = s.pending.copy()
            if pending == "people":
                r.data["count"] = True
            elif pending == "confirm":
                r.data["consent"] = True
            elif not (r.options and pending in ("proposal", "dish_choice")):
                r.data["steps"] = [kk if s.lang == "kk" else ru for _, ru, kk in CHOICES.get(s.pending[0], ())]
        if pending in ("confirm", "switch_restaurant", "upsell", "proposal", "dish_choice"):
            if pending in ("proposal", "dish_choice") and len(s.options) > 1:
                choices = [(str(k), str(k), str(k)) for k in range(1, len(s.options) + 1)]
            else:
                choices = [("да", "Да", "Иә"), ("нет", "Нет", "Жоқ")]
        else:
            choices = buttons.get(pending, [])
        r.buttons = [Button(id=k, title=kk if s.lang == "kk" else ru) for k, ru, kk in choices[:3]]
        r.text = replies.render(r)
        return StepResult(state=s, reply=r, events=self.events, order=self.order)

    def offer(self, options: list[ProposedSet], kind: ReplyKind, pending: Pending) -> StepResult:
        s = self.s
        if options is not s.options:
            s.choice_query = self.r.data.get("choosing") if pending == "dish_choice" else None
        s.options = [o.model_copy(deep=True) for o in options]
        self.r.options = s.options
        s.pending = [pending] if options else []
        s.quote = None
        s.stage = "proposed" if options else ("details" if s.cart else "collecting")
        for o in options:
            for line in o.lines:
                if line.group in ("main", "set", "breakfast", "kids") and line.item_id not in s.shown_items:
                    s.shown_items.append(line.item_id)
        return self.finish(kind)

    def put(self, o: ProposedSet, replace: bool = False) -> StepResult:
        s = self.s
        for line in o.lines:
            item = self.menu.get(line.item_id)
            if not planner.allowed(self.menu, item, self.x):
                return self.blocked(item)
        if s.cart and self.x.restaurant != o.restaurant and not replace:
            if o.replacing:
                s.cart = self.without_replaced(o.replacing)
            for line in o.lines:
                self.park(line.item_id, line.qty)
            s.options = []
            return self.next_dish()
        if o.replacing:
            old = roots(self.menu.get(o.replacing).name)
            s.operator_notes = [n for n in s.operator_notes if ": без " not in n or not old & roots(n)]
            s.cart = self.without_replaced(o.replacing)
        if replace:
            s.cart = []
        self.x.restaurant = o.restaurant
        for line in o.lines:
            self.add(line.item_id, line.qty)
        s.options = []
        return self.next_dish()

    def without_replaced(self, item_id: str) -> list[CartLine]:
        """The cart without the replaced dish; "one of them" leaves the others."""
        swap = self.i.swap
        kept: list[CartLine] = []
        for line in self.s.cart:
            if line.item_id != item_id:
                kept.append(line)
            elif swap and line.qty > swap:
                kept.append(line.model_copy(update={"qty": line.qty - swap}))
        return kept

    def tell_the_kitchen(self) -> None:
        """An ingredient refused after the dishes are chosen: each dish that has it gets a note for the operator."""
        # "без айрана" when the order holds an "Айран": the dish itself is refused.
        open_order = self.s.stage not in ("handed_off", "cancelled")
        for word in list(self.i.exclude) if open_order and self.i.bare_without else []:
            named = [
                line for line in self.s.cart if roots(word) & roots(fold(self.menu.get(line.item_id).name.split()[0]))
            ]
            if named and (len(named) < len(self.s.cart) or not ingredient(word)):
                self.s.cart = [line for line in self.s.cart if line not in named]
                self.s.quote = None
                self.note("dish_removed", word=word)
                # A food that other dishes may hold stays refused; only the name of a dish is forgotten.
                left = [self.menu.get(line.item_id) for line in self.s.cart]
                if not ingredient(word) and not any(self.menu.mentions(item, word) for item in left):
                    self.x.exclude = [w for w in self.x.exclude if w != word]
                    self.i.exclude = [w for w in self.i.exclude if w != word]
        for line in self.s.cart:
            item = self.menu.get(line.item_id)
            for word in self.i.exclude:
                wish = f"{item.name}: без {OF.get(word, word)}"
                if not self.menu.mentions(item, word) or wish in self.s.operator_notes:
                    continue
                if len(self.s.operator_notes) < MAX_NOTES:
                    self.s.operator_notes.append(wish)
                    self.note("kitchen_note", word=word)

    def resume_choice(self) -> StepResult:
        self.cart()
        return self.offer(self.s.deferred_choices.pop(), "dish_choice", "dish_choice")

    def next_dish(self) -> StepResult:
        """Resolve the other dishes of the same message inside the chosen restaurant."""
        s, x = self.s, self.x
        while s.dish_queue:
            wish = s.dish_queue.pop(0)
            taken = {line.item_id for line in [*s.cart, *s.later]}
            if taken & {item.id for item in _search(self.menu, wish.query, wish.place)}:
                continue
            there = _search(self.menu, wish.query, wish.place) if wish.place else []
            found = there or _search(self.menu, wish.query, x.restaurant) or _search(self.menu, wish.query)
            fits = [item for item in found if planner.allowed(self.menu, item, x)]
            if not found:
                self.missing(wish.query, x.restaurant)
            elif not fits:
                self.r.data["blocked"] = found[0].name
            elif len(fits) == 1:
                if fits[0].restaurant == x.restaurant:
                    self.add(fits[0].id, wish.quantity or 1)
                else:
                    self.park(fits[0].id, wish.quantity or 1)
            else:
                self.cart()
                self.r.data["choosing"] = _shown(wish.query)
                self.r.data["found"] = len(fits)
                return self.offer(_choices(fits, self.menu, wish.quantity or 1), "dish_choice", "dish_choice")
        return self.details()

    def same_dish(self, query: str) -> bool:
        """The guest names one more kind of the dish that is being chosen: that answers the choice."""
        offered = [roots(o.lines[0].name) for o in self.s.options]
        items = _search(self.menu, query, None)
        found = [roots(item.name) for item in items]
        if offered and found and frozenset.intersection(*offered, *found):
            return True
        # "сорпа", then "сорпа из конины": three of ten soups were shown, the guest names another of the ten.
        asked = _search(self.menu, self.s.choice_query, None) if self.s.choice_query else []
        return bool(items) and {item.id for item in items} <= {item.id for item in asked}

    def name_option(self) -> None:
        """ "тауық кеспесі, Кеспе из курицы": the food and the full name of an option are one answer."""
        s, i = self.s, self.i
        if s.pending != ["dish_choice"] or i.action != "add" or not i.also or i.additive or i.replace:
            return
        wishes = [DishWish(query=i.dish_query or "", quantity=i.quantity), *i.also]
        if any(wish.quantity or wish.additive for wish in wishes):
            return  # "маргарита и ещё 2 пиццы" are different portions
        name = wishes[-1].query  # the food first, then its full name
        for option in s.options:
            item = self.menu.get(option.lines[0].item_id)
            same = all(item.id in {found.id for found in _search(self.menu, w.query, None)} for w in wishes)
            if roots(item.name) == roots(name) and same:
                i.dish_query, i.also = name, []
                return

    def recount(self) -> None:
        """A set offered for N people follows the number of people; dishes named by the guest do not."""
        s, new = self.s, self.x.people
        old = s.counted_for
        if not new or not s.cart:
            return
        if not old:
            self.note("portions_kept", amount=new)
            return
        if new == old:
            return
        for line in s.cart:
            serves = self.menu.get(line.item_id).serves
            shared = serves > 1 and line.qty == ceil(old / serves)
            line.qty = min(100, ceil(new / serves) if shared else ceil(line.qty * new / old))
        s.counted_for = new
        s.quote = None
        self.note("recounted", amount=new)
        total = sum(self.menu.get(line.item_id).price_kzt * line.qty for line in s.cart)
        if self.x.budget_total and total > self.x.budget_total:
            self.note("recount_over_budget", amount=total - self.x.budget_total)

    def asked_items(self) -> list[MenuItem]:
        """Dishes a question is about: named ones, else those on the screen."""
        s, i, x = self.s, self.i, self.x
        if i.dish_query:
            known = [line.item_id for line in s.cart] + [line.item_id for o in s.options for line in o.lines]
            shown = [self.menu.get(k) for k in known]
            items = [item for item in shown if self.menu.named(item, i.dish_query)]
            items = items or _search(self.menu, i.dish_query, i.restaurant or x.restaurant)
        else:
            lines = [line.item_id for o in s.options for line in o.lines] or [line.item_id for line in s.cart]
            items = [self.menu.get(k) for k in lines if self.menu.get(k).group not in ("drink", "bread", "sauce")]
        items = list({item.id: item for item in items}.values())[:3]
        if len({item.restaurant for item in items}) > 1:
            self.r.options = _choices(items, self.menu, 1)
            items = [self.menu.get(o.lines[0].item_id) for o in self.r.options]
        else:
            have = {line.item_id: line.qty for line in s.cart}
            self.r.lines = [self.menu.line(item.id, have.get(item.id, 1)) for item in items]
        return items

    def composition(self) -> StepResult:
        """Only what the menu text says; what it does not mention is never promised to be absent."""
        items = self.asked_items()
        for item in items:
            for word in self.i.asks_about:
                if word == SPICE:
                    warned: NoteCode = "spicy_warning" if item.spicy_warning else "spicy_unmarked"
                    self.note("spicy_dish" if item.spicy else warned, item, item.spicy_warning)
                    continue
                self.note("contains" if self.menu.mentions(item, word) else "not_mentioned", item, word)
        if SPICE not in self.i.asks_about:  # "is it spicy?" gets the short answer, not the whole description
            self.r.data["texts"] = [(item.name, _facts(item)) for item in items]
        elif self.s.cart:
            self.r.data["spice_only"] = True  # the lines only give the notes their names
        if not items:
            self.r.data["portion"] = True
        s = self.s
        if items and self.i.dish_query and not s.cart and s.stage in ("collecting", "proposed"):
            self.r.lines = []  # the choices list them already, with numbers
            return self.offer(_choices(items, self.menu, 1), "info", "dish_choice")  # "1" picks what was shown
        return self.finish("info")

    def extreme(self) -> StepResult:
        """The dearest or the cheapest meals: of the whole menu, of one restaurant or of one dish."""
        name = self.i.restaurant or self.x.restaurant
        if self.i.dish_query:
            items = _search(self.menu, self.i.dish_query, name)
        else:
            items = [item for item in self.menu.items if item.group in MEALS and (not name or item.restaurant == name)]
        items = [item for item in items if planner.allowed(self.menu, item, self.x)]
        dearest = self.i.inquiry == "priciest"
        return self.show(sorted(items, key=lambda item: item.price_kzt, reverse=dearest)[:3])

    def compare(self) -> StepResult:
        """Two dishes side by side: what the menu says about each of them, with its price."""
        name = self.i.restaurant or self.x.restaurant
        items: list[MenuItem] = []
        for query in (self.i.dish_query or "", *(wish.query for wish in self.i.also)):
            found = [item for item in _search(self.menu, query) if planner.allowed(self.menu, item, self.x)]
            found = [item for item in found if item not in items]
            items += sorted(found, key=lambda item: item.restaurant != name)[:1]
        self.r.data["texts"] = [(item.name, _facts(item)) for item in items]
        return self.show(items)

    def show(self, items: list[MenuItem]) -> StepResult:
        """Dishes a question is about. With nothing in the cart "1" picks one, an order in progress stays as it is."""
        lines = [self.menu.line(item.id, 1) for item in items]
        options = [
            ProposedSet(restaurant=item.restaurant, lines=[line], total=line.amount, serves=item.serves)
            for item, line in zip(items, lines, strict=True)
        ]
        if options and not self.s.cart and self.s.stage in ("collecting", "proposed"):
            return self.offer(options, "info", "dish_choice")
        self.r.options = options
        self.r.data["listed"] = True  # no numbers: there is nothing to choose by number
        return self.finish("info")

    def portion(self) -> StepResult:
        """How many people a dish is for: only what the menu says, otherwise its weight."""
        items = self.asked_items()
        for item in items:
            if item.serves > 1 and not item.serves_estimated:
                self.note("serves_stated", item, amount=item.serves)
            else:
                self.note("serves_estimated", item)
        if items:
            self.r.data.pop("portion", None)  # the dish is known, do not ask for its name
        else:
            self.r.data["portion"] = True
        return self.finish("info")

    def two_places(self) -> StepResult | None:
        """Dishes that no single restaurant has: one order is from one restaurant, so ask which comes first."""
        i = self.i
        if not i.dish_query or not (i.also or i.places) or i.restaurant or i.replace or self.x.restaurant:
            return None
        asked = [_shown(query) for query in (i.dish_query, *(wish.query for wish in i.also))]
        found = [_search(self.menu, query) for query in asked]
        own = i.wish_places if len(i.wish_places) == len(asked) else [None] * len(asked)
        if i.places:
            # A dish a named place sells by that name is meant there; a kind ("торт") goes to the place left over.
            named = [
                [x for p in ([mine] if mine else i.places) for x in _search(self.menu, q, p) if self.menu.search(q, p)]
                for q, mine in zip(asked, own, strict=True)
            ]
            covered = {x.restaurant for items in named for x in items}
            near = [
                items or [x for p in i.places if p not in covered for x in _search(self.menu, q, p)]
                for q, items in zip(asked, named, strict=True)
            ]
            for place in i.places:  # a named restaurant with none of the dishes is said, not silently replaced
                if not any(item.restaurant == place for part in near for item in part):
                    self.note("not_at_place", word=place)
            found = [part or items for part, items in zip(near, found, strict=True)]
        found_all = found
        found = [items for items in found if items]
        if len(found) < 2:
            return None
        common = set.intersection(*({item.restaurant for item in items} for items in found))
        if common:
            if len(common) == 1:
                self.x.restaurant = next(iter(common))
            return None
        first = found[0]
        other = next(
            (items for items in found[1:] if {x.restaurant for x in items}.isdisjoint({first[0].restaurant})), None
        )
        if not other:
            return None
        # Every wish stays in the queue: the one the guest picks now is skipped later, the rest follow it.
        own = i.wish_places if len(i.wish_places) == len(asked) else [None] * len(asked)
        wishes = [DishWish(query=i.dish_query, quantity=i.quantity), *i.also]
        self.s.dish_queue = [w.model_copy(update={"place": p}) for w, p in zip(wishes, own, strict=True)]
        self.note("one_restaurant")
        self.r.data["which_first"] = True
        counts = [
            next(w.quantity or 1 for w, f in zip(self.s.dish_queue, found_all, strict=True) if f is items)
            for items in (first, other)
        ]
        options = [_choices(items, self.menu, n)[0] for items, n in zip((first, other), counts, strict=True)]
        return self.offer(options, "dish_choice", "dish_choice")

    def missing(self, query: str, wanted: RestaurantName | None) -> None:
        query = _shown(query)
        self.note("no_such_dish", word=query)
        self.events.append(Event(kind="not_found", word=_word(query), restaurant=wanted))
        self.r.data["wanted"] = wanted
        self.r.data["nowhere"] = not _search(self.menu, query)

    def blocked(self, item: MenuItem) -> StepResult:
        self.r.data["blocked"] = item.name
        if item.spicy and self.x.spicy == "no":
            self.note("spicy_dish", item)
        for w in self.x.allergies:
            if self.menu.mentions(item, w):
                self.note("allergy_operator", word=w)
        if self.x.vegetarian:
            self.note("diet_unknown")
        self.s.pending = []
        self.s.options = []
        self.s.quote = None
        self.s.stage = "details" if self.s.cart else "collecting"
        return self.finish("not_found")

    def dish(self, q: str, replacing: str | None = None) -> StepResult:
        i, x = self.i, self.x
        wanted = None if i.unknown_restaurant else i.restaurant or x.restaurant
        if self.s.deferred_choices and not i.restaurant:
            places = {o.restaurant for o in self.s.deferred_choices[-1]}
            if len(places) == 1:
                local = next(iter(places))
                if _search(self.menu, q, local):
                    wanted = local
        found = _search(self.menu, q, wanted)
        if replacing and not found:
            found = _search(self.menu, q)  # another restaurant: it becomes a separate order of the basket
        if replacing and not found:
            self.missing(q, wanted)
            self.cart()
            return self.finish("not_found")
        if not found and wanted and self.s.cart and not i.restaurant:
            found = _search(self.menu, q)
        missing = not found
        if missing:
            self.missing(q, wanted)
            found = (_search(self.menu, q) or self.menu.similar(q))[:10]
            if not found and wanted and i.restaurant:  # nothing alike: two real dishes of the place asked about
                mains = [item for item in self.menu.of(wanted) if item.group == "main"]
                found = sorted(mains, key=lambda item: item.price_kzt)[:2]
        allowed = [item for item in found if planner.allowed(self.menu, item, x)]
        if found and not allowed:
            if i.action != "info":
                return self.blocked(found[0])
            # A question about a price deserves an answer even when the dish does not suit the guest.
            self.r.data["restricted"] = True
            self.r.options = _choices(found[:2], self.menu, 1)
            return self.finish("info")
        if (size := i.people or i.for_people) and not missing:
            # "Ташкентский на двоих" is a name on the menu, not only the number of guests.
            sized = [item for item in allowed if item.serves == size and FOR_PEOPLE.search(fold(item.name))]
            if len(sized) == 1:
                allowed, i.quantity = sized, None if i.quantity == size else i.quantity
        # A group said now, or before the first dish: "нас пятеро" and then "плов".
        people = i.people or (x.people if not self.s.cart else None)
        shown = allowed[:2] if missing else allowed
        count = len(shown)
        limit = x.budget_total
        if limit and not missing and not i.quantity and people and people > 1:
            spent = sum(self.menu.line(c.item_id, c.qty).amount for c in [*self.s.cart, *self.s.later])

            def cost(item: MenuItem) -> int:
                return item.price_kzt * _portions(item, None, people)

            if fitting := [item for item in shown if spent + cost(item) <= limit]:
                shown = fitting
            elif personal := [item for item in shown if item.group in PERSONAL]:
                cheapest = min(personal, key=cost)
                self.note("budget_short", cheapest, amount=cost(cheapest))
        alone = i.budget_kzt and not self.s.cart and (not people or people < 2)  # "рамен до 4500"
        portions = i.quantity or (1 if alone else None)
        if limit and portions and not missing:
            spent = sum(self.menu.line(c.item_id, c.qty).amount for c in [*self.s.cart, *self.s.later])
            if within := [item for item in allowed if spent + item.price_kzt * portions <= limit]:
                shown = within
        opts = _choices(shown, self.menu, i.quantity, people)
        if limit and i.quantity and opts and not missing:
            spent = sum(self.menu.line(c.item_id, c.qty).amount for c in [*self.s.cart, *self.s.later])
            cheapest_set = min(opts, key=lambda o: o.total)
            if spent + cheapest_set.total > limit:  # said before the choice, not after it
                self.note("nothing_fits", self.menu.get(cheapest_set.lines[0].item_id), amount=cheapest_set.total)
        if i.action == "info" and any(note.code == "budget_short" for note in self.r.notes):
            # "Does it fit?" is answered with the sum, nothing is put up for choice.
            note = next(note for note in self.r.notes if note.code == "budget_short" and note.item_id)
            item = self.menu.get(cast(str, note.item_id))
            self.r.lines = [self.menu.line(item.id, _portions(item, None, people))]
            return self.finish("info")
        if people and not self.s.cart and not i.quantity:
            self.s.counted_for = people
        for option in opts:
            option.replacing = replacing
        self.r.data["choosing"] = _shown(q)
        self.r.data["found"] = len(allowed)
        if self.s.cart and opts and all(o.restaurant != x.restaurant for o in opts):
            self.note("one_restaurant")
        if len(opts) == 1 and count == 1 and not missing and not i.unknown_restaurant and i.action == "add":
            return self.put(opts[0])
        kind: ReplyKind = "not_found" if missing else "info" if i.action == "info" else "dish_choice"
        return self.offer(opts, kind, "dish_choice")

    def notes_for(self, lines: list[CartLine]) -> list[str]:
        """ "донер: без лук" of a dish that waits for its own order is not told with this one."""

        def of(note: str, group: list[CartLine]) -> bool:
            words = roots(note.split(": без ")[0])
            return any(words & roots(self.menu.get(line.item_id).name) for line in group)

        s = self.s
        return [n for n in s.operator_notes if ": без " not in n or of(n, lines) or not of(n, s.later)]

    def cart(self) -> None:
        r, x = self.r, self.x
        if self.s.later and not self.s.cart:
            self.promote()
        r.lines = [self.menu.line(c.item_id, c.qty) for c in self.s.cart]
        r.total = sum(line.amount for line in r.lines)
        r.later = [self.menu.line(c.item_id, c.qty) for c in self.s.later]
        if r.later:
            r.data["places"] = {line.item_id: self.menu.get(line.item_id).restaurant for line in r.later}
        if x.zone and x.fulfilment != "pickup":
            r.delivery = rules.delivery_info(r.total, x.zone)

    def last_address(self) -> str | None:
        """Where the last delivery of this talk went. Offered only in the same zone and never filled in by itself."""
        return next(
            (
                q.address
                for q in reversed(self.s.placed)
                if q.address and q.delivery and q.delivery.zone == self.s.slots.zone
            ),
            None,
        )

    def details(self) -> StepResult:
        s, r, x = self.s, self.r, self.x
        if s.deferred_choices:
            return self.resume_choice()
        if s.later and not s.cart:
            self.promote()
        self.cart()
        s.quote = None
        s.options = []
        s.pending = []
        for line in s.cart:
            item = self.menu.get(line.item_id)
            unknown = item.protein == "unknown" and item.group != "drink"
            if any(self.menu.mentions(item, w) or (unknown and roots(w) & roots("мясо")) for w in x.allergies):
                r.data["conflict"] = item.name
                return self.blocked(item)
            if x.vegetarian and item.group != "drink" and item.protein != "none":
                r.data.update(conflict=item.name, conflict_diet=item.protein)
                return self.blocked(item)
        if not s.upsell_offered and not s.upsell_declined:
            s.upsell_offered = True
            r.upsell = planner.upsell(self.menu, s.cart, x)
            if r.upsell:
                s.stage = "upsell"
                s.pending = ["upsell"]
                s.upsell_items = [r.upsell[0].item_id]
                self.events.append(Event(kind="upsell_offered", item_ids=s.upsell_items))
                if x.budget_total:
                    excess = (r.total or 0) + r.upsell[0].amount - x.budget_total
                    if excess > 0:
                        self.note("over_budget", amount=excess)
                return self.finish("upsell")
        s.stage = "details"
        if not x.fulfilment:
            r.questions = ["fulfilment"]
        elif x.fulfilment == "delivery" and not x.zone:
            r.questions = ["zone"]
        elif x.fulfilment == "delivery" and not x.address:
            r.questions = ["address"]
            self.note("fake_address")
            if self.unsure:
                r.data["new_address"] = s.offered_address = self.unsure
            elif last := self.last_address():
                r.data["last_address"] = s.offered_address = last
        else:
            if not x.time:
                r.questions.append("time")
            if not x.payment:
                r.questions.append("payment")
                self.note("payment_simulated")
        if r.questions:
            s.pending = list(r.questions)
            return self.finish("details")
        assert x.restaurant and x.payment and x.fulfilment
        self.times(x.restaurant)
        slot = self.held(r.slots[0])
        if slot != r.slots[0]:
            r.slots = [slot]
        quote = Quote(
            id="",
            restaurant=x.restaurant,
            lines=r.lines,
            total=r.total or 0,
            delivery=r.delivery,
            slot=slot,
            address=x.address if x.fulfilment == "delivery" else None,
            payment=x.payment,
            people=x.people,
            operator_notes=self.notes_for(s.cart),
        )
        data = quote.model_dump(mode="json", exclude={"id", "restaurant", "total", "people"})
        data.update(session_id=s.session_id, order_seq=s.order_seq)
        quote.id = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        s.quote = r.quote = s.promised = quote
        s.stage = "quote"
        s.pending = ["confirm"]
        self.note("payment_simulated")
        return self.finish("quote")

    def held(self, slot: SlotInfo) -> SlotInfo:
        """A time already shown holds while it is still possible: a drink added later must not move the order."""
        kept, x = self.s.promised, self.x
        if not kept or (x.time and not x.time.asap):
            return slot  # an exact time is computed the same way every time
        old = kept.slot
        same = (kept.restaurant, old.fulfilment, old.branch) == (x.restaurant, slot.fulfilment, slot.branch)
        return old if same and self.now + ANSWER_TIME <= old.at <= slot.at else slot

    def requote(self) -> StepResult:
        """The promised time can no longer be kept: a new one, and the guest is told why it moved."""
        self.s.promised = None
        self.r.data["expired"] = True
        return self.details()

    def remind(self, kind: ReplyKind = "question") -> StepResult:
        """Nothing about the order changed: the same quote and the same time wait for the answer."""
        q = self.s.quote
        assert q
        if q.slot.at < self.now + ANSWER_TIME:
            return self.requote()
        self.r.data["waiting"] = q.restaurant
        self.r.lines, self.r.total = q.lines, q.total  # carried, not listed again
        self.r.slots = [q.slot.model_copy(update={"adjusted": False, "reason": "ok"})]
        return self.finish(kind)

    def order_status(self, asked: str) -> StepResult:
        """Where the order is and what is in it, read from what is stored: nothing is recalculated."""
        s, r = self.s, self.r
        sent = s.stage == "handed_off" or not (s.cart or (s.stage == "quote" and s.quote))
        quote = (s.last_order or s.quote) if sent else (s.quote if s.stage == "quote" else None)
        if quote:
            r.data["order_state"] = "sent" if sent else "waiting"
            r.data["restaurant"] = quote.restaurant
            if sent:
                r.order_number = s.last_order_number
            r.slots = [quote.slot.model_copy(update={"adjusted": False, "reason": "ok"})]
            if asked == "order":
                r.quote, r.lines, r.total, r.delivery = quote, quote.lines, quote.total, quote.delivery
        else:
            if s.cart:
                self.cart()
            else:
                r.data["no_order"] = True
            if asked == "eta":
                self.times(self.x.restaurant)
        return self.finish("info")

    def confirm(self, q: Quote) -> StepResult:
        # Validate the absolute promise, allowing up to 15 minutes to respond.
        cutoff = q.slot.at - timedelta(hours=1)
        check = rules.find_slot(
            self.pickup_place(self.menu.restaurant(q.restaurant))
            if q.slot.fulfilment == "pickup"
            else self.menu.restaurant(q.restaurant),
            q.slot.fulfilment,
            cutoff,
            TimeWish(at=q.slot.at.strftime("%H:%M"), day="today" if cutoff.date() == q.slot.at.date() else "tomorrow"),
        )
        if q.slot.at < self.now + ANSWER_TIME or check.at != q.slot.at or check.branch != q.slot.branch:
            return self.requote()
        self.order = self.s.last_order = q
        self.s.promised = None
        self.s.stage = "handed_off"
        self.s.pending = []
        self.r.quote = q
        self.r.lines = q.lines
        self.r.total = q.total
        self.r.delivery = q.delivery
        self.r.slots = [q.slot]
        self.events.append(
            Event(kind="order_confirmed", restaurant=q.restaurant, item_ids=[line.item_id for line in q.lines])
        )
        self.s.placed = [*self.s.placed, q][-3:]
        if self.s.later:
            self.s.operator_notes = [n for n in self.s.operator_notes if ": без " not in n or n not in q.operator_notes]
            self.promote()
            self.s.stage = "details"
            self.s.order_seq += 1
            self.s.upsell_offered = True
            self.r.later = [self.menu.line(c.item_id, c.qty) for c in self.s.cart]
            self.r.data["places"] = {line.item_id: self.s.slots.restaurant for line in self.r.later}
            self.r.data["next_order"] = True
        return self.finish("confirmed")

    def answered(self) -> bool:
        """The message has the value that was just asked for and nothing more."""
        said = [q for q in FIRST if getattr(self.i, SLOT.get(q, q)) not in (None, "unknown")]
        return bool(self.pending_before) and said == self.pending_before[:1]

    def next_step(self) -> Slot | None:
        s, x = self.s, self.x
        if not s.guided or s.cart or s.options:
            return None
        return next((q for q in FIRST if q not in s.steps_asked and getattr(x, SLOT.get(q, q)) is None), None)

    def recommend(self) -> StepResult:
        s, i, x, r = self.s, self.i, self.x, self.r
        if step := self.next_step():
            s.steps_asked.append(step)
            s.questions_asked = 2
            s.pending, r.questions = [step], [step]
            return self.finish("question")
        s.dish_queue = []
        wanted = x.restaurant or (planner._CUISINES[x.cuisine][0] if x.cuisine else None)
        slots = {
            rest.name: rules.find_slot(rest, x.fulfilment or "delivery", self.now, x.time)
            for rest in self.menu.restaurants
        }
        closed = frozenset(
            name
            for name, t in slots.items()
            if t.reason in ("before_open", "after_close")
            or (t.reason == "min_60" and t.at - self.now >= timedelta(minutes=65))
        )
        all_closed = len(closed) == len(slots)
        if wanted and wanted in closed:
            self.note("restaurant_closed", word=wanted)
            self.times(wanted)
        if all_closed:
            closed = frozenset()
        plan = x.model_copy()
        if plan.restaurant and plan.restaurant in closed:
            plan.restaurant = None
        if plan.cuisine and set(planner._CUISINES[plan.cuisine]) <= closed:
            plan.cuisine = None
        another = i.action == "another"
        cheaper = i.action == "cheaper"
        food = bool(
            x.people or x.budget_kzt or x.spicy or x.vegetarian or x.veg_people or x.exclude or x.cuisine or x.children
        )
        timed = bool(i.time or i.fulfilment) and not food
        ready = bool(
            s.options
            or s.shown_items
            or s.questions_asked >= 2
            or cheaper
            or another
            or (
                x.people
                and (x.restaurant or x.cuisine or x.budget_kzt or x.spicy or x.vegetarian or x.veg_people or x.exclude)
            )
        )
        opts: list[ProposedSet] = []
        kind: ReplyKind = "proposal"
        if ready or x.budget_total:
            key = plan.model_dump_json(exclude={"address", "payment", "time", "zone", "fulfilment"})
            opts = _plan(self.menu, key, closed, cheaper, another)
            if not opts and x.budget_total:
                opts = _plan(self.menu, key, closed, True, False)
                if opts and opts[0].total > x.budget_total:
                    kind = "impossible_budget"
                    ready = True
        if timed and not s.options and not s.shown_items and s.questions_asked >= 2:
            return self.finish("time")
        if not ready:
            qs: list[Slot] = ["cuisine", "budget"] if x.people else ["people", "spicy"]
            r.questions = [q for q in qs if not getattr(x, "budget_kzt" if q == "budget" else q)][
                : 2 - s.questions_asked
            ]
            s.questions_asked += len(r.questions)
            s.pending = list(r.questions)
            return self.finish("time" if timed else "question")
        if another:
            opts = [o for o in opts if not any(line.item_id in s.shown_items for line in o.lines)][:2]
        if cheaper and s.options and opts:
            previous = min(o.total for o in s.options)
            lower = [o for o in opts if o.total < previous]
            if not lower:
                self.note("cheapest_shown")
            opts = lower or opts[:1]
        if not opts and another and s.shown_items:
            unseen = Menu((item for item in self.menu.items if item.id not in s.shown_items), self.menu.restaurants)
            opts = planner.propose(unseen, plan, closed=closed)
        if not opts:
            self.note("no_more_options")
            return self.offer([], "question", "proposal")
        if all_closed and not r.slots:
            self.times(min(opts, key=lambda o: slots[o.restaurant].at).restaurant)
        if i.budget_kzt and x.budget_scope == "total":
            self.note("budget_total", amount=x.budget_total)
        return self.offer(opts, kind, "proposal")

    def remark(self, text: str) -> None:
        wish_text = f"Просьба гостя: {text}"
        if wish_text not in self.s.operator_notes and len(self.s.operator_notes) < MAX_NOTES:
            self.s.operator_notes.append(wish_text)
        self.note("guest_remark", word=text)

    def ask_allergies(self, again: bool = False) -> StepResult:
        """The list is already stored; the request itself waits for the answer."""
        s = self.s
        if not again:
            s.held = self.i.model_copy(update={"allergies": [], "exclude": [], "lang": s.lang})
            s.choice_missed = False
        s.quote, s.options, s.deferred_choices, s.cart_edit = None, [], [], None
        s.stage = "details" if s.cart else "collecting"
        s.pending = ["allergy"]
        self.r.notes = [note for note in self.r.notes if note.code != "allergy_operator"]
        self.r.data["allergens"] = list(self.x.allergies)
        self.r.data["again"] = again
        return self.finish("question")

    def settle_allergies(self) -> None:
        """Only an explicit "nothing else" or "not to milk" shortens the list, everything else keeps it."""
        i, s, x = self.i, self.s, self.x
        kept = [w for w in x.allergies if w not in i.not_allergic and (not i.allergy_only or w in i.allergies)]
        if kept and kept != x.allergies:
            gone = {f"Аллергия: {word}" for word in x.allergies if word not in kept}
            x.allergies = kept
            s.operator_notes = [note for note in s.operator_notes if note not in gone]
        if i.allergies or i.not_allergic:
            self.r.notes = [note for note in self.r.notes if note.code != "allergy_operator"]
            for word in x.allergies:
                self.note("allergy_operator", word=word)
        s.pending, s.choice_missed = [], False
        held, s.held = s.held, None
        if held and not i.dish_query and i.action in ("answer", "recommend", "unknown", "add", "remove", "checkout"):
            self.merge()
            self.i = held.model_copy(update={"yes_no": None, "option": None}, deep=True)
            if self.i.action == "unknown":
                self.i.action = "answer"

    def second_reading(self) -> None:
        """The model's dishes win when the menu, the options on the screen and the allergies agree with them."""
        i, s, x = self.i, self.s, self.x
        if not i.or_dish:
            return

        def ids(query: str) -> set[str]:
            found = _search(self.menu, query, x.restaurant) or _search(self.menu, query)
            return {item.id for item in found if not any(self.menu.mentions(item, word) for word in x.allergies)}

        if s.options and s.pending and s.pending[0] in ("proposal", "dish_choice", "switch_restaurant"):
            named = [
                n
                for n, option in enumerate(s.options, 1)
                if any(self.menu.named(self.menu.get(line.item_id), i.or_dish) for line in option.lines)
            ]
            if len(named) == 1 and i.action in ("add", "answer", "recommend", "unknown", "info") and not i.also:
                if s.pending == ["dish_choice"]:
                    name = s.options[named[0] - 1].lines[0].name
                    i.dish_query, i.choice_words, i.action = name[:120], list(tokens(fold(name))), "add"
                else:
                    i.dish_query, i.action = None, "answer"
                i.option, i.yes_no = named[0], None
                return
        if not i.dish_query or i.action not in ("add", "remove") or i.replace:
            return
        ours = [DishWish(query=i.dish_query, quantity=i.quantity, additive=i.additive), *i.also]
        theirs = [DishWish(query=i.or_dish, quantity=None, additive=i.additive), *i.or_also]
        absent = self.matches(i.dish_query) or not all(self.matches(wish.query) for wish in theirs)
        if i.action == "remove" and absent:
            return
        found, known = [ids(wish.query) for wish in theirs], [ids(wish.query) for wish in ours]
        if i.action == "add" and not all(found):
            return
        words = roots(" ".join(wish.query for wish in theirs))
        for wish, mine in zip(ours, known, strict=True):
            if len(theirs) < len(ours) and not roots(wish.query) <= words and mine:
                return  # the model has left out a dish that is on the menu
        result = []
        for wish, its in zip(theirs, found, strict=True):
            same = next((n for n, mine in enumerate(known) if mine & its), None)
            if same is None and len(ours) == len(theirs) == 1:
                same = 0
            if same is None:
                result.append(wish)
                continue
            keep = known[same] and known[same] <= its  # the words of the rules say the same or more
            result.append(
                DishWish(
                    query=ours[same].query if keep else wish.query,
                    quantity=wish.quantity or ours[same].quantity,
                    additive=ours[same].additive,
                )
            )
        i.dish_query, i.quantity, i.also = result[0].query, result[0].quantity, result[1:]

    def unique_repairs(self) -> bool:
        """Resolve every guessed name locally before applying any part of a multi-dish edit."""
        i = self.i
        if not i.repaired_dish or not i.dish_query:
            return True
        place = self.x.restaurant or i.restaurant
        if self.s.cart and i.restaurant and i.restaurant != place:
            return False
        if not self.s.cart and i.action == "add":  # several dishes fit: they are offered, the guest picks
            return all(_search(self.menu, query) for query in (i.dish_query, *(wish.query for wish in i.also)))
        for query in (i.dish_query, *(wish.query for wish in i.also)):
            found = _search(self.menu, query, place)
            if len(found) != 1:
                return False
            place = found[0].restaurant
        return True

    def run(self) -> StepResult:
        s, i, r, x = self.s, self.i, self.r, self.x
        a = i.action
        s.misses = s.misses + 1 if a == "unknown" else 0
        edit = i.action == "remove" or i.corrected or i.replace or i.keep_only
        if s.later and i.dish_query and edit and not i.inquiry and s.stage not in ("handed_off", "cancelled"):
            if done := self.edit_waiting():
                return done
            i, a = self.i, self.i.action
        old = x.model_copy(deep=True)
        offered, s.offered_address = s.offered_address, None
        if i.address and i.address_unsure and s.pending == ["address"]:
            self.unsure, i.address = i.address, None  # saved only after "да"
        if offered and s.pending == ["address"] and i.yes_no == "yes" and not i.address:
            i.address = (self.last_address() or offered) if i.address_unsure else offered
        if i.allergies or i.exclude or i.vegetarian is not None or i.spicy != "unknown":
            self.remember_diet()
        if i.exclude and a not in ("add", "remove") and not i.dish_query:
            self.tell_the_kitchen()
        if i.remark:
            self.remark(i.remark)
        if i.count_unclear and s.cart and s.stage not in ("handed_off", "cancelled"):
            s.quote, s.pending, s.options, s.stage = None, [], [], "details"  # an old yes must not confirm it
            self.cart()
            r.data["count_unclear"] = i.count_unclear
            return self.finish("question")
        if i.kids_unclear:
            self.note("kids_unclear")
        if i.cuisine_absent:
            self.note("no_cuisine")
        if i.cuisine_asked:
            self.note("cuisine_nearest", word=i.cuisine_asked)
        if i.bad_people:
            i.people = i.children = None  # whatever else was read from that number
            self.note("bad_people")
        # A dish, a cancellation or a call for a person said with it goes the usual way.
        if i.bad_people and a in ("unknown", "recommend", "answer") and not (i.dish_query or s.cart):
            self.merge()  # the sum and the cuisine said with it are not asked again
            # Nothing is offered before the number is known: the next message must be read as the answer.
            s.pending, r.questions = ["people"], ["people"]
            return self.finish("question")
        resumed = s.pending == ["allergy"]
        if resumed:
            if i.yes_no == "no" and not (i.allergies or i.not_allergic or i.dish_query) and not s.choice_missed:
                s.choice_missed = True
                return self.ask_allergies(again=True)
            if i.allergy_only and not set(i.allergies) <= set(old.allergies):
                i.allergy_only = False  # "только курицу" is a wish or a new allergen, not a correction of the list
                if not s.choice_missed:
                    s.choice_missed = True
                    return self.ask_allergies(again=True)
            self.settle_allergies()
            i, a = self.i, self.i.action
        if a == "off_topic":
            r.data["off_topic"] = True
            return self.finish("refusal")
        if a == "manipulation":
            self.note("no_discount")
            r.data["discount"] = i.inquiry == "discount"
            return self.finish("refusal")
        if i.asks_discount:
            self.note("no_discount")
        if i.inquiry == "popular" and a != "info":
            r.data["popular"] = True  # an honest answer next to the options the guest asked for
        elif i.inquiry in ("order", "eta"):
            return self.order_status(i.inquiry)
        elif i.inquiry:
            r.data[i.inquiry] = True
            if i.inquiry == "delivery":
                r.data["terms"] = [rules.delivery_info(0, "city"), rules.delivery_info(0, "suburb")]
                if s.cart and x.zone and x.fulfilment != "pickup" and s.stage != "handed_off":
                    total = sum(self.menu.get(line.item_id).price_kzt * line.qty for line in s.cart)
                    r.delivery = rules.delivery_info(total, x.zone)
            if i.inquiry == "menu":
                if place := i.restaurant or x.restaurant:
                    r.data["sections"] = (place, list(dict.fromkeys(item.category for item in self.menu.of(place))))
                else:
                    r.data["directory"] = True
            if i.inquiry == "portion":
                return self.portion()
            if i.inquiry == "composition":
                return self.composition()
            if i.inquiry in ("priciest", "cheapest"):
                return self.extreme()
            if i.inquiry == "compare":
                return self.compare()
            if i.inquiry == "privacy":
                return self.finish("refusal")
            if i.inquiry == "branches":
                place = i.restaurant or x.restaurant
                r.data["hours"] = [
                    rest.model_dump() for rest in self.menu.restaurants if not place or rest.name == place
                ]
            if i.inquiry == "popular" and not s.pending:
                r.questions = ["people", "spicy"] if not x.people else ["cuisine", "budget"]
                if not s.pending and not s.cart and s.stage == "collecting":
                    s.pending = list(r.questions)
            return self.finish("info")
        if a == "cancel":
            s.deferred_choices = []
            if s.last_order:
                r.order_number = s.last_order_number
            if s.stage == "handed_off" or (s.last_order and not s.cart):
                if s.stage != "handed_off":  # a choice for one more order is dropped, the accepted one is not
                    s.options, s.pending, s.dish_queue = [], [], []
                r.data["cancel_operator"] = True
                return self.finish("operator")
            r.data["previous"] = bool(s.last_order)
            s.promised = None
            if s.placed:
                r.data["kept_order"] = s.last_order_number
            s.cart = []
            s.later = []
            s.dish_queue = []
            s.pending = []
            s.options = []
            s.quote = None
            s.counted_for = None
            s.slots = Slots(allergies=x.allergies, exclude=x.exclude, vegetarian=x.vegetarian, spicy=x.spicy)
            s.cart_edit = None
            s.stage = "cancelled"
            return self.finish("cancelled")
        if a in ("greet", "thanks"):
            r.data["thanks"] = a == "thanks"
            r.data["ordered"] = s.stage == "handed_off"
            return self.finish("greeting")
        choosing = s.pending == ["dish_choice"]
        missed = choosing and not (i.dish_query or i.yes_no or i.option)
        drop = missed and s.choice_missed and bool(s.cart)
        s.choice_missed = missed and not drop
        if drop:
            s.pending, s.options, s.cart_edit = [], [], None
            if a == "unknown":
                return self.details()
        bare = i.model_dump(exclude_defaults=True).keys() <= {"action", "lang", "option", "choice_words"}
        numberless = not s.options and s.pending != ["upsell"] and s.stage not in ("handed_off", "cancelled")
        if i.option and bare and numberless:
            a = "unknown"  # a number, but nothing numbered was on the screen: number the answers now
        plain = i.numbered or i.option or i.yes_no
        if s.guided and not s.cart and not plain and a in ("add", "recommend", "answer") and not self.answered():
            s.guided = False  # free text is understood again
        if a == "unknown":
            if s.stage == "handed_off":
                r.order_number = s.last_order_number
                r.data["unclear"] = True
                return self.finish("already_confirmed")
            s.guided = True
            if not s.pending and not s.cart:
                s.pending = [next((q for q in FIRST if not getattr(x, SLOT.get(q, q))), FIRST[0])]
                s.steps_asked = s.pending.copy()
            if s.cart and not s.pending and not s.options and s.stage not in ("handed_off", "cancelled"):
                return self.details()  # nothing was asked, so ask for what is missing
            if s.stage == "quote" and s.quote:
                return self.remind("fallback")
            self.cart()  # say what is understood so far
            return self.finish("fallback")
        if a == "operator":
            if len(s.operator_notes) < 2 * MAX_NOTES:
                s.operator_notes.append("Гость просит связаться с оператором")
            return self.finish("operator")
        if i.dish_query or i.restaurant or i.cuisine or i.unknown_restaurant:
            self.events.append(
                Event(kind="request", restaurant=i.restaurant, cuisine=i.cuisine, word=_word(i.dish_query))
            )
        if a == "halal":
            r.data["halal"] = [rest.name for rest in self.menu.restaurants if "халал" in rest.cuisine_text.lower()]
            return self.finish("info")
        if a == "identity":
            r.data["identity"] = True
            return self.finish("info")
        if a == "restaurants":
            r.data["directory"] = True
            return self.finish("info")
        if a == "info" and not i.dish_query and not i.unknown_restaurant:
            about_delivery = i.fulfilment == "delivery" and not i.restaurant
            if not i.zone and not about_delivery:  # a question about delivery is not about every opening hour
                r.data["hours"] = [
                    rest.model_dump() for rest in self.menu.restaurants if not i.restaurant or rest.name == i.restaurant
                ]
            r.data["terms"] = [rules.delivery_info(0, "city"), rules.delivery_info(0, "suburb")]
            return self.finish("info")
        if s.stage in ("handed_off", "cancelled"):
            r.order_number = s.last_order_number
            if s.stage == "cancelled":
                return self.finish("cancelled")
            if a == "show_cart":
                return self.order_status("order")
            if a == "remove" or i.change or any((i.time, i.address, i.payment, i.fulfilment, i.zone)):
                r.data["change_operator"] = True
                return self.finish("operator")
            return self.finish("already_confirmed")

        if i.time and i.time.date:
            day = _day(i.time.date, self.now)
            if day:
                i.time = i.time.model_copy(update={"day": day, "date": None})
            else:
                r.data["other_day"] = True
                i.time = x.time = None
        self.merge()
        self.second_reading()
        a = i.action
        if i.allergy_doubt and x.allergies and not resumed:
            return self.ask_allergies()
        if i.people and i.people != old.people and s.cart:
            self.recount()
        for detail in i.change:
            if getattr(i, detail) is None:
                setattr(x, detail, None)
        if i.change and s.cart:
            s.quote = None
            s.pending = []
            return self.details()
        if a in ("add", "info", "remove") and not self.unique_repairs():
            if i.unknown_restaurant:
                self.note("no_such_restaurant", word=i.unknown_restaurant)
                return self.finish("info")
            if a == "info":
                return self.finish("info")
            if not s.pending:
                r.questions = ["cuisine"]
                s.pending = ["cuisine"]
            return self.finish("question")
        if i.last_quantity and s.cart:
            for line in s.cart:
                if len(s.cart) == 1 or line.item_id == s.last_item:
                    line.qty = i.last_quantity
                    s.quote = None
        if i.quantity_each and s.cart:
            for line in s.cart:
                line.qty = i.quantity_each
            s.quote = None
            if s.pending == ["dish_choice"]:
                self.cart()
                return self.offer(s.options, "dish_choice", "dish_choice")
            if s.pending != ["upsell"]:
                return self.details()
        changed = old != x
        if changed and s.quote:
            s.quote = None
            s.pending = []
            s.stage = "details"
            if a not in ("remove", "add", "info") and not i.unknown_restaurant:
                return self.details()
        if s.cart_edit and s.pending == ["dish_choice"]:
            selected = [
                o
                for n, o in enumerate(s.options, 1)
                if n == i.option or (i.dish_query and self.menu.named(self.menu.get(o.lines[0].item_id), i.dish_query))
            ]
            if len(selected) == 1:
                asked_edit = s.cart_edit
                s.cart_edit = None
                s.pending = []
                s.options = []
                return self.cart_request(asked_edit, selected[0].lines[0].item_id) or self.details()
            if i.yes_no == "no":
                s.cart_edit = None
            else:
                return self.offer(s.options, "dish_choice", "dish_choice")
        if (
            (i.corrected or i.additive)
            and i.quantity
            and s.cart
            and not (i.dish_query or i.cuisine or i.people)  # "one more wok" is a new wish
        ):
            for target in s.cart:
                if len(s.cart) == 1 or target.item_id == s.last_item:
                    target.qty = min(100, i.quantity + (0 if i.corrected else target.qty))
                    return self.details()
        if s.pending == ["upsell"]:
            accept = bool(
                i.yes_no == "yes"
                or i.option == 1
                or (
                    a == "add"
                    and i.dish_query
                    and not i.also
                    and not i.replace
                    and not self.matches(i.dish_query)
                    and any(item.id in s.upsell_items for item in _search(self.menu, i.dish_query, x.restaurant))
                )
            )
            if accept and all(planner.allowed(self.menu, self.menu.get(k), x) for k in s.upsell_items):
                self.events.append(Event(kind="upsell_accepted", item_ids=s.upsell_items))
                for k in s.upsell_items:
                    self.add(k, i.quantity or 1)
                s.pending = []
                return self.details()
            s.upsell_declined = True
            self.events.append(Event(kind="upsell_declined", item_ids=s.upsell_items))
            s.pending = []
            s.stage = "details"
        if i.unknown_restaurant:
            self.note("no_such_restaurant", word=i.unknown_restaurant)
            self.events.append(Event(kind="not_found", word=_word(i.unknown_restaurant)))
            if not i.dish_query:
                r.data["directory"] = True
                return self.finish("info")
        if i.dish_query and a == "add":
            for word in i.kitchen:
                wish_text = f"{_shown(i.dish_query)}: без {OF.get(word, word)}"
                self.note("kitchen_note", word=word)
                if wish_text not in s.operator_notes and len(s.operator_notes) < MAX_NOTES:
                    s.operator_notes.append(wish_text)
        self.name_option()
        if (
            s.cart
            and i.dish_query
            and a in ("add", "remove")
            and not i.unknown_restaurant
            and (result := self.cart_request(i))
        ):
            return result
        if a == "info" and i.dish_query and (priced := self.matches(i.dish_query)):
            r.lines = [self.menu.line(item.item_id, 1) for item in priced]
            return self.finish("info")
        if i.dish_query and (a in ("add", "info") or i.unknown_restaurant):
            if s.pending == ["dish_choice"] and a == "add" and not i.also and not i.replace and i.yes_no != "no":
                words = roots(" ".join(i.choice_words) or i.dish_query)
                matches = [o for o in s.options if roots(fold(o.lines[0].name)) <= words]
                if matches:
                    longest = max(len(tokens(o.lines[0].name)) for o in matches)
                    named = [o for o in matches if len(tokens(o.lines[0].name)) == longest]
                else:
                    ids = {item.id for item in _search(self.menu, i.dish_query, i.restaurant)}
                    named = [o for o in s.options if o.lines[0].item_id in ids]
                if len(named) > 1:
                    return self.offer(s.options, "dish_choice", "dish_choice")
                if named:
                    picked = named[0].lines[0]
                    chosen_option = _choices([self.menu.get(picked.item_id)], self.menu, i.quantity or picked.qty)[0]
                    chosen_option.replacing = named[0].replacing
                    return self.put(chosen_option)
            if s.pending == ["dish_choice"] and not i.replace and i.yes_no != "no":
                if len(s.deferred_choices) >= 8:
                    return self.offer(s.options, "dish_choice", "dish_choice")
                more = i.additive or {"и", "тоже", "еще", "тагы"} & set(i.choice_words)
                if more or not self.same_dish(i.dish_query):
                    s.deferred_choices.append(s.options)
                elif s.options and not i.quantity:
                    i.quantity = s.options[0].lines[0].qty  # "two lagmans", then the name of another kind
                s.options = []
                s.pending = []
            if i.replace:
                old_dish = roots(_shown(i.replace))
                s.operator_notes = [n for n in s.operator_notes if ": без " not in n or not old_dish & roots(n)]
                asked = s.options[0].lines[0].qty if s.pending == ["dish_choice"] and s.options else None
                removed = self.take_out(i.replace)
                i.quantity = i.quantity or removed or asked
            s.dish_queue = [*(wish.model_copy() for wish in i.also), *s.dish_queue][:8]
            if a == "add" and not s.cart and (split := self.two_places()):
                return split
            return self.dish(i.dish_query)
        if a == "remove":
            if not self.take_out(i.dish_query or "", i.quantity):
                r.data["absent"] = True
                self.cart()
                return self.finish("cart")
            if s.pending == ["dish_choice"]:
                self.cart()
                return self.offer(s.options, "dish_choice", "dish_choice")
            s.options = []
            s.pending = []
            s.quote = None
            if not s.cart:
                s.stage = "collecting"
                return self.finish("cart")
        if a == "show_cart" and not changed:
            self.cart()
            return self.finish("cart")
        logistics = {"pickup_house", "fulfilment", "zone", "address", "payment", "time"}
        preferences_changed = old.model_dump(exclude=logistics) != x.model_dump(exclude=logistics)
        if s.options and s.pending and not preferences_changed and (i.option or i.yes_no == "yes"):
            if not i.option and len(s.options) > 1 and s.pending != ["switch_restaurant"]:
                return self.finish("question")  # a bare yes does not say which one
            index = (i.option or 1) - 1
            if index >= len(s.options):
                return self.finish("fallback")
            chosen = s.options[index]
            if s.pending == ["proposal"]:
                s.counted_for = x.people
            return self.put(chosen, s.pending == ["switch_restaurant"])
        # "Feed three of us for 500" is a new request, not an answer to "which of these dishes?".
        # A number of people or a restaurant from the list alone still answers it: "two", "the first, for two of us".
        elsewhere = i.restaurant and i.restaurant not in {o.restaurant for o in s.options}
        new_wish = a == "recommend" and not s.cart and not i.option and bool(i.budget_kzt or i.cuisine or elsewhere)
        if (
            s.pending in (["dish_choice"], ["switch_restaurant"])
            and s.options
            and i.yes_no is None
            and a in ("recommend", "answer", "checkout", "another", "cheaper")
            and not new_wish
        ):
            r.data["saved_details"] = bool(i.address or i.payment or i.time)
            if i.time or i.fulfilment:
                names = {o.restaurant for o in s.options}
                if len(names) == 1 or x.fulfilment != "pickup":
                    self.times(next(iter(names)) if len(names) == 1 else None)
                return self.finish("time")
            return self.finish("question")
        if (
            s.stage == "quote"
            and s.pending == ["confirm"]
            and s.quote
            and i.yes_no == "yes"
            and not changed
            and not i.allergies
            and not i.exclude
            and not i.kitchen
            and a in ("answer", "checkout")
        ):
            return self.confirm(s.quote.model_copy(update={"operator_notes": self.notes_for(s.cart)}))
        if (
            i.yes_no == "no"
            and (not changed or s.pending == ["dish_choice"])
            and (s.options or s.pending == ["confirm"])
        ):
            edit = not s.cart or s.pending == ["confirm"]
            switch = s.pending == ["switch_restaurant"]
            s.options = []
            s.pending = []
            if s.dish_queue:
                wish = s.dish_queue.pop(0)
                i.action, i.quantity = "add", wish.quantity
                return self.dish(wish.query)
            s.quote = None
            s.stage = "details" if s.cart else "collecting"
            if edit and not switch:
                r.data["edit"] = True
                return self.finish("question")
        if s.cart:
            if s.stage == "quote" and s.quote and s.pending == ["confirm"] and s.cart == self.cart_before:
                return self.remind()
            return self.details()
        return self.recommend()


def _aside(menu: Menu, s: SessionState, inquiry: str) -> StepResult:
    """An answer beside the order: nothing that was asked or collected changes."""
    reply = Reply(kind="info", lang=s.lang)
    s.offered_address = None  # this reply names no address, so a later "да" accepts none
    if inquiry in ("wait", "more"):
        reply.data["wait" if inquiry == "wait" else "shop_more"] = True
    else:
        reply.data["mine"] = True
        ordered = s.stage == "handed_off"
        quote = s.quote if ordered or s.stage == "quote" else None
        if quote:
            reply.quote, reply.lines, reply.total = quote, quote.lines, quote.total
            reply.delivery, reply.slots = quote.delivery, [quote.slot]
        else:
            reply.lines = [menu.line(line.item_id, line.qty) for line in s.cart]
            reply.total = sum(line.amount for line in reply.lines)
        reply.later = [menu.line(line.item_id, line.qty) for line in s.later]
        earlier = s.placed[:-1] if ordered else s.placed
        reply.data["earlier"] = [[q.restaurant, ", ".join(line.name for line in q.lines)] for q in earlier]
        reply.data["last_number"] = s.last_order_number
        if reply.lines:
            reply.data["restaurant"] = menu.get(reply.lines[0].item_id).restaurant
        if ordered:
            reply.data["ordered"] = True
            reply.order_number = s.last_order_number
    reply.text = replies.render(reply)
    return StepResult(state=s, reply=reply)


OPEN_QUESTIONS = ("dish_choice", "allergy", "over_budget", "switch_restaurant")
WARNINGS = ("allergy_operator", "kitchen_note", "guest_remark")  # never lost behind a later answer


def _stepped(state: SessionState, intent: Intent) -> tuple[Intent, SessionState]:
    """ "Одну убери", "еще две": the portions of the dish changed last."""
    state = state.model_copy(deep=True)
    line = next((x for x in state.cart if x.item_id == state.last_item), state.cart[-1])
    line.qty += intent.step or 0
    if line.qty <= 0:
        state.cart.remove(line)
    state.quote, state.stage, state.pending = None, "collecting", []
    update = {"step": None, "action": "answer" if state.cart else "show_cart"}
    return intent.model_copy(update=update), state


def step(menu: Menu, state: SessionState, intent: Intent, now: datetime) -> StepResult:
    """Never mutates state. The returned reply already has its text rendered."""
    if then := intent.then:  # "убери колу и добавь еще одну пиццу": one after the other, the last one answers
        first = step(menu, state, intent.model_copy(update={"then": None}), now)
        if first.state.pending[:1] and first.state.pending[0] in OPEN_QUESTIONS:
            return first  # "which one?" is asked before anything else is done
        if first.state.cart == state.cart:
            return first  # nothing was taken out: adding on top would not be what was asked
        second = step(menu, first.state, then, now)
        kept = [n for n in first.reply.notes if n.code in WARNINGS and n not in second.reply.notes]
        if kept:
            second.reply.notes += kept
            second.reply.text = replies.render(second.reply)
        return StepResult(state=second.state, reply=second.reply, events=[*first.events, *second.events])
    if intent.what_if:  # "а если еще один, сколько выйдет?": the sum is told, the cart stays
        tried = step(menu, state, intent.model_copy(update={"what_if": False}), now)
        health = ("allergies", "exclude", "vegetarian", "allergy_doubt", "not_allergic", "remark")
        asked = Intent(action="show_cart", lang=intent.lang, **{key: getattr(intent, key) for key in health})
        shown = step(menu, state, asked, now)
        shown.reply.notes += [n for n in tried.reply.notes if n.code in WARNINGS and n not in shown.reply.notes]
        if tried.state.cart != state.cart:
            total = sum(menu.line(line.item_id, line.qty).amount for line in tried.state.cart)
            shown.reply.notes.append(Note(code="would_be", amount=total))
        elif intent.fulfilment == "pickup":
            shown.reply.notes.append(Note(code="pickup_free"))
        shown.reply.text = replies.render(shown.reply)
        return shown
    if state.stage in ("handed_off", "cancelled"):  # a closed order is not changed by a short correction
        intent = intent.model_copy(update={"step": None, "house": None, "shift": None})
    if intent.step and state.cart:
        intent, state = _stepped(state, intent)
    if intent.house and state.slots.address:
        address = re.sub(r"(?<![\w-])\d+\w?(?![\w-])", intent.house, state.slots.address, count=1)
        intent = intent.model_copy(update={"address": address, "action": "answer"})
    # Into the address said now, else into the one already known.
    if intent.parts and (base := intent.address or state.slots.address):
        intent = intent.model_copy(update={"address": address_parts.merge(base, intent.parts)})
    if intent.shift and state.slots.time and state.slots.time.at:
        hour, minute = map(int, state.slots.time.at.split(":"))
        total = min(max(hour * 60 + minute + intent.shift, 0), 23 * 60 + 59)
        moved = state.slots.time.model_copy(update={"at": f"{total // 60:02}:{total % 60:02}"})
        intent = intent.model_copy(update={"time": moved, "action": "answer"})
    s = state.model_copy(deep=True)
    s.lang = intent.lang
    held, s.held_cart = s.held_cart, None
    if held:
        s.pending = []
    if intent.inquiry in ("wait", "my_order", "more"):
        return _aside(menu, s, intent.inquiry)
    if held and (answer := _settle_budget(menu, s, held, intent, now)):
        return answer
    food = (intent.inquiry in (None, "popular") and intent.action == "add") or (
        intent.action == "recommend"
        and any(
            (
                intent.people,
                intent.cuisine,
                intent.restaurant,
                intent.dish_query,
                intent.budget_kzt,
                intent.vegetarian,
                intent.exclude,
                intent.allergies,
                intent.spicy != "unknown",
                intent.children,
            )
        )
    )
    asks_price = intent.action == "info" and bool(intent.dish_query) and not intent.inquiry
    after = None
    if s.stage in ("handed_off", "cancelled") and (food or asks_price):
        sent = s.stage == "handed_off"
        after = (s.last_order_number or True) if sent and intent.action == "add" else None
        notes = [n for n in s.operator_notes if n.startswith("Аллергия: ")]
        allergies = list(dict.fromkeys([*s.slots.allergies, *(n.split(": ", 1)[1] for n in notes)]))
        s = SessionState(
            session_id=s.session_id,
            lang=intent.lang,
            order_seq=s.order_seq + 1,
            last_order_number=s.last_order_number,
            last_order=s.last_order or (s.quote if sent else None),
            placed=s.placed,
            guest=s.guest,
            slots=Slots(
                allergies=allergies,
                vegetarian=bool(s.guest) and s.slots.vegetarian,
                exclude=s.slots.exclude if s.guest else [],
            ),
            operator_notes=notes,
        )
    before = s.model_copy(deep=True)
    turn = _Turn(menu, s, intent, now)
    if after:
        turn.r.data["after_order"] = after
    result = _within_budget(menu, before, turn.run(), intent, now)
    return _told_if_unchanged(before, result, intent)


def _told_if_unchanged(before: SessionState, result: StepResult, intent: Intent) -> StepResult:
    """An edit at the confirmation that changed nothing is said aloud, so a "да" is not given to it by mistake."""
    old, new = before.quote, result.state.quote
    edits = intent.yes_no is None and intent.action not in ("info", "show_cart", "greet", "checkout")
    if not (edits and before.pending == ["confirm"] and result.reply.kind == "quote" and old and new):
        return result
    if old.id != new.id or result.reply.notes:
        return result
    result.reply.notes.append(Note(code="not_changed"))
    result.reply.text = replies.render(result.reply)
    return result


def _sum(menu: Menu, lines: list[CartLine]) -> int:
    return sum(menu.line(line.item_id, line.qty).amount for line in lines)


def _settle_budget(menu: Menu, s: SessionState, held: HeldCart, intent: Intent, now: datetime) -> StepResult | None:
    """ "да" right after the question, or the new sum named, takes exactly that change. Anything else drops it."""
    # Anything more than an answer (an allergy, a wish, another request) goes the usual way and drops the change.
    if intent.action not in ("answer", "recommend", "checkout", "unknown") or intent.dish_query or intent.remark:
        return None
    if intent.allergies or intent.exclude or intent.vegetarian is not None or intent.spicy != "unknown":
        return None
    named = bool(intent.budget_kzt and intent.budget_kzt >= held.total)
    agreed = intent.yes_no != "no" and (intent.yes_no == "yes" or intent.consent or named)
    if not agreed and intent.yes_no != "no":
        return None
    turn = _Turn(menu, s, Intent(action="answer", lang=intent.lang), now)
    if agreed:
        s.cart, s.later, s.counted_for = held.cart, held.later, held.counted_for
        s.slots.budget_kzt, s.slots.budget_scope = held.total, "total"
        s.operator_notes = list(dict.fromkeys([*s.operator_notes, *held.operator_notes]))
        s.slots.restaurant, s.dish_queue = held.restaurant or s.slots.restaurant, held.dish_queue
    if s.cart or s.later:
        return turn.details()
    turn.r.data["edit"] = True
    return turn.finish("question")


def _within_budget(menu: Menu, before: SessionState, result: StepResult, intent: Intent, now: datetime) -> StepResult:
    """One check for every way into the cart: a change that goes over the limit waits for the guest's yes."""
    s = result.state
    limit = s.slots.budget_total
    total = _sum(menu, [*s.cart, *s.later])
    old = _sum(menu, [*before.cart, *before.later])
    if result.order or not limit or total <= limit or total <= old:
        return result
    # The excess of the offered drink or dessert was named with the offer, so a plain "да" accepts it.
    if before.pending == ["upsell"] and not intent.dish_query and (intent.yes_no == "yes" or intent.option == 1):
        offered = sum(menu.line(item_id, 1).amount for item_id in before.upsell_items)
        if total <= old + offered:
            return result
    held = HeldCart(
        cart=s.cart,
        later=s.later,
        total=total,
        counted_for=s.counted_for,
        operator_notes=s.operator_notes,
        restaurant=s.slots.restaurant,
        dish_queue=s.dish_queue,
    )
    # The kitchen hears nothing about a dish not yet agreed to; what the guest said about themselves stays.
    said = [n for n in s.operator_notes if n.startswith(("Аллерг", "Просьба гостя: "))]
    s.operator_notes = list(dict.fromkeys([*before.operator_notes, *said]))
    s.slots.restaurant, s.dish_queue = before.slots.restaurant, before.dish_queue
    s.cart, s.later, s.counted_for = before.cart, before.later, before.counted_for
    s.upsell_offered, s.upsell_items = before.upsell_offered, before.upsell_items
    s.held_cart, s.quote, s.options, s.deferred_choices, s.cart_edit = held, None, [], [], None
    s.pending, s.stage = ["over_budget"], "details" if s.cart else "collecting"
    reply = Reply(kind="over_budget", lang=intent.lang, data={"now": now.isoformat(), "budget": limit})
    reply.lines = [menu.line(line.item_id, line.qty) for line in [*held.cart, *held.later]]
    reply.total = total
    reply.notes = [Note(code="over_limit", amount=total - limit), Note(code="cart_now", amount=old)]
    # A warning about an allergy or a wish to the kitchen is not lost behind the question about money.
    reply.notes += [n for n in result.reply.notes if n.code in WARNINGS]
    reply.buttons = [
        Button(id="да", title="Иә" if intent.lang == "kk" else "Да"),
        Button(id="нет", title="Жоқ" if intent.lang == "kk" else "Нет"),
    ]
    reply.text = replies.render(reply)
    events = [event for event in result.events if event.kind != "upsell_accepted"]
    return StepResult(state=s, reply=reply, events=events)
