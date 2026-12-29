"""Guest text -> Intent. The model reads almost every message, the rules check it and work alone without it.

Whatever is trivial (a button, a bare yes, the number just asked for) or private (an address, a phone) never
leaves the server. The rules always win on allergies, refusals and the consent to an order.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Protocol

from pydantic import BaseModel, Field

from app.domain import UNNAMED, Intent, Lang, Pending, SessionState
from app.llm.errors import LLMError
from app.menu import Menu
from app.nlu.lexicon import AMOUNTS, HYPHENATED, NUMBERS

PIN = "📍 Адрес: "  # what a location shared in WhatsApp is turned into
SAME_PLACE = re.compile(r"(?:да,? )?(?:туда же|тот же адрес|конечно)|(?:иә,? )?сол жерге")


class NluContext(BaseModel):
    """What short answers depend on."""

    lang: Lang = "ru"
    pending: list[Pending] = Field(default_factory=list)
    has_cart: bool = False
    ordered: bool = Field(default=False, description="An order was confirmed in this talk.")
    guided: bool = Field(default=False, description="The question had numbered answers.")
    allergy_open: bool = Field(default=False, description="An allergy was mentioned, but not to what.")
    # For the model only. Dish names come from the menu, guest messages have passed `private`.
    cart: list[str] = Field(default_factory=list)
    last_dish: str | None = None
    options: list[str] = Field(default_factory=list)
    recent: list[str] = Field(default_factory=list)
    sure: bool = Field(default=False, description="The rules have an answer: do not wait long for the model.")


class Parsed(BaseModel):
    intent: Intent
    confident: bool = Field(description="False: ask the model, if there is one.")
    rest: str = Field(default="", description="The text without a remark to the staff, if there was one.")


class IntentProvider(Protocol):
    async def extract(self, text: str, ctx: NluContext) -> Intent:
        """Raises app.llm.errors.LLMError on any failure (timeout, rate limit, invalid output)."""
        ...


def context(menu: Menu, state: SessionState) -> NluContext:
    return NluContext(
        lang=state.lang,
        pending=state.pending,
        has_cart=bool(state.cart),
        ordered=bool(state.placed),
        guided=state.guided,
        allergy_open=UNNAMED in state.slots.allergies,
        cart=[f"{line.item_id} {menu.get(line.item_id).name} x{line.qty}" for line in state.cart[:12]],
        last_dish=menu.get(state.last_item).name if state.last_item else None,
        options=[" + ".join(line.name for line in option.lines) for option in state.options[:3]],
        recent=state.recent,
    )


STREET_CASE = re.compile(
    r"(?:ая|ова|ева|ина|ской|ского|овых|евых|овой|евой)$"
)  # "абая пятнадцать", but not "нужно два"


HONORIFICS = ("хана ", "хан ", "батыра ", "батыр ", "би ", "бия ", "ана ", "акын ", "акына ")  # end a street name


CONTACT = re.compile(
    r"\b(?:номер\w*|телефон\w*|тел)\b\D{0,12}\d(?:[\s()./–—-]*\d){3}|\b\d\d[-–—]\d\d[-–—]\d\d\b|\b(?:инстаграм|инста|телега|телеграм|телеграмм|instagram|telegram)\w*|"
    r"\b(?:у|возле|напротив) [а-я]{3,}(?:ского|ова|ева)\b"  # "жду у маяковского"
)


def dictated(s: str) -> bool:
    """A phone in words: six numbers in a row, or three next to the word "номер"."""
    run, enough = 0, 3 if re.search(r"\b(?:номер|телефон)", s) else 6
    for word in re.findall(r"\w+", s):
        if word in ("и", "плюс"):
            continue
        run = run + 1 if spelled(word) or word.isdecimal() or word in ("ноль", "нол", "ноля", "нуль", "жуз") else 0
        if run >= enough:
            return True
    return False


def spelled(word: str) -> bool:
    return word in NUMBERS or word in AMOUNTS


def large(word: str, text: str) -> bool:
    """A house number in words, "маресьев сорок пять": tens or hundreds that count neither money nor people."""
    from app.nlu.lexicon import HUNDREDS_RU, TENS_KK, TENS_RU

    counted = r"(?: \w+)? (?:тыс\w*|мын|тенге\w*|тг|адам\w*|киси\w*|чел\w*|гост\w*|минут\w*|порци\w*)"
    return word in {*TENS_RU, *TENS_KK, *HUNDREDS_RU} and len(re.findall(rf"\b{word}\b", text)) > len(
        re.findall(rf"\b{word}{counted}", text)
    )


def unbranded(text: str) -> str:
    """The text without the names of our restaurants: "Friday-ден 2 бургер" holds no address."""
    from app.nlu.lexicon import RESTAURANTS
    from app.text import fold

    s = fold(text)
    if len(s) != len(text):
        return text
    for pattern in RESTAURANTS.values():
        for m in re.finditer(rf"\b(?:{pattern})\w{{0,4}}(?:-?[дтн][ае]н\b)?", s):
            text = text[: m.start()] + "…" * len(m[0]) + text[m.end() :]
    return text


def named(text: str) -> bool:
    """ "Я Айгуль", "везите на Маресьева": a capital letter on an unknown word that does not open a sentence."""
    from app.nlu import lexicon as lex
    from app.nlu.rules import RU_WORDS, ZONE, before_number
    from app.text import fold

    known = "|".join((*lex.RESTAURANTS.values(), *lex.CUISINES.values(), lex.FOOD, lex.PREFERENCE, RU_WORDS, ZONE))
    capital = r"[А-ЯЁӘҒҚҢӨҰҮҺІA-Z]"
    words = re.findall(rf"(?<=[^\s.!?\n])[ \t]+({capital}\w{{2,}})", text)  # not the first word of a sentence
    words += re.findall(rf"(?:^|[.!?\n])\s*({capital}\w{{2,}})\s*(?=[-.!?,;:\n—–]|$)", text)  # "Здравствуйте. Айгуль"
    return any(not before_number(fold(w)) and not re.search(rf"\b(?:{known})\b", fold(w)) for w in words)


# Where the guest lives stays on the server.
# After "доставка на" only a clock time is safe: "до 28 школы" and "на 8 марта" name a place.
HOME = re.compile(
    r"\bживу\b|проживаю|\b(?:я|мы) (?:на|в|у|около|возле|рядом)\b|\bдоставк\w* (?:к|ко) |\bв доме\b|тұрамын"
    r"|\bдоставк\w* (?:до|на) (?!\d{1,2}[:.]\d\d\b|\d{1,2} ?(?:час\w*|утра|вечера|дня|ночи)\b)\w",
    re.I,
)


def private(text: str, ctx: NluContext, base: Intent) -> bool:
    """True: the text may hold an address, a phone or a name, so it stays on the server."""
    from app.nlu.rules import ADDRESS, HOUSE, MAX_CHARS, NAMED, PLACE, STREET, before_number, find
    from app.text import fold

    text = re.sub(r"\s+", " ", text.strip())[:MAX_CHARS]
    if (
        "address" in ctx.pending
        or base.address
        or base.had_address
        or base.parts
        or (base.then and base.then.address)
        or sum(ch.isdigit() for ch in text) >= 7
    ):
        return True
    if HOME.search(text):
        return True
    text = unbranded(text)
    if "@" in text or re.search(r"\+\s*\d", text) or named(text):
        return True
    s = fold(text)
    if CONTACT.search(s) or dictated(s):
        return True
    s = re.sub(r"[а-я]+", lambda m: "1" if s[: m.start()].endswith(HONORIFICS) and spelled(m[0]) else m[0], s)
    if any(find(pattern, s) for pattern in (ADDRESS, STREET, HOUSE, NAMED, PLACE)):
        return True
    # "Абая 15", "Абая-15", "1-мая 15": an unknown word right before a number may be a street.
    pieces = re.findall(r"[^\W\d_]+|\d+|[\s,.№#-]+|.", s)
    word = ""
    for piece in pieces:
        if piece.isdecimal() or large(piece, s) or (piece in NUMBERS and STREET_CASE.search(word)):
            if len(word) > 2 and not before_number(word):
                return True
            word = ""
        elif piece.isalpha():
            word = piece
        elif not re.fullmatch(r"[\s,.№#-]+", piece):
            word = ""
    for number in re.finditer(r"\d+", s):  # "Аль-Фа-Раби 15", "Ростов-на-Дону 15", "Ак-Су 15"
        before = s[max(0, number.start() - 60) : number.start()].rstrip(" ,.№#-").rsplit(None, 1)
        parts = re.findall(r"[^\W\d_]+", before[-1]) if before and "-" in before[-1] else []
        dish = "-".join(parts) in HYPHENATED  # "том-ям 2"
        if parts and not dish and not all(map(before_number, parts)):
            return True
    return False


def trivial(text: str, base: Intent, ctx: NluContext) -> bool:
    """The rules read it with certainty: a button, a bare yes or no, the value that was just asked for."""
    from app.nlu.rules import real_dish

    everything = r"(?:отмен\w*|удал\w*|убер\w*) (?:(?:весь|мой|этот) )*(?:вс[её]|заказ\w*)"
    if base.action == "cancel" and re.search(everything, text.lower()):
        return not re.search(r"\b(?:кроме|но|только|лучше|вместо|оставь\w*|хотя)\b", text.lower())
    if base.action == "cancel" and ctx.has_cart and len(re.findall(r"\w+", text)) > 3:
        return False  # a long message may give up one dish, not the whole order
    if (
        base.numbered
        or base.inquiry
        or base.action in ("cancel", "manipulation", "identity", "greet", "thanks", "halal", "restaurants")
    ):
        return True
    said = base.model_dump(exclude_defaults=True).keys() - {"lang", "action", "choice_words", "budget_scope"}
    if said and said <= {"yes_no", "option"}:
        return True
    words = len(re.findall(r"\w+", text))
    if len(said) != 1 or words > 2:
        return False
    asked = {"budget": "budget_kzt", "dish_choice": "dish_query"}
    return said <= {asked.get(slot, slot) for slot in ctx.pending} or (
        said == {"dish_query"} and real_dish(base.dish_query or "")
    )


def may_answer(model: Intent, base: Intent, text: str, ctx: NluContext) -> bool:
    from app.nlu.rules import objects, willing

    asked = ctx.pending[0] if ctx.pending else ""
    if model.yes_no == "no":
        return asked in ("upsell", "proposal", "dish_choice", "switch_restaurant", "confirm")
    if asked not in ("upsell", "confirm"):
        return False
    said = (model.model_dump(exclude_defaults=True).keys() | base.model_dump(exclude_defaults=True).keys()) - {
        "lang", "action", "yes_no", "choice_words",
    }  # fmt: skip
    if asked == "confirm" and not willing(text):
        return False
    return not said and not objects(text) and model.action in ("answer", "checkout", "thanks", "unknown")


# "As soon as possible" has to be said: a wish beside a yes ("тек лук коп салып бериндерши") is not a new time.
SOON_SAID = (
    r"\d|\b(?:щас|сейчас|час|минут|скор|скар|поскор|быстр|бистр|побыстр|срочн|сразу|немедл|торопи|поторопи|ранн|рано|раньше|"
    r"пораньше|ближайш|опозд|опазд|по готовн|как (?:\w+ )?(?:при)?готов|"
    r"казир|тез|дереу|жылдам|шапшан|ерте|жакын|дайын бол)"
)
# What the model may add to a message that the rules have understood.
ADDS = ("people", "children", "time", "payment", "fulfilment", "zone", "budget_kzt", "budget_scope")
CHANGES = {"quantity", "additive", "corrected", "replace", "dish_query", "time", "payment", "people", "change",
           "exclude", "allergies"}  # fmt: skip


def combine(base: Intent, model: Intent, text: str, ctx: NluContext, confident: bool) -> dict[str, Any]:
    from app.nlu.rules import ingredient, partial, real_dish
    from app.text import fold, roots

    known = base.model_dump(exclude_defaults=True)
    patch = model.model_dump(exclude_defaults=True, exclude={"lang", "address", "option", "consent", "keep_only"})
    if not patch.get("time"):
        patch.pop("time", None)
    if "confirm" in ctx.pending and confident and model.yes_no == "yes" and (base.yes_no == "yes" or base.consent):
        return known  # both read a consent
    if "payment" not in ctx.pending and not ctx.has_cart:
        patch.pop("payment", None)
    if model.people and not base.people and partial(fold(text)):
        model = model.model_copy(update={"people": None})  # "у одного аллергия": the group stays
        patch.pop("people", None)
    if ill := [word for word in model.allergies if re.search(r"диабет|давлен|гастрит", fold(word))]:
        patch["allergies"] = [word for word in model.allergies if word not in ill]  # an illness is not a food
        model = model.model_copy(update={"allergies": patch["allergies"]})
    if model.exclude:  # an unwanted food has to be named, a wish for chicken does not exclude beef
        said = {ingredient(word) or word for word in re.findall(r"\w+", fold(text))}
        words = [word for word in model.exclude if {ingredient(fold(word)) or fold(word)} & said]
        words = words or [word for word in model.exclude if roots(word) & roots(fold(text))]
        model = model.model_copy(update={"exclude": words})
        patch.pop("exclude", None)
        patch |= {"exclude": words} if words else {}
    soon = model.time and model.time.asap and not model.time.at
    if soon and ctx.has_cart and "time" not in ctx.pending and not base.time and not re.search(SOON_SAID, fold(text)):
        patch.pop("time", None)
        model = model.model_copy(update={"time": None})
    if model.yes_no and not may_answer(model, base, text, ctx):
        patch.pop("yes_no")
    if not ctx.has_cart:
        for key in ("additive", "corrected", "replace", "change"):
            patch.pop(key, None)
    if model.dish_query and not real_dish(model.dish_query) and (confident or model.action == "recommend"):
        patch.pop("dish_query", None)  # "мягкое блюдо" is a wish, not a name to look up
        patch.pop("also", None)
    if confident:
        merged = {key: patch[key] for key in ADDS if key in patch} | known
        if "dish_query" in patch and base.action in ("unknown", "answer", "recommend", "checkout", "remove") and (
            model.action in ("add", "remove") and not base.dish_query
        ):  # fmt: skip
            merged |= {key: patch[key] for key in ("action", "dish_query", "quantity", "also") if key in patch}
        if model.action == "info" and base.action == "add" and "?" in text:
            merged["action"] = "info"
        patch.pop("change", None)
    else:
        if base.dish_query and not real_dish(base.dish_query) and model.action != "unknown":
            for key in ("action", "dish_query", "quantity"):  # a guess of the rules, the model has read the phrase
                known.pop(key, None)
        elif base.dish_query:
            patch.pop("also", None)  # the rules have already split the dishes
        merged = patch | known
    asked(merged, base, model)
    if base.action == "cancel" and model.action in ("add", "remove", "answer", "checkout", "show_cart"):
        merged |= {key: patch[key] for key in ("action", "dish_query", "quantity", "also") if key in patch}
    edits(merged, patch, base, model, text, ctx)
    details(merged, patch, base, model, ctx)
    for key in ("allergies", "exclude", "change"):
        words = list(dict.fromkeys(known.get(key, []) + patch.get(key, [])))[:10]
        if words:
            merged[key] = words
    if "confirm" in ctx.pending and merged.get("yes_no") == "yes" and (model.yes_no == "no" or CHANGES & patch.keys()):
        merged.pop("yes_no")  # "да, но две порции" changes the order first
    return merged


# A message with one of these says what to do: it is not only a question.
STATED = ("dish_query", "yes_no", "option", "address", "replace", "change", "time", "people", "budget_kzt", "cuisine")


def asked(merged: dict[str, Any], base: Intent, model: Intent) -> None:
    """The model names the question the rules missed, but never in place of something the guest said to do."""
    if base.inquiry == "unlisted" and model.dish_query:  # the rules did not know the word, the model names a dish
        merged.pop("inquiry", None)
        merged["action"] = model.action
        return
    if base.inquiry:
        return
    merged.pop("inquiry", None)
    if not model.inquiry or model.action != "info":
        return
    if base.action in ("add", "remove", "cancel", "operator", "checkout") or any(
        getattr(base, key) not in (None, []) for key in STATED
    ):
        return
    merged |= {"action": "info", "inquiry": model.inquiry}


def in_cart(query: str, ctx: NluContext) -> bool:
    from app.text import fold, roots

    return bool(roots(fold(query)) & roots(fold(" ".join(ctx.cart))))


def edits(
    merged: dict[str, Any], patch: dict[str, Any], base: Intent, model: Intent, text: str, ctx: NluContext
) -> None:
    """The cart: the model reads what is done to the order, the rules know the names of the dishes."""
    from app.nlu.rules import real_dish
    from app.text import fold

    if base.dish_query and model.dish_query and real_dish(base.dish_query):
        # The number said before the choice stays, unless the guest says "one" now.
        one = re.search(r"\b(?:1|од(?:ин|на|ну|но|ного|ной)|бир|биреу\w*)\b", fold(text))
        guessed = ctx.pending == ["dish_choice"] and model.quantity == 1 and not one
        opposite = base.keep_only and model.action == "remove"  # it names what goes, the rules what stays
        if model.quantity and not base.also and not guessed and not opposite:
            merged["quantity"] = model.quantity
        if not base.replace and not model.replace and not opposite:
            merged |= {"or_dish": model.dish_query, "or_also": model.also}
        if (
            ctx.has_cart
            and model.action == "remove"
            and base.action in ("add", "answer", "recommend")
            and not base.keep_only
        ):
            merged["action"] = "remove"
        if ctx.has_cart and model.action == "add" and base.action == "remove" and not in_cart(base.dish_query, ctx):
            merged["action"] = "add"  # there is nothing like it to take out
        if ctx.has_cart and model.replace and not base.replace and real_dish(model.replace):
            merged |= {"action": "add", "replace": model.replace, "dish_query": model.dish_query}
            merged.pop("also", None)
        elif ctx.has_cart and (model.corrected or model.additive):
            # A dish named while choosing is the answer; it is one more only when the guest says so.
            more = model.additive and (base.additive or ctx.pending != ["dish_choice"])
            merged |= {"corrected": model.corrected, "additive": more and not model.corrected}
    elif ctx.has_cart and not base.dish_query and not model.dish_query and (model.additive or model.corrected):
        if model.corrected and not model.quantity:
            return
        merged |= {
            "action": base.action if base.action != "unknown" else "answer",
            "quantity": model.quantity or 1,
            "corrected": model.corrected,
            "additive": not model.corrected,
        }
        if base.people and not model.people:  # the same number, read as guests
            merged.pop("people", None)
    if ctx.options and model.dish_query and model.action in ("add", "answer") and not model.also:
        merged["or_dish"] = model.dish_query  # the name of an option on the screen is a choice


def details(merged: dict[str, Any], patch: dict[str, Any], base: Intent, model: Intent, ctx: NluContext) -> None:
    if model.people and (ctx.has_cart or not base.people):
        merged["people"] = model.people
        if base.quantity == model.people and not base.dish_query:
            merged.pop("quantity", None)
    if model.payment and "payment" in patch:
        merged["payment"] = model.payment
    if "time" not in patch:
        return
    if not base.time:
        merged["time"] = patch["time"]
        return
    ours, theirs = base.time.model_dump(exclude_defaults=True), patch["time"]
    if base.time.at and model.time and model.time.at:
        minutes = [int(at[:2]) * 60 + int(at[3:]) for at in (base.time.at, model.time.at)]
        if (minutes[0] - minutes[1]) % 720 == 0:  # the rules know the opening hours: "в 6" is 18:00
            theirs = {key: value for key, value in theirs.items() if key != "at"}
        merged["time"] = ours | theirs
    else:
        merged["time"] = theirs | ours


def unlike(base: Intent, model: Intent) -> bool:
    """The model heard an allergen that the rules did not: both are kept, and the guest is asked."""
    from app.nlu.rules import ingredient
    from app.text import fold

    ours, theirs = ({ingredient(fold(w)) or fold(w) for w in one.allergies} for one in (base, model))
    return bool(theirs - ours and ours)


async def understand(text: str, ctx: NluContext, provider: IntentProvider | None) -> Intent:
    from app.nlu.rules import parse, reordered
    from app.nlu.talk import (
        address_only,
        at_address,
        chatter,
        dishes,
        everything,
        more,
        not_yet,
        place,
        sure_address,
        talk,
        without_ingredient,
    )

    if text.startswith(PIN):  # a shared location is an address for certain: no word of it is read as a dish
        read = parse(text, ctx).intent
        return Intent(action="answer", address=text[len(PIN) :][:300], zone=read.zone, lang="ru")
    original, text = text, reordered(text, ctx.pending)  # the same words for every reader below
    said_low = text.strip(" .!").lower()
    if ctx.pending == ["address"] and said_low not in ("конечно",) and SAME_PLACE.fullmatch(said_low):
        # address_unsure beside "yes": "туда же" is the last address, not the one just repeated.
        return Intent(action="answer", yes_no="yes", address_unsure=True, lang=parse(text, ctx).intent.lang)
    if inquiry := talk(text, ctx.has_cart or ctx.ordered):
        return Intent(action="info", inquiry=inquiry, lang=parse(text, ctx).intent.lang)
    if ctx.has_cart and everything(text):
        return Intent(action="cancel", lang=parse(text, ctx).intent.lang)
    if ctx.has_cart and more(text):  # at the address step any other text would be saved as the address
        return Intent(action="info", inquiry="more", lang=parse(text, ctx).intent.lang)
    asked = ctx.has_cart and "address" in ctx.pending
    if asked:
        text = without_ingredient(text)
    said = at_address(text) if asked else None
    if isinstance(said, Intent):
        return said.model_copy(update={"lang": parse(text, ctx).intent.lang})
    if said is None and asked and not place(text) and chatter(text):
        said = text  # read as an ordinary message, so an allergy said here is not lost
    if said:  # one more dish instead of the address
        ctx = ctx.model_copy(update={"pending": []})
        if chatter(said) and "?" in said and parse(said, ctx).intent.dish_query:
            return Intent(action="info", inquiry="more", lang=parse(said, ctx).intent.lang)
        text = said
    result = parse(text, ctx)
    result.intent = base = dishes(text, result.intent, ctx.has_cart)
    if said and not_yet(text):
        result.intent = base = base.model_copy(update={"action": "unknown", "address": None})
    if asked and not said and not base.address and place(text) and base.action in ("unknown", "answer"):
        result.intent = base = base.model_copy(update={"action": "answer", "address": text.strip()[:300]})
    if asked and base.address:
        unsure = not sure_address(base.address)
        update = {"address": address_only(base.address), "address_unsure": unsure}
        if "аллерги" in text.lower():  # "Абая 15, у меня аллергия на орехи": both are kept
            aside = parse(text, ctx.model_copy(update={"pending": []})).intent
            update["allergies"] = list(dict.fromkeys([*base.allergies, *aside.allergies]))
        result.intent = base = base.model_copy(update=update)
    if result.rest:
        text = result.rest  # the remark is kept for the staff, only the rest is read further
    # Two commands in one message are read by the rules: the model answers with one.
    hidden = private(original, ctx, base) or private(text, ctx, base)  # rewriting must not uncover anything
    if (base.then or base.what_if) and provider is not None and not hidden:
        # The rules alone read two commands or a price question: it only checks what is said about health.
        try:
            model = await provider.extract(text, ctx.model_copy(update={"sure": result.confident}))
            return base.model_copy(
                update={
                    "allergies": list(dict.fromkeys([*base.allergies, *model.allergies])),
                    "exclude": list(dict.fromkeys([*base.exclude, *model.exclude])),
                    "allergy_doubt": base.allergy_doubt or unlike(base, model),
                }
            )
        except Exception as exc:
            logging.getLogger(__name__).warning("%s", type(exc).__name__)
            return base
    if (
        provider is None
        or said
        or base.then
        or base.what_if
        or base.step
        or base.house
        or base.shift
        or hidden
        or (result.confident and trivial(text, base, ctx))
    ):
        return base
    try:
        model = await provider.extract(text, ctx.model_copy(update={"sure": result.confident}))
        if not isinstance(model, Intent):
            raise TypeError
        merged = combine(base, model, text, ctx, result.confident)
        marks = {"or_dish": merged.pop("or_dish", None), "or_also": merged.pop("or_also", [])} | {
            key: getattr(base, key)
            for key in (
                "places",
                "choice_words",
                "repaired_dish",
                "remark",
                "hold",
                "allergy_only",
                "not_allergic",
                "town",
                "house",
                "step",
                "shift",
                "wish_places",
                "parts",
                "swap",
                "had_address",
                "bare_without",
                "cuisine_absent",
            )
        }
        if base.hold:
            merged = {key: value for key, value in merged.items() if key not in ("yes_no", "consent")}
        marks["allergy_doubt"] = base.allergy_doubt or unlike(base, model)
        if base.dish_query or not (merged.get("corrected") or merged.get("additive")):
            marks["last_quantity"] = base.last_quantity
        merged = {key: value for key, value in merged.items() if key not in marks}
        intent = Intent.model_validate(merged | {"lang": base.lang}, strict=True)
        return intent.model_copy(update=marks)
    except Exception as exc:
        if not (result.confident or isinstance(exc, (LLMError, ValueError, TypeError))):
            raise
        logging.getLogger(__name__).warning("%s", type(exc).__name__)
        return base
