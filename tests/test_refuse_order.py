"""A guest who refuses the whole order is not asked "delivery or pickup?" again."""

from collections.abc import Callable

import pytest

from tests.helpers import Chat


def at_upsell() -> Chat:
    chat = Chat()
    chat.say("донер из курицы")
    assert chat.state.pending == ["upsell"]
    return chat


def at_fulfilment() -> Chat:
    chat = at_upsell()
    chat.say("нет")
    assert chat.state.pending == ["fulfilment"]
    return chat


@pytest.mark.parametrize(
    "said",
    ["отказываюсь", "нет, отказываюсь", "я отказываюсь от заказа", "не нужно заказ", "мне не надо этот заказ"],
)
@pytest.mark.parametrize("start", [at_upsell, at_fulfilment])
def test_plain_refusal_cancels(start: Callable[[], Chat], said: str) -> None:
    chat = start()
    assert chat.say(said).kind == "cancelled"
    assert not chat.state.cart


@pytest.mark.parametrize("said", ["нет", "не надо", "не хочу"])
def test_no_to_delivery_question_asks_about_cancelling(said: str) -> None:
    chat = at_fulfilment()
    reply = chat.say(said)
    assert "Отменить заказ?" in reply.text
    assert "самовывоз" not in reply.text
    assert [b.id for b in reply.buttons] == ["да", "нет"]
    assert chat.state.pending == ["cancel_order"] and chat.state.cart


def test_yes_cancels() -> None:
    chat = at_fulfilment()
    chat.say("нет")
    assert chat.say("да").kind == "cancelled"
    assert not chat.state.cart


def test_no_keeps_the_order_and_asks_again() -> None:
    chat = at_fulfilment()
    chat.say("нет")
    reply = chat.say("нет")
    assert chat.state.cart and chat.state.pending == ["fulfilment"]
    assert "самовывоз" in reply.text


def test_answer_instead_of_yes_or_no_goes_on() -> None:
    chat = at_fulfilment()
    chat.say("нет")
    chat.say("самовывоз")
    assert chat.state.slots.fulfilment == "pickup" and chat.state.cart


def test_kazakh_question() -> None:
    chat = Chat()
    chat.say("донер из курицы керек")
    chat.say("жоқ")
    assert chat.state.pending == ["fulfilment"]
    assert "Тапсырысты болдырмайын ба?" in chat.say("жоқ").text


def asked_to_cancel() -> Chat:
    chat = at_fulfilment()
    chat.say("нет")
    assert chat.state.pending == ["cancel_order"]
    return chat


@pytest.mark.parametrize(
    "said",
    [
        "оформляй", "да, оформляйте", "оформляйте заказ", "подтверждаю", "да, всё верно", "растаймын",
        "не отменяйте", "не надо отменять", "нет, оставь", "оставьте заказ", "қалдыр",
    ],
)
def test_confirmation_or_keep_words_never_cancel(said: str) -> None:
    chat = asked_to_cancel()
    assert chat.say(said).kind != "cancelled"
    assert chat.state.cart and chat.state.pending == ["fulfilment"]


@pytest.mark.parametrize("said", ["да", "ага", "конечно", "иә", "да, отменяйте", "болдырмаңыз"])
def test_direct_yes_cancels(said: str) -> None:
    assert asked_to_cancel().say(said).kind == "cancelled"


@pytest.mark.parametrize(
    "said", ["нет, это всё", "нет, всё", "нет, хватит", "больше ничего", "нет, больше ничего не надо", "жоқ, болды"]
)
def test_nothing_more_is_not_a_refusal(said: str) -> None:
    chat = at_fulfilment()
    chat.say(said)
    assert chat.state.cart and chat.state.pending == ["fulfilment"]


@pytest.mark.parametrize("said", ["ок", "хорошо", "давай", "угу", "ладно"])
def test_unclear_agreement_asks_again(said: str) -> None:
    chat = asked_to_cancel()
    assert "Отменить заказ?" in chat.say(said).text
    assert chat.state.cart and chat.state.pending == ["cancel_order"]


def test_rest_of_the_answer_is_kept() -> None:
    chat = asked_to_cancel()
    chat.say("нет, к 19:00 картой")
    assert chat.state.slots.time and chat.state.slots.payment == "card"
