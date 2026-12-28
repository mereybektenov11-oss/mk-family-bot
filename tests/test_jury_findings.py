"""Defects found by an independent review: a lost dish, address part or quantity, and questions not answered."""

import pytest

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
