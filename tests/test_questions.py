"""A guest's question is answered and never changes the order."""

import asyncio
import time

import pytest

from app import engine, nlu
from app.domain import Reply
from tests.helpers import NOW, Chat, cart_chat, check_reply, menu

PLOV = next(i for i in menu().items if i.name == "Плов")


def ask(chat: Chat, text: str) -> Reply:
    intent = asyncio.run(nlu.understand(text, nlu.context(menu(), chat.state), None))
    result = engine.step(menu(), chat.state, intent, NOW)
    chat.state = result.state
    assert result.order is None
    check_reply(result.reply, chat.state)
    return result.reply


def cart() -> Chat:
    return cart_chat((PLOV.id, 1))


@pytest.mark.parametrize("text", ["а он острый?", "это острое?", "а плов острый?", "он не острый?", "ол ащы ма?"])
def test_a_question_about_spice_is_answered_and_sets_no_wish(text: str) -> None:
    chat = cart()
    reply = ask(chat, text)
    assert chat.state.slots.spicy in (None, "unknown")
    assert reply.kind == "info"
    assert "остр" in reply.text.lower() or "ащы" in reply.text.lower()
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [(PLOV.id, 1)]


def test_a_wish_for_spicy_food_is_still_a_wish() -> None:
    chat = Chat()
    chat.say("хочу что-нибудь острое на двоих")
    assert chat.state.slots.spicy == "yes"


@pytest.mark.parametrize("text", ["что такое айран?", "а что такое плов"])
def test_what_is_a_dish_does_not_add_it(text: str) -> None:
    chat = cart()
    reply = ask(chat, text)
    assert reply.kind == "info"
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [(PLOV.id, 1)]


@pytest.mark.parametrize("text", ["а что в него входит?", "что входит в плов?"])
def test_what_goes_into_a_dish_gives_its_composition(text: str) -> None:
    reply = ask(cart(), text)
    assert " ".join((PLOV.composition or PLOV.description).split())[:20] in reply.text


def test_weight_question_about_a_dish_on_the_screen_does_not_ask_to_name_it() -> None:
    reply = ask(cart(), "а сколько весит?")
    assert "Назовите блюдо" not in reply.text
    assert "400" in reply.text


def test_delivery_price_question_does_not_list_every_restaurant() -> None:
    reply = ask(Chat(), "а доставка сколько стоит?")
    assert "Бесплатно по городу" in reply.text
    assert not any(branch.address in reply.text for r in menu().restaurants for branch in r.branches)


@pytest.mark.parametrize("text", ["а какие у вас блюда есть?", "что есть в меню?", "а меню есть?"])
def test_asking_what_there_is_shows_the_places(text: str) -> None:
    reply = ask(Chat(), text)
    assert all(r.name in reply.text for r in menu().restaurants)


@pytest.mark.parametrize("text", ["кто президент Казахстана", "ты умный?"])
def test_an_unrelated_first_message_is_declined_politely(text: str) -> None:
    chat = Chat()
    reply = ask(chat, text)
    assert "MK Family" in reply.text
    assert not chat.state.cart


@pytest.mark.parametrize(
    "text",
    [
        "плов 2 штуки, он острый?",
        "дайте еще два плова, он не острый?",
        "он не острый? тогда добавьте два",
        "что такое айран и дайте два плова",
        "екі палау беріңізші, ащы ма?",
    ],
)
def test_an_order_said_with_a_question_is_still_an_order(text: str) -> None:
    chat = cart()
    chat.say(text)
    assert any(line.item_id == PLOV.id and line.qty > 1 for line in chat.state.cart)


@pytest.mark.parametrize(
    "text",
    [
        "что в меню на двоих до 10000",
        "покажите меню, нас четверо, до 15000",
        "есть что-то на 5 человек, это не острое?",
    ],
)
def test_a_wish_with_the_menu_or_a_question_keeps_the_guests(text: str) -> None:
    chat = Chat()
    chat.say(text)
    assert chat.state.slots.people


def test_a_spice_question_about_nothing_does_not_answer_about_weight() -> None:
    assert "вес" not in Chat().say("он острый?").text


@pytest.mark.parametrize("text", ["а плов острый?", "что такое плов?"])
def test_a_dish_shown_by_a_question_can_be_picked_by_number(text: str) -> None:
    chat = Chat()
    chat.say(text)
    assert not chat.state.cart
    chat.say("1")
    assert chat.state.cart


def test_a_spice_question_gets_a_short_answer() -> None:
    assert " ".join((PLOV.composition or PLOV.description).split())[:30] not in ask(cart(), "а плов острый?").text


def test_spice_asked_with_an_order_sets_no_wish() -> None:
    chat = cart()
    chat.say("плов 2 штуки, он острый?")
    assert chat.state.slots.spicy in (None, "unknown")


def test_what_is_a_dish_and_its_ingredient_answers_about_that_dish() -> None:
    lagman = next(i for i in menu().items if "лагман" in i.name.lower())
    reply = ask(cart(), "что такое лагман, есть ли там орехи?")
    assert lagman.name.split()[0] in reply.text and "орех" in reply.text.lower()


@pytest.mark.parametrize(
    ("text", "allergen"),
    [
        ("что такое лагман? у меня аллергия на глютен", "глютен"),
        ("что такое лагман? аллергия на орехи", "орехи"),
        ("что такое плов? у меня аллергия на молоко", "молоко"),
    ],
)
def test_an_allergy_said_with_a_question_is_kept(text: str, allergen: str) -> None:
    chat = Chat()
    chat.say(text)
    assert allergen in chat.state.slots.allergies


@pytest.mark.parametrize("text", ["два плова, пожалуйста. это острое?", "нам плов и айран, он не острый?"])
def test_an_order_without_an_order_verb_is_still_an_order(text: str) -> None:
    chat = cart()
    chat.say(text)
    assert chat.state.cart != cart().state.cart


def test_dishes_shown_by_a_question_are_listed_once() -> None:
    assert Chat().say("что такое лагман?").text.count("Лагман каурма*") == 1


@pytest.mark.parametrize("text", ["здравствуйте, а меню есть?", "можно меню?"])
def test_a_greeting_before_the_menu_request_is_fine(text: str) -> None:
    reply = ask(Chat(), text)
    assert all(r.name in reply.text for r in menu().restaurants)


def test_a_long_word_after_a_question_does_not_hang_the_parser() -> None:
    started = time.perf_counter()
    asyncio.run(nlu.understand("что такое " + "а" * 980 + "!", nlu.context(menu(), cart().state), None))
    assert time.perf_counter() - started < 2
