"""What the bot remembers about a guest who has a personal code.

The code opens allergies, diet and ordered dishes. It never opens an address or a phone: they are not stored.
"""

import re
import secrets
from typing import Any

from app.domain import UNNAMED, Lang, Quote, SessionState
from app.menu import Menu

ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O and 1/I: the code is typed by hand
CODE = re.compile(r"MK-[2-9A-HJ-NP-Z]{8}")
SAID = re.compile(r"(?<![\w-])[МMmм][КKkк][- ]?([2-9A-HJ-NP-Za-hj-np-z]{8})(?![\w-])")
KEPT_ORDERS = 5

Profile = dict[str, Any]

_ASKS = {
    "repeat": (
        r"повтори(?:те)? (?:мой |прошлый |последний )*заказ",
        r"(?:как|то же самое что|тоже самое что) в прошлый раз",
        r"өткен жолғы(?:дай| тапсырысты қайтала)",
    ),
    "recall": (
        r"что (?:ты|вы) (?:обо мне )?(?:помнишь|помните|знаешь|знаете)(?: обо мне| про меня)?",
        r"мені не білесің",
    ),
    "code": (r"(?:какой |покажи )?(?:у меня )?(?:мой )?код|мой код какой", r"менің кодым(?: қандай)?"),
    "forget": (r"забудь(?:те)? (?:меня|все обо мне|всё обо мне)|удали(?:те)? мои данные", r"мені ұмыт"),
}
_PATTERNS = {name: re.compile("|".join(patterns)) for name, patterns in _ASKS.items()}


def hidden(text: str) -> str:
    """The code is a key to the guest's memory: the journal the owner reads keeps it masked."""
    return SAID.sub("MK-••••••••", text)


def new_code() -> str:
    return "MK-" + "".join(secrets.choice(ALPHABET) for _ in range(8))


def said_code(text: str) -> tuple[str | None, str]:
    """The code in a message and the message without it."""
    found = SAID.search(text)
    if not found:
        return None, text
    rest = " ".join((text[: found.start()] + " " + text[found.end() :]).split())
    rest = re.sub(r"(?i)\b(?:это )?(?:мой |менің )?(?:код|кодым)\b\s*[:—-]?", "", rest).strip(" ,.:—-")
    return f"MK-{found[1].upper()}", rest


def asked(text: str) -> str | None:
    said = " ".join(re.sub(r"[^\w\s-]", " ", text.lower()).split())
    return next((name for name, pattern in _PATTERNS.items() if pattern.fullmatch(said)), None)


def seed(state: SessionState, profile: Profile) -> None:
    """A stored restriction is added to the talk, never taken from it."""
    slots = state.slots
    slots.allergies = list(dict.fromkeys([*slots.allergies, *profile.get("allergies", [])]))[:10]
    slots.exclude = list(dict.fromkeys([*slots.exclude, *profile.get("exclude", [])]))[:10]
    slots.vegetarian = slots.vegetarian or bool(profile.get("vegetarian"))
    notes = [f"Аллергия: {word}" for word in slots.allergies if word != UNNAMED]
    state.operator_notes = list(dict.fromkeys([*state.operator_notes, *notes]))


def updated(
    profile: Profile,
    before: SessionState,
    after: SessionState,
    vegetarian: bool | None,
    named: list[str],
    order: Quote | None,
    number: int | None,
) -> Profile:
    """Only what this message changed is written over the stored profile: an older talk must not undo a newer one."""
    result = dict(profile)
    removed = set(before.slots.allergies) - set(after.slots.allergies)
    linked = before.guest != after.guest  # a code that appears now takes all that the talk already knows
    old = [] if linked else before.slots.allergies
    added = [w for w in after.slots.allergies if (w not in old or w in named) and w != UNNAMED]
    if linked and after.slots.vegetarian:
        result["vegetarian"] = True
    if removed or added:
        kept = [w for w in result.get("allergies", []) if w not in removed]
        result["allergies"] = list(dict.fromkeys([*kept, *added]))
    if exclude := [w for w in after.slots.exclude if w not in before.slots.exclude]:
        result["exclude"] = list(dict.fromkeys([*result.get("exclude", []), *exclude]))
    if vegetarian is not None:
        result["vegetarian"] = vegetarian
    if order and number:
        entry = {
            "number": number,
            "restaurant": order.restaurant,
            "items": [[line.item_id, line.qty] for line in order.lines],
        }
        old = [o for o in result.get("orders", []) if o["number"] != number]
        result["orders"] = [*old, entry][-KEPT_ORDERS:]
    return result


def last_items(menu: Menu, profile: Profile) -> list[tuple[str, int]]:
    """Dishes of the last order that are still on the menu."""
    orders = profile.get("orders") or []
    known = {item.id for item in menu.items}
    return [(item_id, qty) for item_id, qty in orders[-1]["items"] if item_id in known] if orders else []


def summary(menu: Menu, profile: Profile, lang: Lang) -> str:
    """Names only: a price is shown when the dishes are really in the cart."""
    kk = lang == "kk"
    out = []
    if allergies := profile.get("allergies"):
        out.append("Аллергия: " + ", ".join(allergies) + ".")  # the same word in both languages
    if exclude := profile.get("exclude"):
        out.append(("Қоспау: " if kk else "Не добавлять: ") + ", ".join(exclude) + ".")
    if profile.get("vegetarian"):
        out.append("Вегетарианец." if not kk else "Вегетариандық тағам.")
    if items := last_items(menu, profile):
        dishes = ", ".join(f"{qty} × {menu.get(item_id).name}" for item_id, qty in items)
        place = menu.get(items[0][0]).restaurant
        out.append(f"Соңғы тапсырыс, {place}: {dishes}." if kk else f"В прошлый раз, {place}: {dishes}.")
    return "\n".join(out)
