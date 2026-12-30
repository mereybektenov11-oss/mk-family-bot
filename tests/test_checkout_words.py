"""Address, time, payment and cuisine said in one line stay separate fields, in Russian and Kazakh."""

from datetime import datetime

import pytest

from tests.helpers import Chat, at, raw, slot_of


def ordered(now: datetime | None = None) -> Chat:
    chat = Chat(now=now) if now else Chat()
    chat.say("плов чайханский")
    chat.say("нет")
    return chat


@pytest.mark.parametrize(
    ("text", "address", "time", "payment"),
    [
        ("доставка в город, улица Сказок 99 в 18:30 картой", "улица Сказок 99", "18:30", "card"),
        ("Картой к 18:30 доставка город улица Сказок 99", "улица Сказок 99", "18:30", "card"),
        ("Келешек, улица Фантазий 77, 19:32, Kaspi", "Келешек, улица Фантазий 77", "19:32", "kaspi"),
        ("город, улица Выдумки 8 сегодня в 19:00 наличными", "улица Выдумки 8", "19:00", "cash"),
        ("улица 8 Марта дом 12 кв 30 к 19:15 наличными", "улица 8 Марта дом 12 кв 30", "19:15", "cash"),
        ("қалаға, Қиял көшесі 8, сағат 18:30-да, картамен", "Қиял көшесі 8", "18:30", "card"),
    ],
)
def test_one_line_keeps_every_field(text: str, address: str, time: str, payment: str) -> None:
    chat = ordered()
    reply = chat.say(text)
    quote = reply.quote or chat.say("город").quote
    assert quote, reply.text
    assert quote.address == address
    assert f"{quote.slot.at:%H:%M}" == time and quote.payment == payment


def test_an_address_asked_for_does_not_swallow_the_rest() -> None:
    chat = ordered()
    chat.say("доставка")
    chat.say("город")
    quote = chat.say("Абая 10 в 19:00 картой").quote
    assert quote and quote.address == "Абая 10" and quote.payment == "card"


@pytest.mark.parametrize(
    "text",
    [
        "уш адамга 10500 тенгеге ащы емес кытай тамагы",
        "үш адамға қытайша тамақ, ащы болмасын",
        "нас трое, китайскую кухню, не острое",
        "на троих что-нибудь корейское, не острое",
    ],
)
def test_a_cuisine_we_do_not_have_is_named_and_the_nearest_is_offered(text: str) -> None:
    reply = Chat().say(text)
    assert reply.options and {option.restaurant for option in reply.options} <= {"Wok Point", "Afsona Family"}
    assert any(note.code == "cuisine_nearest" for note in reply.notes), reply.text


@pytest.mark.parametrize("text", ["екеумізге азиялық ас, ащы болмасын", "екеуимизге паназиялык тамак, ащы емес"])
def test_kazakh_asian_is_asian(text: str) -> None:
    chat = Chat()
    reply = chat.say(text)
    assert reply.options and chat.state.slots.cuisine == "asian"
    assert {option.restaurant for option in reply.options} <= {"Wok Point", "Afsona Family"}


def test_a_refused_cuisine_is_not_wished_for() -> None:
    chat = Chat()
    chat.say("нас двое, только не китайское")
    assert chat.state.slots.cuisine is None


def test_no_meat_is_warned_about_once() -> None:
    reply = Chat().say("төртеумізге етсіз кешкі ас, он екі мыңға дейін")
    assert reply.options and "мясо" not in reply.text


def test_a_morning_hour_that_has_passed_means_tomorrow() -> None:
    chat = Chat()
    reply = chat.say("самовывоз из Friday на пять утра")
    slot = slot_of(reply, "pickup")
    assert slot.at == at(10, day=29)


@pytest.mark.parametrize(("text", "hour"), [("самовывоз таңғы сегізде", 8), ("таңертеңгі сағат 9-да алып кетемін", 9)])
def test_a_kazakh_morning_hour_is_read(text: str, hour: int) -> None:
    chat = Chat()
    chat.say(text)
    assert chat.state.slots.time and chat.state.slots.time.at == f"{hour:02}:00"


def test_a_quarter_of_an_hour_is_too_soon() -> None:
    chat = Chat()
    reply = chat.say("плов чайханский через четверть часа")
    assert slot_of(reply, "delivery").reason == "min_60"


def test_closed_is_said_once() -> None:
    reply = Chat(now=at(0, 30, day=29)).say("самовывоз из Friday в 1:45")
    assert reply.text.lower().count("закрыт") == 1, reply.text
    assert {raw()[line.item_id]["restaurant"] for line in reply.lines} <= {"Friday"}


def test_a_vegetarian_wish_does_not_hide_a_fish_allergy() -> None:
    reply = Chat().say("на двоих без мяса, у меня аллергия на рыбу")
    assert "рыб" in reply.text.lower()
