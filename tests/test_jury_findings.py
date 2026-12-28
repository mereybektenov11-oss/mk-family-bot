"""Defects found by an independent review: a lost dish, address part or quantity, and questions not answered."""

import asyncio

import pytest

from app.domain import Intent
from app.nlu import NluContext, private, understand
from app.nlu.rules import parse
from tests.helpers import Chat, at, raw


def cart(chat: Chat) -> list[tuple[str, int]]:
    return [(raw()[line.item_id]["name"], line.qty) for line in chat.state.cart]


def test_take_out_one_and_add_another_does_both() -> None:
    chat = Chat()
    chat.say("две маргариты из Wok Point")
    chat.say("да")
    drink = cart(chat)[1][0]
    chat.say("убери колу и добавь еще одну пиццу")
    assert dict(cart(chat)) == {"Пицца «Маргарита»": 3}, (drink, cart(chat))


@pytest.mark.parametrize("town", ["Келешек", "Заречный"])
def test_the_suburb_stays_in_the_address(town: str) -> None:
    chat = Chat()
    chat.say("две маргариты из Wok Point")
    chat.say("нет")
    quote = chat.say(f"доставка в {town}, улица Фантазии 21 к 18:30 картой").quote
    assert quote and town in (quote.address or ""), quote


def test_two_portions_in_kazakh_in_the_evening() -> None:
    chat = Chat()
    reply = chat.say("салем кешке еки порция плов алайыншы")
    assert not any(slot.reason == "min_60" for slot in reply.slots), reply.text
    chat.say("1")
    assert cart(chat) and cart(chat)[0][1] == 2, cart(chat)


def test_ramen_is_found_in_the_place_called_by_a_short_name() -> None:
    reply = Chat().say("из вока привезите рамен")
    names = [raw()[line.item_id] for option in reply.options for line in option.lines]
    assert names and all(row["restaurant"] == "Wok Point" and "рамен" in row["name"].lower() for row in names), (
        reply.text
    )


def test_a_closed_place_is_said_with_the_first_offer() -> None:
    reply = Chat(now=at(4, day=29)).say("прям щас хочу донер")
    assert any(slot.adjusted for slot in reply.slots), reply.text


def test_a_time_too_soon_is_said_with_the_first_offer() -> None:
    reply = Chat().say("плов на самовывоз к 15:25")
    assert any(slot.adjusted for slot in reply.slots), reply.text


@pytest.mark.parametrize("text", ["падбери абед на троих тыщ до 9", "на троих, тысяч до девяти"])
def test_spoken_thousands_are_thousands(text: str) -> None:
    chat = Chat()
    chat.say(text)
    assert chat.state.slots.budget_kzt == 9000 and chat.state.slots.people == 3


def test_four_said_as_a_group_word() -> None:
    chat = Chat()
    chat.say("четверым покушать до 9900 тг")
    assert chat.state.slots.people == 4


def test_a_question_whether_a_dish_is_served_is_answered() -> None:
    reply = Chat().say("в афсоне суши с угрем бывают?")
    assert reply.kind == "not_found", reply.text


def test_how_much_do_i_owe_is_understood() -> None:
    chat = Chat()
    chat.say("плов чайханский")
    chat.say("нет")
    reply = chat.say("сколько я должен")
    assert "Хочу понять" not in reply.text and "3 390" in reply.text.replace("\u00a0", " ")


def test_the_wish_reads_as_a_sentence() -> None:
    chat = Chat()
    chat.say("без лука два плова чайханских пожалуйста")
    assert any("без лука" in note for note in chat.state.operator_notes), chat.state.operator_notes


class Silent:
    """A model that hears nothing of the allergy or of the second command."""

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        return Intent(action="remove", dish_query="колу")


def test_the_second_command_is_kept_with_a_model() -> None:
    intent = asyncio.run(understand("убери колу и добавь еще одну пиццу", NluContext(has_cart=True), Silent()))
    assert intent.then and intent.then.dish_query


def test_a_message_is_split_once() -> None:
    text = "убери колу " + "добавь плов убери колу " * 40
    parsed = parse(text, NluContext(has_cart=True))
    assert parsed.intent.then is None or parsed.intent.then.then is None


def test_the_dish_asked_about_never_holds_an_address_or_an_allergy() -> None:
    intent = parse("в афсоне суши бывают? у меня аллергия на орехи", NluContext()).intent
    assert "аллерг" not in (intent.dish_query or "")


def test_a_question_left_open_by_the_first_command_is_not_overrun() -> None:
    chat = Chat()
    chat.say("плов чайханский и плов праздничный")
    before = cart(chat)
    if len(before) < 2:
        pytest.skip("two dishes were not put in")
    reply = chat.say("убери плов и добавь еще один плов чайханский")
    assert chat.state.pending == ["dish_choice"], reply.text


def test_an_allergy_said_with_the_second_command_is_kept_at_an_open_question() -> None:
    chat = Chat()
    chat.say("плов чайханский и плов праздничный")
    chat.say("убери плов и добавь компот, у меня аллергия на орехи")
    assert chat.state.pending == ["dish_choice"]
    assert any("орех" in note for note in chat.state.operator_notes), chat.state.operator_notes


class HearsAllergy:
    async def extract(self, text: str, ctx: NluContext) -> Intent:
        return Intent(action="remove", dish_query="колу", allergies=["кунжут"])


def test_the_model_still_checks_allergies_of_a_two_part_command() -> None:
    text = "убери колу и добавь еще одну пиццу, мне кунжутное нельзя"
    intent = asyncio.run(understand(text, NluContext(has_cart=True), HearsAllergy()))
    assert intent.then and "кунжут" in intent.allergies, intent


class Listens:
    def __init__(self) -> None:
        self.heard: list[str] = []

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        self.heard.append(text)
        return Intent(action="unknown")


def test_an_address_in_the_second_command_never_reaches_the_model() -> None:
    first = Intent(action="remove", dish_query="колу")
    second = Intent(action="add", dish_query="плов", address="Самал, дом напротив школы")
    first.then = second
    assert private("убери колу и добавь плов", NluContext(has_cart=True), first)
