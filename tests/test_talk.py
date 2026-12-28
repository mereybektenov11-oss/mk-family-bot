"""Questions about the guest's own order, and "wait a moment": neither changes the state."""

import asyncio

import pytest

from app import engine, nlu
from app.domain import Reply
from tests.helpers import NOW, Chat, cart_chat, check_reply, menu

DONER = next(i.id for i in menu().items if "донер" in i.name.lower())


def ask(chat: Chat, text: str) -> Reply:
    intent = asyncio.run(nlu.understand(text, nlu.context(menu(), chat.state), None))
    result = engine.step(menu(), chat.state, intent, NOW)
    chat.state = result.state
    assert result.order is None
    check_reply(result.reply, chat.state)
    return result.reply


def confirmed() -> Chat:
    chat = cart_chat((DONER, 1), fulfilment="pickup", payment="card", time={"asap": True})
    chat.say("оформляем")
    chat.say("да")
    assert chat.state.stage == "handed_off"
    chat.state.last_order_number = 1001
    return chat


@pytest.mark.parametrize(
    "text",
    [
        "с какого заведения заказан донер?",
        "из какого ресторана донер",
        "что я заказал?",
        "что у меня в заказе?",
        "сколько стоит мой заказ?",
        "где забрать?",
        "где забрать заказ",
        "когда будет готово?",
        "менің тапсырысым қандай?",
    ],
)
def test_question_about_a_confirmed_order_is_answered_from_it(text: str) -> None:
    chat = confirmed()
    before = chat.state.model_dump()
    reply = ask(chat, text)
    assert chat.state.quote is not None
    assert chat.state.quote.restaurant in reply.text
    assert menu().get(DONER).name in reply.text
    assert "1001" in reply.text
    assert chat.state.model_dump() | {"lang": "ru"} == before


def test_question_about_the_cart_before_confirmation() -> None:
    chat = cart_chat((DONER, 2))
    before = chat.state.model_dump()
    reply = ask(chat, "с какого заведения донер?")
    assert menu().get(DONER).restaurant in reply.text
    assert reply.total == 2 * menu().get(DONER).price_kzt
    assert chat.state.model_dump() | {"lang": "ru"} == before


@pytest.mark.parametrize(
    "text", ["сейчас скажу", "Щас скажу", "подожди", "минутку", "секунду", "дай подумать", "қазір айтамын"]
)
def test_wait_is_acknowledged_and_nothing_changes(text: str) -> None:
    chat = cart_chat((DONER, 1))
    chat.state.pending = ["fulfilment"]
    before = chat.state.model_dump()
    reply = ask(chat, text)
    assert reply.kind == "info" and reply.data["wait"]
    assert chat.state.model_dump() | {"lang": "ru"} == before


@pytest.mark.parametrize(
    "text",
    [
        "хочу донер",
        "самовывоз сейчас картой",
        "сейчас скажу адрес: ул. Примерная 5",
        "сколько стоит донер?",
        "что у вас есть?",
    ],
)
def test_other_phrases_are_not_taken(text: str) -> None:
    intent = asyncio.run(nlu.understand(text, nlu.context(menu(), confirmed().state), None))
    assert intent.inquiry not in ("wait", "my_order")


def test_without_an_order_the_question_is_read_as_before() -> None:
    chat = Chat()
    intent = asyncio.run(nlu.understand("из какого ресторана донер", nlu.context(menu(), chat.state), None))
    assert intent.inquiry != "my_order"
