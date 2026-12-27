import pytest

from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import NOW, Chat, cart_chat


@pytest.mark.parametrize(
    "text",
    [
        "хана",
        "фантазировали",
        "какой-то шум",
        "налоговая инспекция",
        "забирайте документы",
        "жду автобус",
        "переговоры",
    ],
)
def test_unclear(text: str) -> None:
    result = parse(text, NluContext(has_cart=True, pending=["payment"]))
    assert not result.confident and result.intent.action == "unknown"
    assert result.intent.dish_query is None


@pytest.mark.parametrize(
    "text",
    [
        "да и готовьте?",
        "да но позже",
        "иә растамаймын",
        "да заказываю завтра",
        "ага все верно кроме соуса",
        "да и готовьте отчет",
        "оформление",
        "да, аллергия",
        "верно, по карте",
    ],
)
def test_not_consent(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["confirm"])).intent
    assert i.yes_no != "yes" and not i.consent


@pytest.mark.parametrize("text", ["да так и оформите", "иә бәрі дұрыс тапсырысты растаймыз", "ага заказываем"])
def test_consent(text: str) -> None:
    assert parse(text, NluContext(has_cart=True, pending=["confirm"])).intent.yes_no == "yes"


def test_choice_timeout() -> None:
    c = cart_chat(("MK059", 2))
    c.say("пицца")
    assert c.state.pending == ["dish_choice"]
    c.say("картой")
    c.say("на 18:30")
    assert c.state.slots.payment == "card" and c.state.slots.time
    assert "dish_choice" not in c.state.pending


def test_addresses() -> None:
    for pickup in (True, False):
        c = cart_chat(("MK059", 2), fulfilment="pickup" if pickup else None)
        c.say("ул. Абылай хана 12 кв 9")
        assert c.state.slots.fulfilment == ("pickup" if pickup else "delivery")
        assert len(c.state.cart) == 1
    assert not parse("на 3 персоны", NluContext()).intent.address


def test_no_false_units() -> None:
    for text in ("3 этаж", "в 18:00", "2х4 метра", "на 7 человек", "2 дня"):
        assert not parse(text, NluContext(has_cart=True)).intent.quantity


def test_decline_scope() -> None:
    for text in ("не надо еще напиток", "передумала, хочу пиццу", "больше ничего не надо", "еще не передумал"):
        assert parse(text, NluContext(has_cart=True, pending=["upsell"])).intent.action != "cancel"


@pytest.mark.parametrize(
    "text",
    [
        "ещё три человека",
        "еще две минуты",
        "добавьте 2 гостя",
        "две недели всего",
        "нужно на 2 дня",
        "плюс один ребенок",
        "две остановки",
        "на 2 тысячи",
        "2 штрихкода",
    ],
)
def test_counts_outside_cart(text: str) -> None:
    c = cart_chat(("MK059", 4))
    c.say(text)
    assert c.state.cart[0].qty == 4


@pytest.mark.parametrize("text", ["ой одной хватит", "оставьте одну", "хватит одного"])
def test_last_correction(text: str) -> None:
    c = cart_chat(("MK059", 4))
    c.say(text)
    assert c.state.cart[0].qty == 1


@pytest.mark.parametrize(
    "text", ["на домино играем", "виза истекла", "картонный ящик", "жеткіліксіз", "сам работаю", "акция в 1900 году"]
)
def test_not_service(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["time", "payment"])).intent
    assert not (i.fulfilment or i.payment or i.time)


@pytest.mark.parametrize("text", ["4шт", "4x", "х4"])
def test_units(text: str) -> None:
    assert parse(text, NluContext(has_cart=True)).intent.quantity == 4


def test_choice_decline_and_pickup() -> None:
    c = Chat()
    assert not c.say("сам заберу").slots
    c.say("пицца")
    assert c.state.pending == ["dish_choice"]
    assert all(v.fulfilment == "pickup" for v in c.say("самовывоз").slots)
    c.say("достаточно")
    assert c.state.pending == ["dish_choice"]
    assert c.say("бас тартам").kind == "cancelled"


def test_restaurant_scope() -> None:
    for phrase in ("афсона, не фэмили", "AFSONA фэмили емес"):
        i = parse(phrase, NluContext()).intent
        assert i.restaurant == "AFSONA" and not i.dish_query
    c = Chat()
    c.say("трэвел кофе, 3 шакшуки и 2 капучино S")
    assert [v.qty for v in c.state.cart] == [3, 2]
    assert not parse("кофе с молоком", NluContext()).intent.restaurant


@pytest.mark.parametrize(
    "text",
    [
        "не отменяйте заказ",
        "не хочу отказываться от заказа",
        "тапсырыстан бас тартпаймын",
        "не буду заказывать десерт",
        "еще 2 салфетки",
        "добавьте 2 прибора",
        "еще 3 неизвестных",
        "не нужно еще 2",
        "2 билета всего",
    ],
)
def test_preserve_cart(text: str) -> None:
    c = cart_chat(("MK059", 4))
    c.state.pending = ["upsell"]
    before = c.state.cart.copy()
    c.say(text)
    assert c.state.cart == before and c.state.stage != "cancelled"


@pytest.mark.parametrize(
    "text", ["моя фамилия Смирнов", "есть в наличии?", "деньгами не буду", "не картой", "налоги растут"]
)
def test_service_homonyms(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["payment"])).intent
    assert not i.payment and not i.restaurant and not i.dish_query


@pytest.mark.parametrize("text", ["по карте хана 55", "наликом 2 лагмн", "завтра 18:00 плоф", "заказ на дом 2 боршь"])
def test_details_exclude_guesses(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["payment"])).intent
    assert not i.dish_query and not i.also


@pytest.mark.parametrize(
    "text", ["тапсырыс берілмесін", "все совпадения", "тапсырыс берсем", "иә, қате бар", "да, в отдел отправьте"]
)
def test_no_implicit_order(text: str) -> None:
    c = cart_chat(("MK059", 4), fulfilment="pickup", payment="card")
    assert c.say("сейчас").quote
    c.say(text)
    assert not c.orders


@pytest.mark.parametrize("text", ["достаточно", "хватит", "болды сол", "больше не надо ничего", "всё", "қажет емес"])
def test_close_choice(text: str) -> None:
    c = cart_chat(("MK059", 2))
    c.say("пицца")
    assert c.state.pending == ["dish_choice"]
    c.say(text)
    assert c.state.pending != ["dish_choice"] and len(c.state.cart) == 1


@pytest.mark.parametrize("text", ["в восемь тридцать вечера", "в 8 30 вечера", "20.30 да"])
def test_local_time(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["time"])).intent
    assert i.time and i.time.at == "20:30"


@pytest.mark.parametrize("text", ["дайте 2 плоф", "добавь боршь", "2 лагмн", "добавьте 2 пиццц"])
def test_no_guessed_switch(text: str) -> None:
    c = cart_chat(("MK059", 2))
    c.say(text)
    assert c.state.pending not in (["dish_choice"], ["switch_restaurant"])


def test_choice_address_payment() -> None:
    c = Chat()
    c.say("пицца")
    c.say("город, ул. Академика 14 кв 6")
    c.say("наликом")
    assert c.state.slots.address and c.state.slots.fulfilment == "delivery"
    assert c.state.slots.payment == "cash"
    assert not c.state.cart
    assert c.say("отбой").kind == "cancelled"


@pytest.mark.parametrize("text", ["на Абилкайыр хана 67", "Жибек Жолы 27", "Лесная 9"])
def test_street_during_fulfilment(text: str) -> None:
    c = cart_chat(("MK059", 4))
    c.state.pending = ["fulfilment"]
    c.say(text)
    assert c.state.slots.address and c.state.slots.fulfilment == "delivery"
    assert c.state.pending == ["time", "payment"]


@pytest.mark.parametrize(
    "text",
    [
        "плов 2",
        "нас 4",
        "через 45 минут",
        "к 19:00",
        "на двоих",
        "самовывоз на 19:30",
        "на 3 человека",
        "всего 3",
        "кас пи",
    ],
)
def test_not_street(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["fulfilment"])).intent
    assert i.address is None


@pytest.mark.parametrize("text", ["добавь 2 пакета", "оценка на тройку", "личная карточка сотрудника"])
def test_no_extra_portions(text: str) -> None:
    c = cart_chat(("MK059", 4))
    c.say(text)
    assert c.state.cart[0].qty == 4


@pytest.mark.parametrize("text", ["3шт", "3x", "х3", "3 дана"])
def test_unit_targets_last_item(text: str) -> None:
    c = cart_chat(("MK059", 1))
    c.say(text)
    assert c.state.cart[0].qty == 3


@pytest.mark.parametrize(
    "text", ["размер 2х4", "длина 3 метра", "комната 3", "домофон 2", "игра на двойку", "оценили на пятерку"]
)
def test_no_count_for_measurements(text: str) -> None:
    c = cart_chat(("MK059", 1))
    c.say(text)
    assert c.state.cart[0].qty == 1


@pytest.mark.parametrize("text", ["шакшуки 2", "пиццу 2", "салата 2"])
def test_inflected_dish_is_not_address(text: str) -> None:
    i = parse(text, NluContext(has_cart=True, pending=["fulfilment"])).intent
    assert not i.address and i.dish_query and i.quantity == 2


def test_unknown_while_choosing() -> None:
    ctx = NluContext(pending=["dish_choice"], has_cart=True)
    result = parse("хана", ctx)
    assert not result.confident and result.intent.action == "unknown"


@pytest.mark.parametrize("text", ["да", "ага", "иә"])
def test_a_bare_yes_does_not_choose_between_several_options(text: str) -> None:
    for first in ("хочу плов", "нас двое, до 9000 тенге, самовывоз"):
        chat = Chat(now=NOW)
        assert len(chat.say(first).options) > 1
        reply = chat.say(text)
        assert not chat.state.cart
        assert reply.kind == "question" and chat.state.options
        chat.say("1")
        assert chat.state.cart
