"""Questions and small talk a guest may throw at the bot besides ordering."""

import pytest

from app import assistant
from app.domain import SessionState
from app.nlu import context
from app.nlu.rules import parse
from tests.helpers import NOW, Chat, cart_chat, menu

ADDRESS = "ул. Тестовая, 1"
MEALS = ("main", "set", "breakfast")


def quoted() -> Chat:
    chat = cart_chat(
        ("MK009", 1), fulfilment="delivery", zone="city", address=ADDRESS, payment="cash", time={"asap": True}
    )
    assert chat.say("дальше").kind == "quote"
    return chat


def prices(restaurant: str | None = None) -> list[int]:
    return sorted(
        item.price_kzt
        for item in menu().items
        if item.group in MEALS and (restaurant is None or item.restaurant == restaurant)
    )


@pytest.mark.parametrize("text", ["что самое дорогое?", "а какое у вас самое дорогое блюдо?", "ең қымбаты не?"])
def test_the_most_expensive_dishes_come_from_the_menu(text: str) -> None:
    reply = Chat().say(text)
    assert [option.total for option in reply.options] == prices()[::-1][:3], reply.text


@pytest.mark.parametrize("text", ["что самое дешёвое?", "что дешевле всего?", "ең арзаны қайсы?"])
def test_the_cheapest_dishes_come_from_the_menu(text: str) -> None:
    reply = Chat().say(text)
    assert [option.total for option in reply.options] == prices()[:3], reply.text


def test_the_cheapest_of_one_restaurant() -> None:
    reply = Chat().say("самое дешевое блюдо в Wok Point")
    assert {option.restaurant for option in reply.options} == {"Wok Point"}
    assert [option.total for option in reply.options] == prices("Wok Point")[:3]


def test_the_dearest_of_one_kind_of_dish() -> None:
    reply = Chat().say("какой плов самый дорогой?")
    assert reply.options and all("плов" in option.lines[0].name.lower() for option in reply.options)
    totals = [option.total for option in reply.options]
    assert totals == sorted(totals, reverse=True)


def test_a_dish_of_the_list_can_be_chosen_by_number() -> None:
    chat = Chat()
    first = chat.say("что самое дорогое?").options[0].lines[0].item_id
    chat.say("1")
    assert [line.item_id for line in chat.state.cart] == [first]


@pytest.mark.parametrize("text", ["а что самое дорогое?", "чем отличается сомян от воккера?", "вы лучшие!"])
def test_a_question_at_the_quote_changes_nothing(text: str) -> None:
    chat = quoted()
    before = chat.state.quote
    reply = chat.say(text)
    assert chat.state.quote == before, reply.text
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK009", 1)]
    assert chat.say("да").kind == "confirmed"


@pytest.mark.parametrize(
    "text",
    ["чем отличается сомян от воккера?", "что лучше, плов или лагман?", "плов или лагман, что вкуснее?"],
)
def test_two_dishes_are_compared_by_the_menu(text: str) -> None:
    reply = Chat().say(text)
    assert reply.kind == "info" and len(reply.options) == 2, reply.text
    assert len(reply.data["texts"]) == 2
    assert not Chat().state.cart


@pytest.mark.parametrize("text", ["что лучше, наличными или картой?", "что лучше, доставка или самовывоз?"])
def test_a_choice_that_is_not_about_dishes_is_not_compared(text: str) -> None:
    assert "compare" not in Chat().say(text).data


def test_what_is_in_a_named_dish() -> None:
    reply = Chat().say("что входит в плов?")
    assert "Назовите блюдо" not in reply.text and "лов" in reply.text


@pytest.mark.parametrize(
    ("text", "about"),
    [
        ("как дела?", "howareyou"),
        ("қалайсың?", "howareyou"),
        ("вы лучшие!", "praise"),
        ("было очень вкусно", "praise"),
        ("ты тупой", "rude"),
        ("мне не понравилось в прошлый раз", "rude"),
    ],
)
def test_small_talk_is_answered(text: str, about: str) -> None:
    chat = Chat()
    reply = chat.say(text)
    assert reply.kind == "info" and reply.data.get(about), reply.text
    assert "Не совсем понял" not in reply.text and not chat.state.cart


def test_small_talk_varies_with_time() -> None:
    later = [NOW.replace(second=second) for second in range(20)]
    assert len({Chat().say("как дела?", now).text for now in later}) >= 3


@pytest.mark.parametrize("text", ["ты умный?", "кто тебя сделал?"])
def test_questions_about_the_bot(text: str) -> None:
    assert Chat().say(text).data.get("identity")


@pytest.mark.parametrize("text", ["что у вас есть?", "что нового?"])
def test_what_is_there_shows_the_restaurants(text: str) -> None:
    reply = Chat().say(text)
    assert reply.data.get("directory"), reply.text


@pytest.mark.parametrize(
    "text",
    ["я не знаю что выбрать", "на день рождения что взять?", "что взять ребенку?", "выберите за меня"],
)
def test_a_vague_wish_starts_the_choice(text: str) -> None:
    chat = Chat()
    reply = chat.say(text)
    assert reply.kind != "fallback" and chat.state.pending, reply.text


def test_too_expensive_looks_for_something_cheaper() -> None:
    chat = Chat()
    chat.say("нас двое, посоветуйте что-нибудь")
    chat.say("без разницы")
    reply = chat.say("это дорого")
    assert reply.kind != "fallback", reply.text


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("можно позвонить вам?", "unlisted"),
        ("откуда вы доставляете?", "hours"),
        ("можно картой курьеру?", "payment"),
    ],
)
def test_service_questions_get_their_answer(text: str, key: str) -> None:
    reply = Chat().say(text)
    assert reply.data.get(key), reply.text


def test_where_the_guest_is_from_is_not_the_address() -> None:
    reply = Chat().say("я из Астаны, хочу манты")
    assert not reply.data.get("area"), reply.text


def test_a_question_about_discounts_is_answered_politely_and_gives_none() -> None:
    reply = Chat().say("а скидка есть?")
    assert "Так не могу" not in reply.text
    assert "no_discount" in {note.code for note in reply.notes}


@pytest.mark.parametrize(
    "text",
    [
        "самый дорогой плов и два чая",
        "самое дешевое на двоих",
        "дайте самый дешевый чай",
        "как дела? хочу плов",
        "не знаю что выбрать, у меня аллергия на орехи",
    ],
)
def test_an_order_or_a_wish_is_not_swallowed(text: str) -> None:
    reply = Chat().say(text)
    assert not {"priciest", "howareyou"} & set(reply.data), reply.text
    if "орехи" in text:
        chat = Chat()
        chat.say(text)
        assert chat.state.slots.allergies or chat.state.operator_notes


@pytest.mark.parametrize("text", ["да, супер", "отлично", "спасибо, да"])
def test_a_cheerful_yes_still_confirms(text: str) -> None:
    assert quoted().say(text).kind == "confirmed"


def test_two_dishes_with_a_superlative_are_an_order() -> None:
    reply = Chat().say("самый дорогой плов и чай")
    assert "priciest" not in reply.data and reply.options, reply.text


@pytest.mark.parametrize(
    "text", ["что самое дорогое?", "самое дешевое блюдо в Wok Point", "что лучше, плов или лагман?"]
)
def test_ranking_and_comparing_stay_with_the_menu_when_a_model_is_on(text: str) -> None:
    intent = parse(text, context(menu(), SessionState(session_id="test"))).intent
    assert not assistant.talkable(text, intent, [])
