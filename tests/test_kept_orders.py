"""Orders spoiled or stopped in talks nobody had seen: what stays, a cancelled delivery, the agreed time, the choice."""

import asyncio
from typing import Any

import pytest

from app.domain import Intent
from app.engine import step
from app.nlu import NluContext, context, understand
from tests.helpers import NOW, Chat, menu


def cart(chat: Chat) -> dict[str, int]:
    return {line.item_id: line.qty for line in chat.state.cart}


ROLLS_AND_KEBAB = ("2 ролла цезарь темпура и 1 кебаб с фри", "самовывоз, в 17:00", "наличными")


@pytest.mark.parametrize(
    "text",
    [
        "стоп, кебаб уберите вообще, только роллы",
        "уберите кебаб, оставьте только роллы",
        "оставьте только роллы, кебаб уберите",
        "роллы оставьте, а кебаб уберите",
        "уберите всё, оставьте только роллы",
        "кебабты алып тастаңыз, тек ролл қалсын",
    ],
)
def test_what_the_guest_keeps_is_not_taken_out(text: str) -> None:
    chat = Chat()
    for said in ROLLS_AND_KEBAB:
        chat.say(said)
    chat.say(text)
    assert cart(chat) == {"MK108": 2}
    assert chat.state.pending == ["confirm"]


def test_two_dishes_named_together_still_go_together() -> None:
    chat = Chat()
    for said in ROLLS_AND_KEBAB:
        chat.say(said)
    chat.say("уберите кебаб и роллы")
    assert not chat.state.cart


@pytest.mark.parametrize(
    "text",
    ["доставку отмените, мы лучше сами подъедем", "курьера отмените, сам заберу", "доставка отменяется, приеду сам"],
)
def test_a_cancelled_delivery_is_a_pickup(text: str) -> None:
    chat = Chat()
    for said in ("донер из курицы", "1", "доставка"):
        chat.say(said)
    before = cart(chat)
    chat.say(text)
    assert cart(chat) == before
    assert chat.state.slots.fulfilment == "pickup"


@pytest.mark.parametrize("text", ["отмените заказ", "доставка долгая, отмените", "доставка не нужна, отмените всё"])
def test_a_cancelled_order_is_still_cancelled(text: str) -> None:
    chat = Chat()
    for said in ("донер из курицы", "1", "доставка"):
        chat.say(said)
    assert chat.say(text).kind == "cancelled"


class Says:
    """A model with one fixed reading."""

    def __init__(self, **said: Any) -> None:
        self.said = said

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        return Intent.model_validate(self.said)


def heard(chat: Chat, text: str, model: Says) -> Any:
    intent = asyncio.run(understand(text, context(menu(), chat.state), model))
    result = step(menu(), chat.state, intent, NOW)
    chat.state = result.state
    return result.reply


@pytest.mark.parametrize(
    "text",
    ["иа все верно, тек лук коп салып бериндерши", "да, всё верно, только лука побольше", "иә дұрыс, тек ыстық болсын"],
)
def test_a_wish_beside_a_yes_never_moves_the_agreed_time(text: str) -> None:
    chat = Chat()
    for said in ("шашлык из курицы 5 штук", "нет", "самовывоз, в 17:00", "наличными"):
        chat.say(said)
    heard(chat, text, Says(action="answer", time={"asap": True}, change=["address"]))
    assert chat.state.slots.time and chat.state.slots.time.at == "17:00"


@pytest.mark.parametrize("text", ["нет, давайте к шести", "лучше побыстрее", "жоқ, кешкі алтыда"])
def test_a_new_time_is_still_heard(text: str) -> None:
    chat = Chat()
    for said in ("шашлык из курицы 5 штук", "нет", "самовывоз, в 17:00", "наличными"):
        chat.say(said)
    heard(chat, text, Says(action="answer", time={"at": "18:00"}))
    time = chat.state.slots.time
    assert time and (time.asap or time.at == "18:00")


@pytest.mark.parametrize(
    ("first", "answer", "expected"),
    [
        ("сорпа 2", "Сорпа из конины", {"MK539": 2}),
        ("кеспе керек", "тауық кеспесі, Кеспе из курицы", {"MK544": 1}),
        ("кеспе керек", "Кеспе из курицы", {"MK544": 1}),
    ],
)
def test_the_name_of_a_dish_answers_the_choice_once(first: str, answer: str, expected: dict[str, int]) -> None:
    chat = Chat()
    chat.say(first)
    model = Says(action="add", dish_query="Кеспе из курицы" if "еспе" in answer else answer, quantity=1, additive=True)
    for _ in range(3):
        heard(chat, answer, model)
        if chat.state.pending != ["dish_choice"]:
            break
    assert cart(chat) == expected
    assert chat.state.pending != ["dish_choice"]


def test_one_more_dish_said_while_choosing_is_still_one_more() -> None:
    chat = Chat()
    chat.say("кеспе керек")
    chat.say("и ещё манты с тыквой")
    assert chat.state.pending == ["dish_choice"]
