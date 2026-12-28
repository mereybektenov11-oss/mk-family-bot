"""An allergy is a matter of health: any way to say it must reach the operator."""

import pytest

from app.domain import UNNAMED, Intent
from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import Chat, cart_chat


def read(text: str) -> Intent:
    return parse(text, NluContext()).intent


@pytest.mark.parametrize(
    ("text", "allergies"),
    [
        ("от рыбы меня обсыпает", ["рыба"]),
        ("меня обсыпает от рыбы", ["рыба"]),
        ("аллергии на рыбу нет, а на орехи есть", ["орехи"]),
        ("аллергии нет, только на орехи", ["орехи"]),
        ("у дочки алергия на молоко", ["молоко"]),
        ("алергия на арехи", ["орехи"]),
        ("хочу плов но от орехов меня обсыпает можно без них", ["орехи"]),
        ("хочу рыбу и от орехов опухаю", ["орехи"]),
        ("у сына непереносимость", [UNNAMED]),
        ("непереносимость киви", ["киви"]),
        ("я от такого опухаю", [UNNAMED]),
        ("у меня непереносимость сильная", [UNNAMED]),
        ("целиакия и ещё непереносимость", ["глютен"]),
        ("хочу плов а от орехов и рыбы опухаю", ["орехи", "рыба"]),
        ("хочу мясо и от орехов и рыбы опухаю", ["орехи", "рыба"]),
        ("аллергия на орехи нет ли их там", ["орехи"]),
        ("аллергия бар жаңғақ жоқ па", ["орехи"]),
        ("мяса нет? аллергия на рыбу", ["рыба"]),
        ("аллергия на сельдь", ["сельдь"]),
        ("аллергия на арахис и мёд", ["арахис", "мед"]),
        ("мне плохо от креветок", ["креветки"]),
        ("от молочки мне плохо", ["молоко"]),
        ("опухаю от мёда", ["мед"]),
        ("покрываюсь сыпью от цитрусов", ["цитрусы"]),
        ("ребёнок не ест глютен, целиакия", ["глютен"]),
        ("балама жаңғақ жарамайды", ["орехи"]),
        ("сүт көтермеймін", ["молоко"]),
        ("баламда сүтке аллергия", ["молоко"]),
        ("не дай бог там орехи, задохнусь", ["орехи"]),
        ("без арахиса, у меня анафилаксия", ["арахис"]),
        ("дочке нельзя орехи и молоко", ["орехи", "молоко"]),
        ("нельзя орехи, молоко и рыбу", ["орехи", "молоко", "рыба"]),
        ("мясо хочу а рыбу нельзя", ["рыба"]),
        ("у меня аллергия", [UNNAMED]),
        ("хочу плов, от орехов обсыпает", ["орехи"]),
        ("хочу рыбу, от орехов обсыпает", ["орехи"]),
    ],
)
def test_named_in_any_words(text: str, allergies: list[str]) -> None:
    assert read(text).allergies == allergies


@pytest.mark.parametrize(
    "text",
    [
        "аллергии нет",
        "аллергии на рыбу нет",
        "ни у кого нет аллергии",
        "без лука",
        "не люблю рыбу",
        "хочу рыбу",
        "можно рыбу на двоих",
        "нельзя ли рыбу поострее",
        "отец приедет в 7",
        "обсыпьте сахаром",
        "умираю с голоду, хочу мясо",
        "медленно вы работаете",
        "плохо доставили в прошлый раз",
        "сделайте побыстрее",
    ],
)
def test_ordinary_words_are_not_an_allergy(text: str) -> None:
    assert read(text).allergies == []


@pytest.mark.parametrize("text", ["от рыбы меня обсыпает", "у дочки алергия на молоко", "сүт көтермеймін"])
def test_an_allergy_at_the_last_question_reaches_the_operator(text: str) -> None:
    chat = cart_chat(("MK009", 1), fulfilment="pickup", payment="cash")
    chat.say("к 18:00")
    assert chat.state.pending == ["confirm"]
    chat.say(text)
    assert not chat.orders and chat.state.slots.allergies
    assert any("Аллергия" in note for note in chat.state.operator_notes)


def test_a_wish_for_a_cuisine_is_not_one_more_of_the_last_dish() -> None:
    chat = cart_chat(("MK009", 1))
    chat.say("добавь ещё вок на двоих")
    assert ("MK009", 1) in [(line.item_id, line.qty) for line in chat.state.cart]


@pytest.mark.parametrize("text", ["үшеумізге тамақ керек", "маған үшеуге тамақ керек", "маган ушеуге тамак керек"])
def test_kazakh_people_in_the_dative(text: str) -> None:
    assert read(text).people == 3


def test_as_soon_as_possible() -> None:
    for text in ("побыстрее", "как можно быстрее", "поскорее"):
        intent = parse(text, NluContext(pending=["time"], has_cart=True)).intent
        assert intent.time and intent.time.asap, text


def quoted() -> Chat:
    chat = cart_chat(("MK009", 2), fulfilment="delivery", zone="city", address="ул. Примерная 5", payment="cash")
    chat.say("к 18:00")
    assert chat.state.pending == ["confirm"]
    return chat


@pytest.mark.parametrize("text", ["верно, но адрес другой", "адрес не тот", "поменяйте адрес", "мекенжай дұрыс емес"])
def test_a_wrong_address_is_asked_again(text: str) -> None:
    chat = quoted()
    chat.say(text)
    assert not chat.orders and chat.state.slots.address is None and "address" in chat.state.pending
    chat.say("ул. Новая 7")
    assert chat.state.slots.address == "ул. Новая 7" and chat.state.pending == ["confirm"]


@pytest.mark.parametrize(("text", "slot"), [("время другое", "time"), ("поменяйте оплату", "payment")])
def test_a_wrong_time_or_payment_is_asked_again(text: str, slot: str) -> None:
    chat = quoted()
    chat.say(text)
    assert not chat.orders and getattr(chat.state.slots, slot) is None and slot in chat.state.pending


@pytest.mark.parametrize("text", ["+", "👍", "👌🏻"])
def test_a_sign_of_consent(text: str) -> None:
    chat = quoted()
    chat.say(text)
    assert len(chat.orders) == 1


def test_no_pork_with_people_and_budget_is_an_order() -> None:
    chat = Chat()
    reply = chat.say("нас четверо, бюджет 12 тысяч, без свинины")
    assert chat.state.slots.people == 4 and chat.state.slots.budget_total == 12000 and reply.kind != "info"
    assert Chat().say("у вас есть свинина?").kind == "info"


def test_no_leaves_the_choice_of_dishes() -> None:
    chat = Chat()
    assert chat.say("плов").options
    chat.say("нет")
    assert chat.state.pending != ["dish_choice"] and not chat.state.options


def test_dishes_of_two_restaurants_are_both_found() -> None:
    chat = Chat()
    reply = chat.say("хочу филадельфию из Friday и донер из курицы из Taksim")
    assert "нет" not in reply.text.lower().split() and reply.options


def test_the_same_address_is_not_a_new_one() -> None:
    chat = quoted()
    chat.say("адрес тот же")
    assert chat.state.slots.address == "ул. Примерная 5"


@pytest.mark.parametrize(
    ("text", "food"),
    [
        ("у дочки реакция на арахис", "арахис"),
        ("от глютена живот болит", "глютен"),
        ("сынишку сыпет от клубники", "клубника"),
        ("меня раздувает от молока", "молоко"),
        ("организм не принимает яйца", "яйца"),
        ("балықтан денем қышиды", "рыба"),
        ("жұмыртқадан бөртіп кетемін", "яйца"),
        ("маған сүт жақпайды", "молоко"),
        ("балаға жержаңғақ беруге болмайды", "арахис"),
        ("теңіз өнімдерінен ісіп кетемін", "морепродукты"),
        ("от киви обсыпает", "киви"),
        ("что в составе плова? мне нельзя орехи", "орехи"),
        ("есть ли в плове орехи, у меня на них аллергия", "орехи"),
    ],
)
def test_reaction_in_any_words_reaches_the_guest_state(text: str, food: str) -> None:
    chat = Chat()
    chat.say(text)
    assert food in chat.state.slots.allergies


@pytest.mark.parametrize(
    "text",
    ["Перенесите заказ на завтра, не переносите адрес", "время не подходит, давайте в 19:00", "после работы заеду"],
)
def test_other_troubles_are_no_allergy(text: str) -> None:
    chat = Chat()
    chat.say(text)
    assert not chat.state.slots.allergies
