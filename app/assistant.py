"""Free talk about the food, beside the order.

The model words the answer and picks dishes by their ids. Names and prices always come from the menu, and such a
turn never changes the order.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from app import planner, rules
from app.domain import Button, Intent, Lang, Pending, Reply, ReplyLine, SessionState
from app.menu import Menu


class Chat(BaseModel):
    topic: Literal["talk", "order", "off_topic", "health"]
    reply: str = Field(default="", max_length=600)
    dishes: list[str] = Field(default_factory=list, max_length=3)


@runtime_checkable
class Talker(Protocol):
    async def converse(self, text: str, context: str) -> Chat: ...


POLITE: dict[Lang, str] = {
    "ru": "Давайте без грубых слов, пожалуйста 🙏 С заказом я с радостью помогу.",
    "kk": "Өтінемін, дөрекі сөз айтпайық 🙏 Тапсырыс беруге қуана көмектесемін.",
}
ONLY_FOOD: dict[Lang, str] = {
    "ru": "Я помогаю только с едой и заказами 🙂 Подсказать что-нибудь из меню?",
    "kk": "Мен тек тағам мен тапсырыс бойынша көмектесемін 🙂 Мәзірден бірдеңе ұсынайын ба?",
}

_RUDE = re.compile(
    r"\b(?:(?:на|по|о|от|ни)?ху[йяеё]\w*|(?:рас|под)?пизд\w*|бля(?:д\w*|т\w*)?|сук[аи]|муда[кч]\w*|пидо?р\w*"
    r"|(?:за|вы|на|по|у|разъ|отъ|долбо)?[её]б(?:а|у|ан|л)\w*|нахер|қотақ\w*|котак\w*|сігейін|сигейин)\b",
    re.I,
)
_ASKS = re.compile(
    r"\?|\b(?:что\b|чего\b|почему|сколько|поч[её]м|цен[аыу]|стоит|стоимост|лучше|посовет"
    r"|порекоменд|подскажи|расскажи"
    r"|есть\b|бар\b|как\b(?! можно)|как(?:ой|ая|ие|ое|ого|ую|ом)\b|откуда|где\b|когда\b|до скольки|долго|чем\b|"
    r"вкусн|сытн|популярн|қанша|бағасы|ұсын|қандай|не бар)",
    re.I,
)
# Commands about the order: the engine carries them out.
_COMMANDS = ("manipulation", "operator", "cancel", "remove", "show_cart", "checkout", "cheaper", "another")
# What only the engine may take in: health, a party to feed, an address.
_ALWAYS = (
    "allergies", "allergy_doubt", "not_allergic", "remark", "address", "had_address", "parts", "house", "then",
    "people", "children", "budget_kzt", "change", "consent",
)  # fmt: skip
# A detail of the order when it is told, only a topic when it is asked about.
_TOLD = ("payment", "time", "fulfilment", "zone")
# "сколько стоит донер?" orders nothing, "добавьте колу, сколько будет?" does.
_ORDERS = re.compile(r"добав|давай|хочу|закаж|оформ|возьм|беру|убер|замен|\bқос|алайын|берің", re.I)
# At the address step any unknown word may be a street or a landmark: only a question made of these goes out.
_SAFE = frozenset(
    [
        "а",
        "и",
        "ну",
        "что",
        "ещё",
        "еще",
        "посоветуете",
        "посоветуешь",
        "посоветуйте",
        "лучше",
        "вкусного",
        "есть",
        "попить",
        "к",
        "сколько",
        "стоит",
        "стоят",
        "доставка",
        "доставки",
        "чем",
        "как",
        "платить",
        "оплатить",
        "можно",
        "картой",
        "наличными",
        "каспи",
        "долго",
        "ждать",
        "какие",
        "какой",
        "у",
        "вас",
        "донер",
        "напиток",
        "напитки",
        "десерт",
        "десерты",
        "цена",
        "почем",
        "почём",
    ]
)
# Health and ingredients are never the model's to judge: a missing word in a description proves nothing.
_HEALTH = re.compile(
    r"аллерг|астм|гастрит|давлени|диабет|беремен|болею|плохо от|задыха|сыпь|отравил|нельзя|непереносим|не перенош"
    r"|язв|панкреат|изжог|кормлю груд|стане(?:т|тся) плохо|рыб|морепродукт|кревет|соя\b|соев|горчиц|орех|арахис"
    r"|кунжут|глютен|лактоз|молок|яйц|яиц|\bм[её]д\b|пшениц|\bсыр|сметан|сельдер|\bлук\b|\bмук[аиуе]\b|свинин"
    r"|алкогол|состав|начинк|кладут|из чего|там есть|есть там|есть ли (?:там|в)\b|внутри|что входит|с чем"
    r"|что в н[её]м|ішінде не|ингредиент|жаңғақ|шошқа|құрамы",
    re.I,
)
# With a cart, a question that also names a detail or a dish is the engine's, unless it plainly asks to be told.
_TELL = re.compile(
    r"сколько (?:стоит|стоят|вышло|всего|грамм)|стоит доставка|поч[её]м|\bцена\b|\bчем\b"
    r"|как(?:ой|ая|ие|ого|ую)\b|что (?:лучше|посовет|к |еще|ещё)"
    r"|посовет|вкусн|сытн|большой|долго|платить|у вас (?:есть|бывает)|откуда|расскажи|қанша|қандай"
    r"|как (?:дела|погода)",
    re.I,
)
_MONEY = re.compile(r"\d[\d\s]*(?=\s*(?:₸|тенге|тг\b|теңге))")
_GREETS = re.compile(r"^\s*(?:привет|здравств|добрый|салам|сәлем|сәлеметсіз|хай\b)", re.I)
_HELLO = re.compile(r"^(?:здравствуйте|привет|добрый (?:день|вечер)|сәлеметсіз бе|сәлем)[!,.]\s*(?:👋\s*)?", re.I)


def rude(text: str) -> bool:
    return bool(_RUDE.search(text))


def asks(text: str) -> bool:
    return bool(_ASKS.search(text))


def only_rude(text: str, intent: Intent) -> bool:
    """Swearing with nothing to do in it: "отмените, бля" or "у меня аллергия, сука" are still obeyed."""
    idle = intent.action in ("unknown", "off_topic", "answer", "greet") and not (intent.dish_query or intent.yes_no)
    return rude(text) and idle and not any(getattr(intent, name) for name in (*_ALWAYS, *_TOLD))


def question(text: str, intent: Intent) -> bool:
    unsure = re.search(r"не знаю|білмеймін", text, re.I)  # "не знаю, что хочу" orders nothing
    wish = intent.dish_query and re.search(r"можно", text, re.I)  # "можно колу?", not "можно картой?"
    return (
        asks(text) and (bool(unsure) or not (_ORDERS.search(text) or wish)) and not re.search(r"\d\d|\b[2-9]\b", text)
    )


def talkable(text: str, intent: Intent, pending: list[Pending], has_cart: bool = False) -> bool:
    """True: the guest asks or chats. The model may still say that it is an order."""
    if intent.numbered or intent.option or intent.yes_no or intent.action in _COMMANDS or "allergy" in pending:
        return False
    if intent.inquiry in ("priciest", "cheapest", "compare"):
        return False  # only the menu can rank and compare dishes
    asked = question(text, intent)
    soft = ("children",) if asked else ()  # "что-нибудь для ребёнка подскажи?" is a question
    if _HEALTH.search(text) or any(getattr(intent, name) for name in _ALWAYS if name not in soft):
        return False
    if intent.action == "off_topic":
        return True
    known = set(re.findall(r"\w+", text.lower())) <= _SAFE
    if {"zone", "address"} & set(pending) and not (asked and known):
        return False  # the answer to these questions may name where the guest lives
    if asked:
        change = any(getattr(intent, name) for name in (*_TOLD, "dish_query", "quantity"))
        if "confirm" in pending:  # the next "да" places the order, so any change must be seen by the engine
            return not change
        return not (has_cart and change and not _TELL.search(text))
    if pending:
        return intent.action in ("greet", "thanks", "identity")
    told = any(getattr(intent, name) for name in _TOLD) or intent.spicy != "unknown" or intent.exclude
    ordering = intent.dish_query or intent.cuisine or intent.restaurant or intent.unknown_restaurant
    return not (told or ordering or intent.vegetarian is not None or _ORDERS.search(text) or re.search(r"\d", text))


def _facts(menu: Menu, state: SessionState) -> list[str]:
    """Everything the model may quote. A number that is not here is not let through."""
    city, suburb = rules.delivery_info(0, "city"), rules.delivery_info(0, "suburb")
    facts = [
        f"Доставка с 10:00 до 24:00. Бесплатно по городу от {city.free_from} тенге, в пригород от "
        f"{suburb.free_from} тенге, иначе курьер от {city.courier_from} тенге, точную цену называет оператор.",
        "Оплата: наличными, картой или Kaspi. Самовывоз бесплатный. Бронь и точное время ожидания: у оператора.",
    ]
    halal = [place.name for place in menu.restaurants if "халал" in place.cuisine_text.lower()]
    facts.append(f"Халяль в данных меню указан только у: {', '.join(halal)}. Про остальные подтверждает оператор.")
    for place in menu.restaurants:
        where = "; ".join(f"{b.address}, {b.opens}-{b.closes}" for b in place.branches)
        facts.append(f"{place.name} ({place.cuisine_text}): {where}")
    if state.cart:
        lines = [menu.line(x.item_id, x.qty) for x in state.cart]
        for line in lines:
            item = menu.get(line.item_id)
            facts.append(
                f"В заказе: {line.name} x{line.qty}, {line.unit_price} тенге за штуку, {item.restaurant}. "
                f"{item.description} {item.composition} "
                f"{'Острое.' if item.spicy else 'Не острое.'} {item.spicy_warning or ''} {item.portion}"
            )
        facts.append(f"Сумма заказа без доставки: {sum(line.amount for line in lines)} тенге.")
    return facts


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", re.sub(r"(?<=\d)[\s,](?=\d{3})", "", text)))


def context(menu: Menu, state: SessionState, now: datetime) -> str:
    rows: list[str] = []
    place = ""
    for item in menu.items:
        if not planner.allowed(menu, item, state.slots):
            continue
        if item.restaurant != place:
            place = item.restaurant
            rows.append(f"# {place}")
        rows.append(f"{item.id}|{item.name}|{item.price_kzt}{'|острое' if item.spicy else ''}")
    return "\n".join(
        [
            "facts:",
            *_facts(menu, state),
            f"bot_asked: {', '.join(state.pending) or 'ничего'}",
            f"recent: {' / '.join(state.recent) or '-'}",
            "menu (id|name|price):",
            *rows,
        ]
    )


def _priced(menu: Menu, lines: list[ReplyLine]) -> str:
    rows = []
    for line in lines:
        price = f"{line.unit_price:,}".replace(",", " ")
        rows.append(f"{line.name}, {menu.get(line.item_id).restaurant}: *{price} ₸*")
    return "\n".join(rows)


def _buttons(lines: list[ReplyLine]) -> list[Button]:
    return [Button(id=line.name, title=line.name if len(line.name) <= 20 else line.name[:19] + "…") for line in lines]


def _unpriced(menu: Menu, said: str, listed: bool) -> str | None:
    """A dish price is the menu's line to write: drop the model's sentence, or the whole answer without a line."""
    prices = {str(item.price_kzt) for item in menu.items}
    kept: list[str] = []
    for part in re.split(r"(?<=[.!?\n])", said):
        if not any(number in prices for amount in _MONEY.findall(part) for number in _numbers(amount)):
            kept.append(part)
        elif not listed:
            return None
    return "".join(kept).strip()


def reply(
    menu: Menu, state: SessionState, now: datetime, lang: Lang, chat: Chat, buttons: list[Button], text: str = ""
) -> Reply | None:
    """None: the message is an order after all, or the answer cannot be trusted."""
    if chat.topic in ("order", "health"):
        return None
    if chat.topic == "off_topic":
        return Reply(kind="info", lang=lang, text=ONLY_FOOD[lang], data={"chat": True}, buttons=buttons)
    said = chat.reply.strip()
    if not _GREETS.match(text):
        said = _HELLO.sub("", said)  # the talk is already open
    elif said and not _HELLO.match(said):
        said = f"{'Сәлеметсіз бе' if lang == 'kk' else 'Привет'}! 👋 {said}"
    if state.pending:  # a "да" answers the bot's own question, never one of the model's
        said = re.sub(r"[^.!?\n]*\?", "", said).strip()
    spoken = _numbers(said) - _numbers("\n".join(_facts(menu, state)))
    if not said or any(len(n) >= 3 for n in spoken):  # dish prices come from the menu only
        return None
    known = {item.id for item in menu.items if planner.allowed(menu, item, state.slots)}
    lines = [menu.line(item_id, 1) for item_id in dict.fromkeys(chat.dishes) if item_id in known]
    shut = {place.name for place in menu.restaurants if not rules.open_now(place, now)}
    served = [line for line in lines if menu.get(line.item_id).restaurant not in shut]
    later = bool(lines) and not served  # everything named is closed: still shown, and said so
    lines = served or lines
    plain = _unpriced(menu, said, bool(lines))
    if plain is None:
        return None
    text = "\n\n".join(part for part in (plain, _priced(menu, lines)) if part)
    if later:
        closed = "Қазір жабық, ашылғанда дайындаймыз 🕒" if lang == "kk" else "Сейчас закрыто, приготовим к открытию 🕒"
        text = f"{text}\n\n{closed}"
    tap = _buttons(lines) if lines and state.pending[:1] in ([], ["upsell"]) else buttons
    if state.pending[:1] == ["fulfilment"]:
        titles = ("Жеткізу", "Өзім алып кетемін") if lang == "kk" else ("Доставка", "Самовывоз")
        tap = [Button(id=title, title=title) for title in titles]
    return Reply(kind="info", lang=lang, lines=lines, text=text, data={"chat": True}, buttons=tap)


def greeting(menu: Menu, state: SessionState, now: datetime, answer: Reply) -> None:
    """A hello comes with three dishes to tap, one restaurant each."""
    if state.cart or state.pending or state.stage != "collecting":
        return
    seen: set[str] = set()
    lines: list[ReplyLine] = []
    shut = {place.name for place in menu.restaurants if not rules.open_now(place, now)}
    if len(shut) == len(menu.restaurants):
        shut = set()  # at night the order is for later
    for item in menu.items:
        if (
            item.restaurant not in shut
            and item.group == "main"
            and item.restaurant not in seen
            and planner.allowed(menu, item, state.slots)
        ):
            seen.add(item.restaurant)
            lines.append(menu.line(item.id, 1))
        if len(lines) == 3:
            break
    hello = answer.text.split("\n\n")[0]
    offer = "Помогу выбрать и заказать. Например:" if answer.lang == "ru" else "Таңдауға көмектесемін. Мысалы:"
    answer.lines = lines
    answer.buttons = _buttons(lines)
    answer.text = f"{hello} {offer}\n\n{_priced(menu, lines)}"
