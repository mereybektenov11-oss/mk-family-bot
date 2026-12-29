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


TAKSIM = ("3 дурума из говядины, 2 айрана и картофель фри в Taksim", "самовывоз, в 17:00", "нет аллергии", "наличными")
DURUM, AYRAN, FRIES = "MK017", "MK044", "MK039"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("айран уберите, только дурум и фри", {DURUM: 3, FRIES: 1}),
        ("оставьте только дурум и айран, фри уберите", {DURUM: 3, AYRAN: 2}),
        ("дурум и айран оставьте, фри уберите", {DURUM: 3, AYRAN: 2}),
        ("айран алып тастаңыз, тек дурум мен фри қалсын", {DURUM: 3, FRIES: 1}),
        ("уберите всё, оставьте только дурум и фри", {DURUM: 3, FRIES: 1}),
        ("уберите айран и фри, оставьте дурум", {DURUM: 3}),
        ("айран и фри уберите", {DURUM: 3}),
        ("уберите всё, оставьте только 2 дурума", {DURUM: 3, AYRAN: 2, FRIES: 1}),
    ],
)
def test_two_dishes_that_stay_both_stay(text: str, expected: dict[str, int]) -> None:
    """The last one is not plain (portions of what stays): nothing changes and the guest is asked again."""
    chat = Chat()
    for said in TAKSIM:
        chat.say(said)
    chat.say(text)
    assert cart(chat) == expected
    assert chat.state.pending == ["confirm"]


@pytest.mark.parametrize(
    "text",
    [
        "доставку отмените и заказ тоже",
        "заказ на доставку отмените",
        "доставку отмените, заказ не нужен",
        "доставка отменяется, мы уже поели",
        "доставка отмените всё",
        "доставку отмените, сами поедим дома",
        "доставку отмените, сами не приедем",
        "доставку отмените, гости не приедут",
        "доставку отмените, друзья приедут с едой",
        "доставку отмените, заедем в другое место",
        "доставку отмените, заберём в соседнем кафе",
        "доставку отмените, сам приеду к маме",
        "доставку отмените, самовывоз отмените",
        "доставку отмените, самовывоз, хотя отмените",
        "доставку отмените, заберу. хотя отмените",
        "доставку отмените, самовывоз, а лучше вообще отбой",
        "доставку отмените, самовывоз, ладно, забудьте",
        "доставку отмените, самовывоз, керек емес",
        "доставку отмените, заберу сына из школы",
    ],
)
def test_a_cancel_that_mentions_the_delivery_never_becomes_an_order(text: str) -> None:
    chat = Chat()
    for said in ("2 донера из курицы таксим", "самовывоз, в 17:00", "нет аллергии", "наличными"):
        chat.say(said)
    chat.say(text)
    assert chat.say("да").kind != "confirmed"


@pytest.mark.parametrize("text", ["доставка отменена?", "курьер отменил?", "если доставка отменится, деньги вернете?"])
def test_a_question_about_the_delivery_changes_nothing(text: str) -> None:
    chat = Chat()
    for said in ("донер из курицы", "1", "доставка"):
        chat.say(said)
    chat.say(text)
    assert chat.state.slots.fulfilment == "delivery"


@pytest.mark.parametrize("text", ["позднее", "к полудню", "кейінірек", "после работы", "к чтырем"])
def test_a_time_only_the_model_understands_is_taken(text: str) -> None:
    chat = Chat()
    for said in ("шашлык из курицы 5 штук", "нет", "самовывоз, в 17:00", "наличными"):
        chat.say(said)
    heard(chat, text, Says(action="answer", time={"at": "18:30"}))
    assert chat.state.slots.time and chat.state.slots.time.at == "18:30"


@pytest.mark.parametrize(
    ("text", "portions"),
    [("Шашлык из курицы только один", 1), ("из курицы, но один", 1), ("шашлык из курицы", 2)],
)
def test_one_said_at_the_choice_replaces_the_number_before(text: str, portions: int) -> None:
    chat = Chat()
    chat.say("2 шашлыка")
    heard(chat, text, Says(action="add", dish_query="шашлык из курицы", quantity=1))
    assert cart(chat) == {"MK319": portions}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("уберите, пожалуйста, только айран, аллергия на орехи", {DURUM: 3, FRIES: 1}),
        ("уберите, пожалуйста, только айран", {DURUM: 3, FRIES: 1}),
    ],
)
def test_a_plain_removal_is_done(text: str, expected: dict[str, int]) -> None:
    chat = Chat()
    for said in TAKSIM:
        chat.say(said)
    chat.say(text)
    assert cart(chat) == expected


@pytest.mark.parametrize(
    ("text", "goes", "expected"),
    [
        ("уберите всё, оставьте только дурум и фри", ["айран"], {DURUM: 3, FRIES: 1}),
        ("уберите всё, оставьте только дурум", ["Айран", "Картофель фри"], {DURUM: 3}),
        ("оставьте только дурум", ["Айран", "Картофель фри"], {DURUM: 3}),
        ("остальное уберите, оставьте только фри", ["дурум", "айран"], {FRIES: 1}),
        ("бәрін алып тастаңыз, тек дурум қалсын", ["Айран", "Картофель фри"], {DURUM: 3}),
    ],
)
def test_the_model_does_not_turn_what_stays_into_what_goes(
    text: str, goes: list[str], expected: dict[str, int]
) -> None:
    chat = Chat()
    for said in TAKSIM:
        chat.say(said)
    model = Says(action="remove", dish_query=goes[0], quantity=2, also=[{"query": dish} for dish in goes[1:]])
    heard(chat, text, model)
    assert cart(chat) == expected


@pytest.mark.parametrize("model", [None, Says(action="add", dish_query="наггетсы"), Says(action="answer")])
@pytest.mark.parametrize("text", ["оставьте только наггетсы", "уберите всё, оставьте только наггетсы"])
def test_a_dish_to_keep_that_is_not_in_the_order_changes_nothing(text: str, model: Says | None) -> None:
    chat = Chat()
    for said in TAKSIM:
        chat.say(said)
    if model:
        heard(chat, text, model)
    else:
        chat.say(text)
    assert cart(chat) == {DURUM: 3, AYRAN: 2, FRIES: 1}
    assert chat.say("да").kind != "confirmed"


@pytest.mark.parametrize(
    "text",
    [
        "Пицца «Маргарита» и ещё 2 пиццы",
        "пицца маргарита и ещё одну пиццу другую",
        "одну Пицца «Маргарита» и ещё две пиццы",
    ],
)
def test_one_more_dish_of_the_kind_is_still_asked_about(text: str) -> None:
    chat = Chat()
    for said in ("донер из курицы таксим", "пицца", text):
        chat.say(said)
    assert chat.state.pending == ["dish_choice"], cart(chat)


def test_an_accepted_order_is_not_started_again() -> None:
    chat = Chat()
    for said in (*ROLLS_AND_KEBAB, "да"):
        chat.say(said)
    chat.say("уберите всё, оставьте кебаб с фри")
    for said in ("самовывоз, в 17:00", "наличными", "да"):
        chat.say(said)
    assert len(chat.state.placed) == 1
