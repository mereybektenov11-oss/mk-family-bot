"""Free talk about the food, beside the order.

The model words the answer and picks dishes by their ids. Names and prices always come from the menu, and such a
turn never changes the order.
"""

from __future__ import annotations

import re
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from app import planner
from app.domain import Button, Intent, Lang, Reply, ReplyLine, SessionState
from app.menu import Menu


class Chat(BaseModel):
    topic: Literal["talk", "order", "off_topic"]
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
    r"|есть ли|как(?:ой|ая|ие|ое)\b|чем\b|вкусн|сытн|популярн|қанша|бағасы|ұсын|қандай|не бар)",
    re.I,
)
# The engine answers these itself, from data that the model does not hold.
_OWN_ACTIONS = (
    "manipulation", "operator", "cancel", "remove", "restaurants", "halal", "identity", "thanks", "greet", "off_topic",
    "show_cart", "cheaper", "another",
)  # fmt: skip
# "сколько стоит донер?" orders nothing, "добавьте колу, сколько будет?" does.
_PRICE = re.compile(r"сколько стоит|сколько стоят|поч[её]м|\bцена\b|какая цена|қанша тұрады|бағасы", re.I)
_ORDERS = re.compile(r"добав|можно|давай|хочу|закаж|оформ|возьм|беру|қос|алайын|берің", re.I)
# Hours, addresses and delivery terms are facts of the engine.
_FACTS = re.compile(r"доставк|жеткізу|работа|открыт|закрыт|адрес|\bгде\b|до скольки|во сколько|қайда|қашан", re.I)
_HELLO = re.compile(r"^(?:здравствуйте|привет|добрый (?:день|вечер)|сәлеметсіз бе|сәлем)[!,.]\s*(?:👋\s*)?", re.I)
_OWN_INQUIRIES = ("wait", "my_order", "more", "privacy", "documents", "area", "branches", "portion", "composition")


def rude(text: str) -> bool:
    return bool(_RUDE.search(text))


def asks(text: str) -> bool:
    return bool(_ASKS.search(text))


# What a message says about the order besides its words: such a message is the engine's.
_DETAILS = {
    "allergies", "allergy_doubt", "not_allergic", "exclude", "vegetarian", "spicy", "remark", "address",
    "had_address", "parts", "house", "then", "payment", "time", "fulfilment", "zone", "people", "children",
    "budget_kzt", "change", "consent",
}  # fmt: skip


def detailed(intent: Intent) -> bool:
    return bool(_DETAILS & intent.model_dump(exclude_defaults=True, exclude=set()).keys()) or any(
        getattr(intent, name) for name in ("remark", "had_address", "parts", "house", "then", "not_allergic")
    )


def only_rude(text: str, intent: Intent) -> bool:
    """Swearing with nothing to do in it: "отмените, бля" or "у меня аллергия, сука" are still obeyed."""
    return (
        rude(text)
        and intent.action in ("unknown", "off_topic", "answer", "greet")
        and not (detailed(intent) or intent.dish_query or intent.yes_no)
    )


def wanted(text: str, intent: Intent, before: SessionState, after: SessionState) -> bool:
    """A question, or a message the engine could do nothing with."""
    if intent.action in _OWN_ACTIONS or intent.inquiry in _OWN_INQUIRIES or intent.numbered:
        return False
    if detailed(intent) or "allergy" in before.pending or {"zone", "address"} & set(before.pending):
        return False
    if intent.action == "info" and not intent.dish_query and _FACTS.search(text):
        return False
    if intent.action == "checkout":
        return False
    only_price = bool(_PRICE.search(text)) and not _ORDERS.search(text)
    if (before.cart, before.later) != (after.cart, after.later) and not only_price:
        return False  # the engine has done what was asked: its change is not undone by a free answer
    if asks(text):
        return True
    same = (before.cart, before.later, before.slots, before.options, before.stage) == (
        after.cart, after.later, after.slots, after.options, after.stage,
    )  # fmt: skip
    return same and intent.yes_no is None and intent.option is None


def context(menu: Menu, state: SessionState) -> str:
    rows = [
        f"{item.id}|{item.name}|{item.restaurant}|{item.group}|{item.price_kzt}{'|острое' if item.spicy else ''}"
        for item in menu.items
        if planner.allowed(menu, item, state.slots)
    ]
    cart = ", ".join(f"{menu.get(x.item_id).name} x{x.qty}" for x in state.cart) or "пусто"
    return "\n".join(
        [
            f"cart: {cart}",
            f"bot_asked: {', '.join(state.pending) or 'ничего'}",
            f"recent: {' / '.join(state.recent) or '-'}",
            "menu (id|name|restaurant|group|price):",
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


def reply(menu: Menu, state: SessionState, lang: Lang, chat: Chat, buttons: list[Button]) -> Reply | None:
    """None: the message is an order after all, or the answer cannot be trusted."""
    if chat.topic == "order":
        return None
    if chat.topic == "off_topic":
        return Reply(kind="info", lang=lang, text=ONLY_FOOD[lang], data={"chat": True}, buttons=buttons)
    said = _HELLO.sub("", chat.reply.strip())  # the talk is already open
    if state.pending:  # a "да" answers the bot's own question, never one of the model's
        said = re.sub(r"[^.!?\n]*\?", "", said).strip()
    if not said or re.search(r"\d{3}|\d\s\d{3}|₸|тенге|теңге", said):  # prices come from the menu only
        return None
    known = {item.id for item in menu.items if planner.allowed(menu, item, state.slots)}
    lines = [menu.line(item_id, 1) for item_id in dict.fromkeys(chat.dishes) if item_id in known]
    text = "\n\n".join(part for part in (said, _priced(menu, lines)) if part)
    tap = _buttons(lines) if lines and not state.cart else buttons
    return Reply(kind="info", lang=lang, lines=lines, text=text, data={"chat": True}, buttons=tap)


def greeting(menu: Menu, state: SessionState, answer: Reply) -> None:
    """A hello comes with three dishes to tap, one restaurant each."""
    if state.cart or state.pending or state.stage != "collecting":
        return
    seen: set[str] = set()
    lines: list[ReplyLine] = []
    for item in menu.items:
        if item.group == "main" and item.restaurant not in seen and planner.allowed(menu, item, state.slots):
            seen.add(item.restaurant)
            lines.append(menu.line(item.id, 1))
        if len(lines) == 3:
            break
    hello = answer.text.split("\n\n")[0]
    offer = "Помогу выбрать и заказать. Например:" if answer.lang == "ru" else "Таңдауға көмектесемін. Мысалы:"
    answer.lines = lines
    answer.buttons = _buttons(lines)
    answer.text = f"{hello} {offer}\n\n{_priced(menu, lines)}"
