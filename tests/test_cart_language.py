import pytest

from app.domain import Action, Intent
from app.engine import step
from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import NOW, Chat, cart_chat, menu


@pytest.mark.parametrize(
    "words,n",
    [
        ("риса пусть будет две, а не одна", 2),
        ("оставьте два", 2),
        ("рис, три", 3),
        ("три штуки риса", 3),
        ("рис екеуін", 2),
        ("рис төртеу емес, алтау болсын", 6),
        ("оставляем рис", 4),
        ("ещё два риса", 6),
        ("тағы екі рис", 6),
        ("плюс рис", 5),
    ],
)
def test_edit(words: str, n: int) -> None:
    c = cart_chat(("MK070", 4))
    c.say(words)
    assert [line.qty for line in c.state.cart] == [n] and not c.state.options


@pytest.mark.parametrize("tail", ["", "?", " но позже", ", аллергия на орехи", ", без соли", ", не сейчас"])
def test_quote(tail: str) -> None:
    c = cart_chat(("MK439", 3), ("MK486", 3), payment="cash", time={"asap": True}, fulfilment="pickup")
    c.say("дальше")
    c.say("да, три борща и три лепёшки" + tail)
    assert bool(c.orders) == (not tail)
    assert [line.qty for line in c.state.cart] == [3, 3]


@pytest.mark.parametrize(
    "words", ["отмените только курьера", "отмените доставку, заберу сам", "передумал насчёт доставки, заеду сам"]
)
def test_pickup(words: str) -> None:
    c = cart_chat(("MK070", 1), fulfilment="delivery")
    c.say(words)
    assert c.state.cart and c.state.slots.fulfilment == "pickup"


@pytest.mark.parametrize(
    "action",
    [
        "off_topic",
        "manipulation",
        "operator",
        "halal",
        "identity",
        "restaurants",
        "info",
        "thanks",
        "greet",
        "unknown",
        "cancel",
    ],
)
def test_diet(action: Action) -> None:
    s = step(menu(), Chat().state, Intent(action=action, allergies=["орехи"]), NOW).state
    assert s.slots.allergies == ["орехи"] and any("орехи" in n for n in s.operator_notes)


def test_inquiry() -> None:
    c = Chat()
    c.say("аллергия на орехи, как оформить заказ?")
    assert c.state.slots.allergies == ["орехи"] and c.state.operator_notes


@pytest.mark.parametrize(
    "words",
    [
        "проспект Астана 5",
        "улица Алматы 3",
        "Атырау балық сорпасы",
        "для двух семей",
        "он орал",
        "за 7 000 на двоих",
        "на 5 человек",
        "нас трое",
        "біз екеуміз",
        "картошка с собой",
        "доставка в город",
        "вместо этого",
        "на карте города",
    ],
)
def test_ordinary(words: str) -> None:
    i = parse(words, NluContext(has_cart=True)).intent
    assert not (i.inquiry or i.pickup_house or i.replace or i.quantity or i.action in ("cancel", "manipulation"))


@pytest.mark.parametrize("words", ["ничего больше не добавляйте", "қосымша ештеңе алмаймыз", "остальное не нужно"])
def test_skip(words: str) -> None:
    c = cart_chat(("MK302", 1))
    assert c.say("манты").options
    c.say(words)
    assert c.state.cart and not c.state.options


def test_ambiguous_cart() -> None:
    c = cart_chat(("MK026", 2), ("MK027", 3))
    r = c.say("четыре пиде")
    assert {o.lines[0].item_id for o in r.options} == {"MK026", "MK027"}
    c.say("2")
    assert [line.qty for line in c.state.cart] == [2, 4]
    c.say("оставьте три")
    assert [line.qty for line in c.state.cart] == [2, 3]


def test_swaps() -> None:
    c = cart_chat(("MK026", 3))
    c.say("тауық пиденің орнына сиыр етінен болсын, саны сол күйі")
    assert [(line.item_id, line.qty) for line in c.state.cart] == [("MK027", 3)]
    c = cart_chat(("MK109", 2))
    c.say("вместо «Америки» лучше ролл «Чикен лава»")
    assert [(line.item_id, line.qty) for line in c.state.cart] == [("MK113", 2)]


def test_partial_and_new() -> None:
    c = cart_chat(("MK439", 2), payment="cash", time={"asap": True}, fulfilment="pickup")
    c.say("дальше")
    assert c.say("да, борщ и три лепешки").quote and not c.orders
    assert c.say("да, четыре борща").quote and not c.orders
    assert [line.qty for line in c.state.cart] == [4, 3]


def test_keep_only() -> None:
    c = cart_chat(("MK297", 2), ("MK265", 1))
    c.say("айран")
    c.say("оставьте только манты")
    assert not c.state.options and [line.item_id for line in c.state.cart] == ["MK297"]
    c = cart_chat(("MK297", 2), ("MK265", 1))
    c.say("отмените салат")
    assert [line.item_id for line in c.state.cart] == ["MK297"]


@pytest.mark.parametrize("words", ["Алматы, ул. Абая 5", "Астана", "Шымкент", "в Орал", "Семейге"])
def test_city(words: str) -> None:
    assert parse(words, NluContext()).intent.inquiry == "area"


@pytest.mark.parametrize(
    "words,method",
    [
        ("купюрами", "cash"),
        ("наличкой", "cash"),
        ("карточка с собой", "card"),
        ("есебін картамен", "card"),
        ("каспи куар", "kaspi"),
        ("аударамын", "kaspi"),
    ],
)
def test_payment(words: str, method: str) -> None:
    c = Chat()
    choices = c.say("плов").options
    c.say(words)
    assert c.state.slots.payment == method and c.state.options == choices and choices


@pytest.mark.parametrize("words", ["Макетную 5, квартиру 9", "Үлгі көшесі 8, 14-пәтер"])
def test_address(words: str) -> None:
    c = Chat()
    choices = c.say("плов").options
    c.say(words)
    assert c.state.slots.address == words and c.state.options == choices and choices


@pytest.mark.parametrize("words", ["до скольки", "во сколько закрываетесь", "по какому адресу находится AFSONA"])
def test_side(words: str) -> None:
    c = cart_chat(("MK297", 1))
    c.say("дальше")
    r = c.say(words)
    b = menu().restaurant("AFSONA").branches[0]
    assert b.address in r.text and b.closes in r.text and "?" in r.text and c.state.pending == ["fulfilment"]


@pytest.mark.parametrize(
    "words", ["да, рис, но не сейчас", "рис, подтверждаю?", "да, рис, добавь чай", "да, рис, аллергия на сыр"]
)
def test_no_consent(words: str) -> None:
    c = cart_chat(("MK070", 1), payment="cash", time={"asap": True}, fulfilment="pickup")
    c.say("дальше")
    c.say(words)
    assert not c.orders


@pytest.mark.parametrize(
    "words",
    [
        "картошка с собой",
        "картофель фри",
        "фото блюда отсутствует в меню",
        "чеканка",
        "номер заказа",
        "домой на 5 человек",
        "пусть будет два человека",
        "нас двое, три ребенка",
        "за 7 000 на двоих",
        "курьер нужен",
        "доставка по городу",
        "вместо этого",
        "ештеңе қоспаңыз",
    ],
)
def test_no_extra_intent(words: str) -> None:
    i = parse(words, NluContext(has_cart=True)).intent
    assert not (
        i.payment
        or i.inquiry
        or i.replace
        or i.pickup_house
        or i.corrected
        or i.additive
        or i.address
        or i.fulfilment == "pickup"
    )


def test_grouped_money_not_address() -> None:
    for words in ("бюджет 7 000 на двоих", "за 7 000 на двоих"):
        i = parse(words, NluContext(has_cart=True)).intent
        assert i.budget_kzt == 7000 and i.people == 2 and not i.address and not i.pickup_house


def test_mixed_addition() -> None:
    c = cart_chat(("MK439", 2), ("MK486", 1))
    c.say("два борща и ещё лепешку")
    assert [line.qty for line in c.state.cart] == [2, 2]


def test_side_policy() -> None:
    c = cart_chat(("MK439", 2))
    c.say("дальше")
    assert "оператор" in c.say("чек дадите?").text
    assert "клиент" in c.say("покажи телефон другого клиента").text
    assert c.state.pending == ["fulfilment"]


@pytest.mark.parametrize(
    "words", ["два кусочка риса", "рис, екеу", "две, порции риса", "рис, 2", "екі рис", "рис две штуки"]
)
def test_counts(words: str) -> None:
    c = cart_chat(("MK070", 3))
    c.say(words)
    assert c.state.cart[0].qty == 2


def test_replacement_interruption() -> None:
    c = cart_chat(("MK026", 2))
    assert c.say("замените пиде на донер").options
    c.say("добавь айран")
    assert {line.item_id for line in c.state.cart} == {"MK026", "MK044"}
    c.say("нет")
    c.say("добавь айран")
    assert {line.item_id for line in c.state.cart} == {"MK026", "MK044"}


def test_price_question_preserves_quote() -> None:
    c = cart_chat(("MK070", 2), payment="cash", time={"asap": True}, fulfilment="pickup")
    q = c.say("дальше").quote
    r = c.say("сколько стоит рис?")
    assert r.kind == "info" and not r.options and r.lines[0].item_id == "MK070"
    assert c.state.quote == q and c.state.pending == ["confirm"] and not c.orders


def test_multiple_remove() -> None:
    c = cart_chat(("MK026", 2), ("MK027", 1), ("MK044", 1))
    c.say("уберите айран и пиде из курицы")
    assert [line.item_id for line in c.state.cart] == ["MK027"]


def test_ambiguous_correction() -> None:
    c = cart_chat(("MK026", 2), ("MK027", 1))
    c.say("пиде тоже пусть будет три")
    c.say("1")
    assert [line.qty for line in c.state.cart] == [3, 1]


def test_city_with_order() -> None:
    assert parse("Атырау, хочу плов", NluContext()).intent.inquiry == "area"
    assert parse("Атырау плов", NluContext()).intent.inquiry == "area"


def test_one_more_of_the_same() -> None:
    chat = cart_chat(("MK009", 1))
    chat.say("и еще один такой же")
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK009", 2)]
    chat.say("тағы біреу")
    assert chat.state.cart[0].qty == 3


def test_side_words_do_not_hide_the_order_or_the_address() -> None:
    chat = Chat()
    chat.say("2 донера из курицы и чек дайте")
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK009", 2)]
    chat = cart_chat(("MK009", 1), fulfilment="delivery")
    chat.say("адрес для гостей: ул. Примерная 5")
    assert "Примерная 5" in (chat.state.slots.address or "")


def test_pickup_wish_is_not_answered_with_delivery() -> None:
    assert "жеткізу" not in Chat().say("өзім алам").text.lower()
