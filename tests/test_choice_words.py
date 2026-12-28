"""Orders are finished in the guest's own words: choice, clock, consent, number of guests."""

from __future__ import annotations

import pytest

from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import Chat, cart_chat


def read(text: str, pending: str, lang: str = "ru") -> dict[str, object]:
    ctx = NluContext.model_validate({"pending": [pending], "has_cart": pending != "proposal", "lang": lang})
    return parse(text, ctx).intent.model_dump(exclude_defaults=True)


@pytest.mark.parametrize(
    ("text", "option"),
    [
        ("давайте второй вариант", 2),
        ("ну пусть будет первый", 1),
        ("второе, пожалуй", 2),
        ("біріншісін аламыз", 1),
        ("үшіншісі болсын", 3),
        ("давайте 2", 2),
        ("беру вариант 1", 1),
    ],
)
def test_choice_in_words(text: str, option: int) -> None:
    assert read(text, "proposal").get("option") == option


@pytest.mark.parametrize("text", ["первый или второй?", "первый не хочу", "второй без лука", "первый и третий"])
def test_unclear_choice_is_not_guessed(text: str) -> None:
    assert "option" not in read(text, "proposal")


@pytest.mark.parametrize(
    "text", ["иә, осыған келісемін", "да, оформляйте, беру", "ну ладно без скидки, оформляй", "иә, тапсырыс беремін"]
)
def test_consent_in_words(text: str) -> None:
    chat = cart_chat(("MK545", 2))
    for answer in ("самовывоз", "19:00", "картой"):
        chat.say(answer)
    assert chat.state.pending == ["confirm"]
    assert chat.say(text).kind == "confirmed"


@pytest.mark.parametrize(
    "text",
    [
        "да ну вас",
        "да какая разница",
        "да, растамаймын",
        "иә, алмаймын",
        "да потом",
        "иә, ойланамын",
        "иә, өзгертемін",
        "да наверное",
        "ок наверное",
        "да пожалуй",
        "хорошо выберу",
        "да ну",
        "да ладно",
        "да 👎",
        "да 😡",
        "неправильно",
        "может быть",
        "иә сұраймын",
        "жарайды хабарласамын",
        "иә, көремін",
        "да номер",
        "да 🖕",
        "да 💩",
        "да 🤦",
        "болмайды",
        "кейін",
        "давай позже",
        "наверное",
        "да, спрошу у жены",
        "да это дорого",
        "иә, күте тұрыңыз",
        "иә, күтіңіз",
        "да, я подумаю",
        "да, что",
        "да, мне показали",
        "да, но без лука",
        "да ⏳",
        "да :(",
        "да((",
        "да >:(",
        "ага конечно",
    ],
)
def test_yes_with_a_doubt_is_no_consent(text: str) -> None:
    chat = cart_chat(("MK545", 2))
    for answer in ("самовывоз", "19:00", "картой"):
        chat.say(answer)
    assert chat.say(text).kind != "confirmed"


@pytest.mark.parametrize(
    ("text", "at"), [("17 00 де барамыз", "17:00"), ("кешкы 9 30 да", "21:30"), ("сағат 15:45-те", "15:45")]
)
def test_clock_with_kazakh_endings(text: str, at: str) -> None:
    ctx = NluContext(pending=["time"], has_cart=True, lang="kk")
    time = parse(text, ctx).intent.time
    assert time and time.at == at


def test_often_is_no_hour() -> None:
    assert parse("я часто беру у вас", NluContext()).intent.time is None


def test_one_more_guest_is_no_extra_drink() -> None:
    chat = Chat()
    chat.say("нас 4, посоветуйте что-нибудь в Wok Point, бюджет 20000")
    chat.say("1")
    chat.say("ой, нас будет пятеро, еще друг придет")
    assert chat.state.slots.people == 5
    assert all(line.qty <= 5 for line in chat.state.cart)


def test_dish_for_two_is_one_dish() -> None:
    chat = Chat()
    chat.say("ташкентский на двоих, доставка")
    assert [line.qty for line in chat.state.cart] == [1]


def test_replacement_for_two_is_one_dish() -> None:
    chat = Chat()
    chat.say("ташкентский на двоих, доставка")
    chat.say("ташкентскийдің орнына мангал на двоих қойыңызшы")
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK515", 1)]


def test_discount_question_does_not_lose_the_order() -> None:
    reply = Chat().say("фирменный завтрак и бамбл кофе из Traveler's, а скидку сделаете?")
    assert len(reply.lines) == 2 and "Скидку сделать не могу" in reply.text


@pytest.mark.parametrize("text", ["да", "да 👍", "да ❤️", "иә 😊", "да, всё верно 🔥", "иә, күтемін"])
def test_a_glad_yes_is_a_consent(text: str) -> None:
    chat = cart_chat(("MK545", 2), fulfilment="pickup", payment="cash", time={"asap": True})
    chat.say("оформить")
    if chat.state.pending == ["upsell"]:
        chat.say("нет")
    assert chat.say(text).kind == "confirmed"
