"""A question at the confirmation step or after the order gets an answer; the quote and its time do not move."""

import asyncio
from datetime import timedelta

import pytest

from app.domain import Intent
from app.nlu import NluContext, understand
from app.nlu.gemini import decode
from tests.helpers import NOW, Chat, cart_chat, menu

ADDRESS = "ул. Тестовая, 1"
SPICE_NOTES = {"spicy_dish", "spicy_warning", "spicy_unmarked"}
LATER = NOW + timedelta(minutes=5)


def quoted() -> Chat:
    chat = cart_chat(
        ("MK009", 1), fulfilment="delivery", zone="city", address=ADDRESS, payment="cash", time={"asap": True}
    )
    assert chat.say("дальше").kind == "quote"
    return chat


def confirmed() -> Chat:
    chat = quoted()
    assert chat.say("да").kind == "confirmed"
    return chat


@pytest.mark.parametrize(
    "text",
    [
        "а когда привезут?",
        "а приборы положите?",
        "позвоните за 10 минут",
        "погода сегодня?",
        "ну что там",
        "а какая сумма?",
        "сколько стоит доставка?",
        "а пораньше можно?",
        "вы кто?",
        "что я заказал?",
        "кашан жеткизесиздер?",
        "жду",
    ],
)
def test_message_at_confirmation_keeps_the_quote_and_its_time(text: str) -> None:
    chat = quoted()
    first = chat.state.quote
    reply = chat.say(text, LATER)
    assert chat.state.quote and first and chat.state.quote.slot == first.slot, reply.text
    assert chat.state.pending == ["confirm"] and not chat.orders
    assert chat.say("да", LATER).kind == "confirmed"
    assert chat.orders[0].slot == first.slot


@pytest.mark.parametrize("text", ["а приборы положите?", "ну что там", "жду", "абырвалг"])
def test_receipt_is_not_repeated_while_waiting(text: str) -> None:
    chat = quoted()
    reply = chat.say(text, LATER)
    assert "Донер из курицы" not in reply.text, reply.text


@pytest.mark.parametrize("text", ["окей", "конечно", "ага"])
def test_short_agreement_confirms(text: str) -> None:
    assert quoted().say(text).kind == "confirmed"


def test_added_drink_keeps_the_promised_time() -> None:
    chat = quoted()
    first = chat.state.quote
    reply = chat.say("добавь айран", LATER)
    assert reply.kind == "quote" and first and reply.quote and reply.quote.id != first.id
    assert reply.quote.slot.at == first.slot.at


def test_expired_quote_says_why_the_time_moved() -> None:
    chat = quoted()
    first = chat.state.quote
    reply = chat.say("да", NOW + timedelta(minutes=20))
    assert reply.kind == "quote" and first and reply.quote and reply.quote.slot.at > first.slot.at
    assert reply.data.get("expired") and not chat.orders


@pytest.mark.parametrize(
    "text",
    [
        "что я заказал?",
        "какой номер моего заказа?",
        "где мой заказ?",
        "сколько с меня?",
        "что в заказе",
        "менин тапсырысым кайда?",
        "а какой у меня адрес?",
    ],
)
def test_question_about_the_accepted_order(text: str) -> None:
    chat = confirmed()
    order = chat.orders[0]
    reply = chat.say(text, LATER)
    assert reply.kind == "info", reply.text
    assert reply.lines == order.lines and reply.total == order.total
    assert reply.slots[0].at == order.slot.at and order.slot.at.strftime("%H:%M") in reply.text
    assert len(chat.orders) == 1


@pytest.mark.parametrize("text", ["а когда привезут?", "через сколько будет?", "сколько ждать?", "кашан келеди?"])
def test_when_will_the_accepted_order_come(text: str) -> None:
    chat = confirmed()
    reply = chat.say(text, LATER)
    assert reply.slots[0].at == chat.orders[0].slot.at, reply.text
    assert "hours" not in reply.data


@pytest.mark.parametrize("text", ["можно поменять адрес?", "уберите донер", "перенесите на 19:00", "оплачу картой"])
def test_change_after_confirmation_goes_to_the_operator(text: str) -> None:
    chat = confirmed()
    reply = chat.say(text, LATER)
    assert reply.kind == "operator", reply.text
    assert chat.state.stage == "handed_off" and len(chat.orders) == 1


def test_unclear_message_after_confirmation_is_not_a_dead_end() -> None:
    chat = confirmed()
    reply = chat.say("абырвалг", LATER)
    assert reply.kind == "already_confirmed", reply.text


def test_price_after_confirmation_is_answered_and_the_order_is_remembered() -> None:
    chat = confirmed()
    reply = chat.say("сколько стоит плов?", LATER)
    assert reply.options and "₸" in reply.text, reply.text
    again = chat.say("где мой заказ?", LATER)
    assert again.lines == chat.orders[0].lines, again.text


def test_a_new_order_after_confirmation_is_called_new() -> None:
    chat = confirmed()
    reply = chat.say("добавьте колу", LATER)
    assert reply.data.get("after_order"), reply.text
    cancel = chat.say("отмените заказ", LATER)
    assert cancel.kind == "operator" and cancel.data.get("cancel_operator"), cancel.text


@pytest.mark.parametrize(
    "text",
    [
        "как можно оплатить?",
        "принимаете халык?",
        "можно оплатить при получении?",
        "толем калай?",
    ],
)
def test_payment_question(text: str) -> None:
    reply = Chat().say(text)
    assert reply.kind == "info" and reply.data.get("payment"), reply.text
    assert "Kaspi" in reply.text


@pytest.mark.parametrize(
    "text", ["сколько стоит доставка?", "доставка платная?", "минимальная сумма?", "жеткизу канша турады?"]
)
def test_delivery_question_gets_terms_not_opening_hours(text: str) -> None:
    reply = Chat().say(text)
    assert reply.data.get("terms") and not reply.data.get("hours"), reply.text


@pytest.mark.parametrize(
    "text",
    ["какой у вас телефон?", "есть парковка?", "сколько калорий?", "можно забронировать столик?", "есть wifi?"],
)
def test_question_without_data_is_answered_honestly(text: str) -> None:
    reply = Chat().say(text)
    assert reply.kind == "info" and reply.data.get("unlisted"), reply.text
    assert "оператор" in reply.text


@pytest.mark.parametrize(
    "text", ["покажите меню Sarqyt", "какое меню в Sarqyt?", "меню Sarqyt", "Sarqyt мазир кандай?"]
)
def test_menu_of_a_restaurant(text: str) -> None:
    reply = Chat().say(text)
    sections = {item.category for item in menu().of("Sarqyt")}
    assert reply.data.get("menu") and all(section in reply.text for section in sections), reply.text


@pytest.mark.parametrize(
    "text", ["что из напитков есть в Wok Point?", "какие напитки в Wok Point?", "напитки в Wok Point есть?"]
)
def test_drinks_of_a_restaurant(text: str) -> None:
    reply = Chat().say(text)
    assert reply.options, reply.text
    assert {line.group for option in reply.options for line in option.lines} == {"drink"}
    assert {option.restaurant for option in reply.options} == {"Wok Point"}


@pytest.mark.parametrize("text", ["а сомян это что?", "что такое воккер?", "манты у вас с чем?"])
def test_what_is_this_dish(text: str) -> None:
    reply = Chat().say(text)
    assert reply.kind == "info" and reply.data.get("texts"), reply.text


@pytest.mark.parametrize("text", ["заказ не привезли", "курьер опаздывает", "привезли холодное"])
def test_complaint_goes_to_the_operator(text: str) -> None:
    assert confirmed().say(text, LATER).kind == "operator"


def test_no_order_to_ask_about() -> None:
    reply = Chat().say("где мой заказ?")
    assert reply.kind == "info" and reply.data.get("no_order"), reply.text


class Model:
    """A model that always answers with the same intent."""

    def __init__(self, intent: Intent) -> None:
        self.intent = intent

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        return self.intent


def read(text: str, answer: Intent) -> Intent:
    return asyncio.run(understand(text, NluContext(), Model(answer)))


@pytest.mark.parametrize("text", ["чем вам можно заплатить", "у вас терминал имеется?"])
def test_model_reads_a_question_the_rules_missed(text: str) -> None:
    intent = read(text, Intent(action="info", inquiry="payment"))
    assert (intent.action, intent.inquiry) == ("info", "payment")


@pytest.mark.parametrize("text", ["хочу плов", "нас двое, хотим плов"])
def test_model_question_never_swallows_an_order(text: str) -> None:
    intent = read(text, Intent(action="info", inquiry="unlisted"))
    assert intent.inquiry is None and intent.dish_query


def test_model_answer_may_name_a_question() -> None:
    part = {"text": '{"action": "info", "inquiry": "eta"}'}
    data = {"candidates": [{"finishReason": "STOP", "content": {"parts": [part]}}]}
    assert decode(data).inquiry == "eta"


def with_doner() -> Chat:
    chat = Chat()
    chat.say("донер из курицы")
    chat.say("нет")
    return chat


@pytest.mark.parametrize("text", ["а это острое?", "он острый?", "а острое там есть?", "бұл ащы ма?"])
def test_question_about_heat_is_answered(text: str) -> None:
    chat = with_doner()
    reply = chat.say(text)
    assert reply.kind == "info"
    assert {note.code for note in reply.notes} & SPICE_NOTES and "Донер из курицы" in reply.text
    assert chat.state.slots.spicy is None  # a question is not a wish for hot food
    assert len(chat.state.cart) == 1


def test_heat_of_a_named_dish() -> None:
    reply = Chat().say("а том ям острый?")
    assert reply.kind == "info" and "spicy_dish" in {note.code for note in reply.notes}


def test_heat_question_keeps_the_quote() -> None:
    chat = quoted()
    quote = chat.state.quote
    assert chat.say("а острое там есть?").kind == "info"
    assert chat.state.quote == quote


def test_wish_for_hot_food_is_not_a_question() -> None:
    reply = Chat().say("а есть что-нибудь острое?")
    assert reply.kind != "info" and "composition" not in reply.data


@pytest.mark.parametrize("text", ["есть ли у вас фуа-гра?", "а фуа-гра у вас есть?"])
def test_unknown_thing_is_not_answered_with_addresses(text: str) -> None:
    reply = Chat().say(text)
    assert "hours" not in reply.data
    assert reply.data["unlisted"] and "оператор" in reply.text


@pytest.mark.parametrize("text", ["хочу суши с омаром", "есть суши с угрём?"])
def test_nonexistent_sushi_is_said_to_be_absent(text: str) -> None:
    assert Chat().say(text).kind == "not_found"


@pytest.mark.parametrize(
    "text", ["нас пятеро, хотим бешбармак, бюджет 1000 тенге", "хочу донер из курицы, бюджет 500 тенге"]
)
def test_impossible_budget_is_said_and_nothing_is_added(text: str) -> None:
    chat = Chat()
    reply = chat.say(text)
    assert not chat.state.cart and reply.kind in ("dish_choice", "over_budget"), reply.text
    if reply.kind == "dish_choice":  # the shortfall is said before the choice, and choosing asks once more
        assert "не хватит" in reply.text
        assert chat.say("первый").kind == "over_budget" and not chat.state.cart
    chat.say("да")
    assert chat.state.cart


def test_dishes_within_the_budget_come_first() -> None:
    reply = Chat().say("хочу мясо, бюджет 5000 тенге")
    assert reply.options[0].total <= 5000


@pytest.mark.parametrize("text", ["қашан әкелесіз?", "позвоните мне", "сколько человек наестся бешбармаком?"])
def test_more_questions_are_understood(text: str) -> None:
    reply = confirmed().say(text)
    assert reply.kind in ("info", "operator")


def test_delivery_to_a_named_place_is_answered() -> None:
    reply = Chat().say("а вы доставляете в Нур-Сити?")
    assert reply.data["terms"] and reply.kind == "info"


def test_question_about_a_dish_after_the_order_starts_nothing() -> None:
    chat = confirmed()
    reply = chat.say("а из чего донер из курицы?")
    assert reply.kind == "info" and "after_order" not in reply.data
    assert chat.state.stage == "handed_off"


@pytest.mark.parametrize("text", ["сколько грамм плов?", "сколько человек наестся бешбармаком?"])
def test_weight_question_does_not_ask_for_a_dish_it_has(text: str) -> None:
    reply = Chat().say(text)
    assert reply.options or reply.lines
    assert "Назовите блюдо" not in reply.text


def test_heat_answer_does_not_look_like_a_changed_order() -> None:
    chat = quoted()
    chat.state.cart[0].qty = 2
    reply = chat.say("а острое там есть?")
    assert "1 ×" not in reply.text


@pytest.mark.parametrize(
    "said",
    [
        "а позвоните за 10 минут?",
        "а можете позвонить за 15 минут?",
        "можно позвонить за 10 минут до доставки?",
        "10 минут бұрын қоңырау шалыңыз",
        "10 минут бұрын хабарласасыз ба?",
        "а приборы положите?",
        "а салфетки положите?",
    ],
)
def test_a_request_put_as_a_question_reaches_the_staff_and_keeps_the_time(said: str) -> None:
    chat = quoted()
    first = chat.state.quote
    reply = chat.say(said, LATER)
    assert reply.kind != "fallback", reply.text
    assert chat.state.quote and first and chat.state.quote.slot == first.slot, reply.text
    assert any(note.startswith("Просьба гостя") for note in chat.state.operator_notes), reply.text
    assert chat.state.pending == ["confirm"] and not chat.orders


@pytest.mark.parametrize("said", ["а привезите через 40 минут?", "а через 2 часа можно?"])
def test_a_new_time_put_as_a_question_is_still_a_time(said: str) -> None:
    chat = quoted()
    chat.say(said, LATER)
    assert not any(note.startswith("Просьба гостя") for note in chat.state.operator_notes)
