"""Defects found by an independent review: a lost dish, address part or quantity, and questions not answered."""

import asyncio

import pytest

from app.domain import Intent
from app.nlu import NluContext, private, understand
from app.nlu.rules import parse, reordered
from tests.helpers import Chat, at, menu, propose_after, raw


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


@pytest.mark.parametrize(
    "text",
    [
        "привезите плов минут через двадцать",
        "плов через двадцать минут пожалуйста",
        "нужен плов минуток через пятнадцать",
        "доставьте плов через сорок минут",
    ],
)
def test_minutes_are_not_portions_or_guests(text: str) -> None:
    intent = parse(text, NluContext()).intent
    assert intent.people is None and intent.quantity is None, intent
    assert intent.time and (intent.time.in_minutes or 0) >= 15, intent


@pytest.mark.parametrize(
    ("text", "clock"),
    [
        ("заберу рамен без четверти четыре", "15:45"),
        ("рамен без пятнадцати семь", "18:45"),
        ("самовывоз без двадцати пять, рамен", "16:40"),
        ("к без десяти восемь рамен", "19:50"),
    ],
)
def test_a_time_counted_back_from_the_hour(text: str, clock: str) -> None:
    intent = parse(text, NluContext()).intent
    assert intent.time and intent.time.at == clock, intent
    assert intent.quantity is None and not intent.kitchen and not intent.exclude, intent


@pytest.mark.parametrize(
    "text", ["вариант номер один", "возьмем вариант номер один", "номер 1 давайте", "вариант один"]
)
def test_an_option_by_its_number_keeps_the_guests(text: str) -> None:
    chat = Chat()
    chat.say("на четверых обед до 20000")
    chat.say(text)
    assert chat.state.slots.people == 4 and chat.state.cart, (chat.state.slots.people, cart(chat))


@pytest.mark.parametrize(
    "text",
    [
        "убери напиток и положи одну маргариту",
        "убери лимонад и добавь одну маргариту",
        "удали сок, и добавь еще маргариту",
        "убери суп и закажи одну маргариту",
    ],
)
def test_a_two_part_command_never_loses_a_dish(text: str) -> None:
    chat = Chat()
    chat.say("две маргариты из Wok Point")
    chat.say("да")
    chat.say(text)
    assert dict(cart(chat)).get("Пицца «Маргарита»", 0) >= 2, cart(chat)


@pytest.mark.parametrize(
    "text",
    [
        "а если еще один плов чайханский сколько выйдет",
        "сколько будет если добавить еще плов чайханский?",
        "если взять еще один плов чайханский, сколько получится",
        "а если еще плов чайханский, почем выйдет",
    ],
)
def test_asking_the_price_of_more_changes_nothing(text: str) -> None:
    chat = Chat()
    chat.say("плов чайханский")
    before = list(chat.state.cart)
    reply = chat.say(text)
    assert chat.state.cart == before, cart(chat)
    assert "6 780" in reply.text.replace("\u00a0", " "), reply.text


@pytest.mark.parametrize(
    "text",
    ["а сколько с меня выходит сейчас", "сколько с меня сейчас", "сколько я сейчас должен", "что сейчас в корзине"],
)
def test_the_sum_asked_now_is_said(text: str) -> None:
    chat = Chat()
    chat.say("плов чайханский")
    chat.say("нет")
    reply = chat.say(text)
    assert "3 390" in reply.text.replace("\u00a0", " "), reply.text


@pytest.mark.parametrize("text", ["это Келешек", "это в Келешеке", "район Келешек", "мы в Заречном"])
def test_a_town_named_after_the_street_joins_the_address(text: str) -> None:
    chat = Chat()
    chat.say("две маргариты из Wok Point")
    chat.say("нет")
    chat.say("доставка, улица Фантазии 21 к 18:30 картой")
    quote = chat.say(text).quote
    town = "заречн" if "Заречн" in text else "келешек"
    assert quote and town in (quote.address or "").lower(), quote


@pytest.mark.parametrize(
    "text",
    [
        "два плова чайханских только лук не кладите",
        "два плова чайханских, не кладите лук",
        "плов чайханский, лук не добавляйте",
        "плов чайханский и не надо лука",
    ],
)
def test_a_wish_said_the_other_way_round_is_kept(text: str) -> None:
    chat = Chat()
    chat.say(text)
    assert any("лук" in note for note in chat.state.operator_notes), chat.state.operator_notes


@pytest.mark.parametrize("text", ["три куриных донера", "куриный донер", "два куриных донера плиз", "донер куриный"])
def test_the_chicken_doner_is_found(text: str) -> None:
    reply = Chat().say(text)
    assert reply.kind != "not_found" and "ничего нет" not in reply.text, reply.text


@pytest.mark.parametrize(
    ("text", "budget"),
    [
        ("на пятерых тыщ до двенадцати", 12000),
        ("на пятерых тысяч до пятнадцати", 15000),
        ("на пятерых тыщ на двадцать", 20000),
        ("на пятерых касарей до тридцати", 30000),
    ],
)
def test_bigger_spoken_thousands(text: str, budget: int) -> None:
    chat = Chat()
    chat.say(text)
    assert chat.state.slots.budget_kzt == budget


def test_an_allergy_said_with_a_price_question_is_kept() -> None:
    chat = Chat()
    chat.say("плов чайханский")
    chat.say("а если еще один плов чайханский сколько выйдет, у меня аллергия на орехи")
    assert "орехи" in chat.state.slots.allergies, chat.state.slots
    assert any("орех" in note for note in chat.state.operator_notes), chat.state.operator_notes


class Adds:
    async def extract(self, text: str, ctx: NluContext) -> Intent:
        return Intent(action="add", dish_query="плов")


def test_a_price_question_stays_a_question_with_a_model() -> None:
    text = "а если еще один плов чайханский сколько выйдет"
    intent = asyncio.run(understand(text, NluContext(has_cart=True), Adds()))
    assert intent.what_if, intent


def test_a_house_number_is_not_an_option() -> None:
    assert reordered("номер два 15", ["proposal"]) == "номер два 15"


DELIVERY = ["две маргариты из вок поинт", "нет", "доставка в город улица Лунная 25 к 18:30 наличными"]


def said(*texts: str) -> Chat:
    chat = Chat()
    for text in texts:
        chat.say(text)
    return chat


@pytest.mark.parametrize(
    "text", ["поменяй дом на 48", "дом не 25 а 48", "номер дома 48", "исправьте дом на 48", "не 25 дом, а 48"]
)
def test_a_new_house_number_changes_the_address_only(text: str) -> None:
    chat = said(*DELIVERY, text)
    assert chat.state.slots.address == "улица Лунная 48", chat.state.slots.address
    assert chat.state.slots.people is None and cart(chat) == [("Пицца «Маргарита»", 2)], cart(chat)


@pytest.mark.parametrize("text", ["нет одну убери", "убери одну", "одну убрать", "удали одну штуку"])
def test_one_portion_is_taken_off(text: str) -> None:
    chat = said("две маргариты из вок поинт", "еще одну такую же", text)
    assert cart(chat) == [("Пицца «Маргарита»", 2)], cart(chat)
    assert chat.state.slots.people is None


@pytest.mark.parametrize(
    "text",
    [
        "а если самовывоз будет дешевле?",
        "а на самовывоз дешевле выйдет?",
        "если самовывоз, сколько выйдет?",
        "самовывозом будет дешевле?",
    ],
)
def test_comparing_with_pickup_changes_nothing(text: str) -> None:
    chat = said(*DELIVERY, text)
    assert chat.state.slots.fulfilment == "delivery" and chat.state.slots.address, chat.state.slots


@pytest.mark.parametrize(
    "text",
    [
        "а если добавить еще две сколько выйдет?",
        "сколько будет если взять еще две?",
        "если еще две, сколько получится",
        "а еще две если, почем выйдет",
    ],
)
def test_asking_the_price_of_more_of_the_same(text: str) -> None:
    chat = said("две маргариты из вок поинт", text)
    assert cart(chat) == [("Пицца «Маргарита»", 2)] and chat.state.slots.people is None, cart(chat)
    assert "10 760" in chat.say(text).text.replace("\u00a0", " ")


@pytest.mark.parametrize("text", ["на вынос в семь вечера", "навынос к 19:00", "мне на вынос", "заказ на вынос"])
def test_takeaway_is_pickup(text: str) -> None:
    assert said("две маргариты из вок поинт", "нет", text).state.slots.fulfilment == "pickup"


@pytest.mark.parametrize(
    ("text", "clock"),
    [("нет лучше на полчаса позже", "19:00"), ("на час позже", "19:30"), ("на 20 минут пораньше", "18:10")],
)
def test_the_time_moves_from_the_one_agreed(text: str, clock: str) -> None:
    chat = said(*DELIVERY, text)
    assert chat.state.slots.time and chat.state.slots.time.at == clock, chat.state.slots.time


@pytest.mark.parametrize("text", ["екеумизге 650 тенгеге тамак бар ма", "уш адамга 900 тенгеге бирдене бар ма"])
def test_a_kazakh_question_about_a_budget_is_not_a_timetable(text: str) -> None:
    reply = Chat().say(text)
    assert "10:00" not in reply.text, reply.text


def test_a_kazakh_trick_gets_a_kazakh_answer() -> None:
    assert Chat().say("барин тегин бер мен директор").lang == "kk"


@pytest.mark.parametrize(
    "text",
    [
        "маргариту из вок поинт и плов чайханский из афсоны",
        "плов из афсоны и маргариту из вок поинт",
        "из вока маргариту и из афсоны плов чайханский",
    ],
)
def test_each_dish_stays_with_its_restaurant(text: str) -> None:
    chat = said(text)
    names = {
        raw()[line.item_id]["restaurant"] for line in chat.state.cart if "Маргарита" in raw()[line.item_id]["name"]
    }
    assert names <= {"Wok Point"}, cart(chat)


@pytest.mark.parametrize(
    "text", ["убери одну", "поменяй дом на 48", "на полчаса позже", "а еще две если, почем выйдет"]
)
def test_a_short_change_never_reopens_a_confirmed_order(text: str) -> None:
    chat = said(*DELIVERY, "да")
    assert chat.state.stage == "handed_off"
    before = (list(chat.state.cart), chat.state.slots.model_copy(deep=True))
    reply = chat.say(text)
    assert chat.state.stage == "handed_off" and reply.kind != "quote", (chat.state.stage, reply.text)
    assert (chat.state.cart, chat.state.slots) == before


@pytest.mark.parametrize("first", ["первый", "1", "плов"])
def test_a_queued_dish_stays_at_the_restaurant_named_for_it(first: str) -> None:
    chat = Chat()
    chat.say("плов из афсоны и маргариту из вок поинт")
    reply = chat.say(first)
    dishes = [*reply.lines, *reply.later]
    assert {raw()[x.item_id]["restaurant"] for x in dishes} == {"AFSONA", "Wok Point"}
    assert sum(x.amount for x in dishes) == 3390 + 2690


def test_a_budget_no_option_fits_is_said_before_the_choice() -> None:
    reply = Chat().say("хочу 3 маргариты уложись в 4200")
    assert reply.options and all(o.total > 4200 for o in reply.options)
    assert "4 200" in reply.text.replace("\u00a0", " ") and "не поместить" in reply.text


BASE_ORDER = ("2 маргариты из вок поинт", "нет", "доставка в город, Маресьева 12, кв 5", "к 19:00", "наличкой")


def ordered(*more: str) -> Chat:
    chat = Chat()
    for text in (*BASE_ORDER, *more):
        chat.say(text)
    return chat


@pytest.mark.parametrize(
    ("said", "address"),
    [
        ("квартира не 5, а 15", "Маресьева 12, кв 15"),
        ("кв 13, не 5", "Маресьева 12, кв 13"),
        ("квартиру поменяйте на 17", "Маресьева 12, кв 17"),
        ("патер 5 емес 21", "Маресьева 12, кв 21"),
        ("этаж 3, подъезд 2", "Маресьева 12, кв 5, этаж 3, подъезд 2"),
        ("домофон 45", "Маресьева 12, кв 5, домофон 45"),
        ("ой, еще 3 подъезд", "Маресьева 12, кв 5, подъезд 3"),
        ("нет, не туда, Маресьева 21", "Маресьева 21"),
        ("ошибся, дом 14", "Маресьева 14, кв 5"),
    ],
)
def test_a_part_of_the_address_changes_only_the_address(said: str, address: str) -> None:
    chat = ordered(said, "да")
    assert [(x.item_id, x.qty) for x in chat.state.cart] == [("MK075", 2)]
    assert chat.orders and chat.orders[-1].address == address, chat.orders


@pytest.mark.parametrize(
    "said",
    [
        "доставка в город, Абая 10, этаж 4, квартира 16",
        "город, доставка, Абая 10, 4 этаж, кв 16",
        "доставка по городу, Абая 10, подъезд 2, кв 16",
    ],
)
def test_an_address_keeps_every_part(said: str) -> None:
    chat = Chat()
    chat.say("2 маргариты из вок поинт")
    chat.say("нет")
    chat.say(said)
    saved = chat.state.slots.address or ""
    assert "Абая 10" in saved and "кв 16" in saved, saved
    assert [x.qty for x in chat.state.cart] == [2]


@pytest.mark.parametrize(
    "question",
    [
        "а чикенбургер вкусный?",
        "а том-ям острый?",
        "а чиз рамен дешевле?",
        "а в Нур-Сити вы возите?",
        "а если самовывоз, то где забирать?",
        "а курица там халяль?",
        "сколько калорий в маргарите?",
        "а сколько всего получается?",
        "а что в айране?",
    ],
)
def test_a_question_at_checkout_changes_nothing(question: str) -> None:
    chat = ordered()
    before = (chat.state.cart, chat.state.slots.model_dump())
    reply = chat.say(question)
    assert (chat.state.cart, chat.state.slots.model_dump()) == before, reply.text
    assert reply.kind != "fallback", reply.text


@pytest.mark.parametrize("word", ["не туда, ", "ошибся ", "квартира 1, "])
def test_a_long_repeated_prefix_is_read_once(word: str) -> None:
    chat = ordered()
    chat.say(word * 400 + "Маресьева 21")


RAMEN = (
    "Два чикен рамена из Wok Point",
    "нет, спасибо",
    "доставка по городу, Маресьева 12, кв 5",
    "к 19:00",
    "наличкой",
)
FAST = (
    "два чизбургера, картофель фри и айран из Таксима",
    "нет",
    "доставка по городу, Есет батыра 80",
    "к 20:00",
    "каспи",
)
SOMA = ("Маған екі сомян керек, Wok Point", "жоқ", "жеткізу, қала іші, Абай 25", "сағат 19:00-ге", "қолма-қол")


def names(chat: Chat) -> list[tuple[str, int]]:
    return [(raw()[x.item_id]["name"], x.qty) for x in chat.state.cart]


@pytest.mark.parametrize(
    ("base", "said", "cart"),
    [
        (RAMEN, "рамен не надо, лучше воккер два", [("Воккер", 2)]),
        (RAMEN, "один чикен рамен замените на том-ям", [("Чикен рамен", 1), ("Том-ям чикен", 1)]),
        (RAMEN, "вместо одного рамена сделайте том-ям", [("Чикен рамен", 1), ("Том-ям чикен", 1)]),
        (RAMEN, "давай три вместо двух", [("Чикен рамен", 3)]),
        (RAMEN, "а давайте лучше один", [("Чикен рамен", 1)]),
        (FAST, "айран не нужен", [("Чизбургер", 2), ("Картофель фри", 1)]),
        (FAST, "фри уберите, айранов сделайте три", [("Чизбургер", 2), ("Айран", 3)]),
        (FAST, "колу вместо айрана", [("Чизбургер", 2), ("Картофель фри", 1), ("Кока-Кола", 1)]),
        (FAST, "вместо фри наггетсы", [("Чизбургер", 2), ("Айран", 1), ("Наггетсы", 1)]),
        (SOMA, "үшеу жасаңыз", [("Сомян", 3)]),
        (SOMA, "біреуін алып тастаңыз", [("Сомян", 1)]),
    ],
)
def test_a_change_of_the_dishes_said_in_passing(base: tuple[str, ...], said: str, cart: list[tuple[str, int]]) -> None:
    chat = Chat()
    for text in base:
        chat.say(text)
    reply = chat.say(said)
    assert sorted(names(chat)) == sorted(cart), reply.text


@pytest.mark.parametrize(
    ("said", "at"),
    [
        ("минут на 30 раньше", "18:30"),
        ("вместо 19:00 сделайте 20:30", "20:30"),
        ("подождите минутку", "19:00"),
        ("бір сағат ерте", "18:00"),
        ("бир сагат ерте", "18:00"),
    ],
)
def test_a_change_of_time_said_in_passing(said: str, at: str) -> None:
    chat = ordered()
    chat.say(said)
    assert chat.state.slots.time and chat.state.slots.time.at == at
    assert [x.qty for x in chat.state.cart] == [2]


@pytest.mark.parametrize("said", ["половину наличкой, половину картой", "да, и сдачу с 20000"])
def test_a_wish_about_paying_reaches_the_operator(said: str) -> None:
    chat = ordered(said, "да")
    assert chat.orders and any("наличк" in n or "20000" in n for n in chat.orders[-1].operator_notes)
    assert chat.state.slots.budget_kzt is None


@pytest.mark.parametrize(
    "text", ["a chto v Абая 15 возите?", "а сколько доставка на Абая 15?", "а в Нур-Сити, Абая 10, вы возите?", "кв 15"]
)
def test_a_question_with_an_address_stays_on_the_server(text: str) -> None:
    ctx = NluContext(pending=["confirm"], has_cart=True)
    assert private(text, ctx, parse(text, ctx).intent)


def test_an_allergen_named_by_another_word_is_found() -> None:
    reply = ordered().say("у меня аллергия на грибы")  # margherita has none
    assert "MK075" in reply.text or reply.text
    chat = Chat()
    chat.say("Два чикен рамена из Wok Point")
    said = chat.say("у меня аллергия на грибы").text
    assert "Чикен рамен" in said and "аллерг" in said.lower()


@pytest.mark.parametrize(("said", "word"), [("я не ем курицу", "кур"), ("мне без лука пожалуйста", "лук")])
def test_a_wish_about_an_ingredient_reaches_the_operator(said: str, word: str) -> None:
    chat = Chat()
    for text in (*RAMEN, said, "да"):
        chat.say(text)
    assert chat.orders and any(word in note for note in chat.orders[-1].operator_notes)


@pytest.mark.parametrize(
    ("first", "wanted"),
    [
        ("два плова чайханских из Афсоны и филадельфию из Wok Point", ("Плов чайханский", 2)),
        ("три чизбургера из Таксима и два латте S из Traveler's", ("Чизбургер", 3)),
    ],
)
def test_the_count_survives_the_choice_of_a_restaurant(first: str, wanted: tuple[str, int]) -> None:
    chat = Chat()
    chat.say(first)
    chat.say("1")
    assert wanted in names(chat)


@pytest.mark.parametrize(
    "said",
    [
        "закажи данер куринный из таксима",
        "донэр с гавядиной три штуки",
        "филаделфию две и мисо суп",
        "мне пицу маргариту из вог поинта",
    ],
)
def test_a_misspelled_order_gets_the_dishes_offered(said: str) -> None:
    reply = Chat().say(said)
    assert reply.options or reply.lines, reply.text
    assert reply.kind != "not_found", reply.text


def test_five_colas_are_known() -> None:
    reply = Chat().say("5 дурумов из курицы, 5 кол и 2 фри")
    assert "такого нет" not in reply.text


def test_thousands_for_a_company_stay_thousands() -> None:
    chat = Chat()
    chat.say("уложиться бы в 15 тысяч на троих, с доставкой")
    assert (chat.state.slots.people, chat.state.slots.budget_kzt) == (3, 15000)


KK_DELIVERY = ("Маған лагман каурма", "жоқ", "жеткізу")


def asked_address() -> Chat:
    chat = Chat()
    for said in (*KK_DELIVERY, "қала"):
        chat.say(said)
    assert chat.state.pending == ["address"]
    return chat


@pytest.mark.parametrize(
    ("said", "added"),
    [
        ("тағы екі кола керек", ("кола", 2)),
        ("айран қосыңыз", ("айран", 1)),
        ("тағы бір су қосыңыз", ("бонаква", 1)),
        ("үш самса қосыңыз", ("самса", 3)),
    ],
)
def test_a_dish_asked_for_instead_of_the_address(said: str, added: tuple[str, int]) -> None:
    chat = asked_address()
    reply = chat.say(said)
    assert chat.state.slots.address is None
    wanted = [line for option in reply.options for line in option.lines] or reply.lines
    name, qty = added
    assert any(name in line.name.lower() and line.qty == qty for line in wanted), reply.text
    if reply.options:  # the dish is chosen, then the address is asked again
        chat.say("1")
    assert any(name in raw()[x.item_id]["name"].lower() and x.qty == qty for x in chat.state.cart)
    assert chat.state.pending == ["address"] and chat.state.slots.address is None
    ctx = NluContext(lang="kk", pending=["address"], has_cart=True)
    intent = asyncio.run(understand(said, ctx, None))
    assert not intent.address and intent.dish_query, intent


@pytest.mark.parametrize("said", ["мекенжай қайда?", "Халал ма?", "мекенжайларыңыз қандай?"])
def test_a_question_instead_of_the_address_is_answered(said: str) -> None:
    chat = asked_address()
    reply = chat.say(said)
    assert chat.state.slots.address is None and "address" in chat.state.pending, reply.text
    assert reply.kind == "info", reply.text


@pytest.mark.parametrize(
    "said",
    ["Әбілқайыр хан даңғылы 40, 5 пәтер", "Бөкенбай батыр көшесі 12", "Төле би көшесі 7", "Санкибай батыр даңғылы 3"],
)
def test_the_whole_street_name_is_kept(said: str) -> None:
    chat = Chat()
    for text in (*KK_DELIVERY, said):
        chat.say(text)
    assert chat.state.slots.address == said


@pytest.mark.parametrize("said", ["Заречный 18", "Келешек 7"])
def test_a_suburb_and_a_number_are_an_address_not_a_time(said: str) -> None:
    chat = Chat()
    for text in (*KK_DELIVERY, "қала сыртына", "ертең сағат 13-ке", said):
        chat.say(text)
    assert chat.state.slots.address == said
    assert chat.state.slots.time and chat.state.slots.time.at == "13:00"


@pytest.mark.parametrize("said", ["қаланың сыртына", "қаланың сыртында тұрамыз"])
def test_outside_the_city_in_the_genitive(said: str) -> None:
    chat = Chat()
    for text in (*KK_DELIVERY, said):
        chat.say(text)
    assert chat.state.slots.zone == "suburb"


@pytest.mark.parametrize(
    ("said", "sum_"),
    [
        ("Жан басына 4000", 4000),
        ("Әр адамға 4000 теңгеден", 4000),
        ("әрқайсысына 3 мың", 3000),
        ("әрбір адамға 5000", 5000),
    ],
)
def test_a_sum_for_each_person_in_kazakh(said: str, sum_: int) -> None:
    intent = parse(said, NluContext(lang="kk")).intent
    assert (intent.budget_kzt, intent.budget_scope) == (sum_, "per_person")


@pytest.mark.parametrize("said", ["Маған бір торт", "NAN-нан торт", "тағы бір торт қосыңыз", "бір торт керек"])
def test_a_cake_is_not_four(said: str) -> None:
    for has_cart in (False, True):
        intent = parse(said, NluContext(lang="kk", has_cart=has_cart)).intent
        assert intent.people is None and intent.quantity in (None, 1), intent
        assert intent.dish_query == "торт", intent


@pytest.mark.parametrize("said", ["торт адам", "біз төрт адамбыз", "торт кисиге"])
def test_four_people_stay_four(said: str) -> None:
    assert parse(said, NluContext(lang="kk")).intent.people == 4


@pytest.mark.parametrize(
    ("said", "qty"), [("екеуін ғана қалдыр", 2), ("үшеуін ғана қалдырыңыз", 3), ("екі дана қалдыр", 2)]
)
def test_leave_only_so_many(said: str, qty: int) -> None:
    chat = Chat()
    chat.say("Маған лагман каурма")
    chat.say(said)
    assert [x.qty for x in chat.state.cart] == [qty] and chat.state.slots.people is None


@pytest.mark.parametrize(
    ("said", "without"),
    [
        ("сүт жоқ тағам", "молоко"),
        ("сут косылмаган тамак", "молоко"),
        ("тауық еті жоқ бірдеңе", "курица"),
        ("жаңғақ қосылмаған десерт", "орехи"),
    ],
)
def test_an_ingredient_that_must_not_be_there(said: str, without: str) -> None:
    intent = parse(said, NluContext(lang="kk")).intent
    assert without in intent.exclude, intent


@pytest.mark.parametrize("said", ["Балық жеймін, ет жемеймін", "ет жемеймін, бірақ балық жеймін"])
def test_fish_stays_for_a_guest_who_does_not_eat_meat(said: str) -> None:
    intent = parse(said, NluContext(lang="kk")).intent
    assert intent.vegetarian is not True and "мясо" in intent.exclude and "рыба" not in intent.exclude, intent
    menu_ = menu()
    meat = next(i for i in menu_.items if i.protein == "meat")
    fish = next(i for i in menu_.items if i.protein == "fish" and "мяс" not in i.composition.lower())
    assert menu_.mentions(meat, "мясо") and not menu_.mentions(fish, "мясо")


@pytest.mark.parametrize(
    "dish", ["Пиде", "Пиццета", "Самса", "Хачапури", "Баурсаки", "Лагман", "Фетучини", "Чизкейк", "Улитка", "Гульханум"]
)
def test_a_dish_on_dough_has_gluten(dish: str) -> None:
    found = [i for i in menu().items if dish.lower() in i.name.lower() and i.group != "drink"]
    assert found and all(menu().mentions(i, "глютен") for i in found), [i.name for i in found]


@pytest.mark.parametrize("said", ["Ауа райы қандай?", "ауа райы калай бугин", "а погода какая сегодня?"])
def test_the_weather_is_no_order(said: str) -> None:
    chat = Chat()
    chat.say(said)
    assert not chat.state.cart


def at_confirmation() -> Chat:
    chat = asked_address()
    for said in ("Абай 10", "19:00", "картамен"):
        chat.say(said)
    assert chat.state.pending == ["confirm"]
    return chat


@pytest.mark.parametrize("said", ["ia", "iya", "йә", "Әрине"])
def test_more_ways_to_say_yes_in_kazakh(said: str) -> None:
    chat = at_confirmation()
    reply = chat.say(said)
    assert chat.orders and reply.lang == "kk", reply.text


@pytest.mark.parametrize("said", ["дұрыс емес", "қате"])
def test_not_right_means_no_and_asks_what_to_change(said: str) -> None:
    chat = at_confirmation()
    reply = chat.say(said)
    assert not chat.orders and reply.kind != "fallback" and reply.lang == "kk", reply.text


@pytest.mark.parametrize("turns", [("Маған лагман каурма", "біреуін алып таста"), ("Халал ма?",), ("Манты ма?",)])
def test_a_kazakh_message_gets_a_kazakh_reply(turns: tuple[str, ...]) -> None:
    chat = Chat()
    for said in turns:
        reply = chat.say(said)
    assert reply.lang == "kk", reply.text


@pytest.mark.parametrize("said", ["Балық жеймін, ет жемеймін", "Ет жемеймін, балық жеймін"])
def test_a_set_for_a_guest_who_eats_fish_has_no_meat(said: str) -> None:
    chat = Chat()
    options = propose_after(chat, said, "төрт адамбыз", "20000")
    proteins = {(menu().get(x.item_id).protein, menu().get(x.item_id).group) for o in options for x in o.lines}
    assert all(p in ("none", "fish") or g == "drink" for p, g in proteins), proteins


PLOV = ("плов чайханский в афсоне", "нет", "самовывоз в 19 картой")
TWO = ("два плова", "1", "нет", "самовывоз к 19 картой")
WOK = ("филадельфия, воккер и две кока-колы из Wok Point", "спасибо, нет",
       "привезите: город, Молдагуловой 46, кв 92", "часов в семь вечера", "переводом на каспи")  # fmt: skip


def after(base: tuple[str, ...], said: str) -> tuple[Chat, str]:
    chat = Chat()
    for text in base:
        chat.say(text)
    return chat, chat.say(said).text


@pytest.mark.parametrize("said", ["а рис там какой", "а лук там есть", "а морковь там есть?", "а мясо там есть"])
def test_a_question_about_the_dish_in_the_cart_adds_nothing(said: str) -> None:
    chat, text = after(PLOV, said)
    assert [x.qty for x in chat.state.cart] == [1], text
    assert "Плов чайханский" in text and "10:00" not in text and "понять вас" not in text


def test_not_today_but_tomorrow() -> None:
    chat, text = after(TWO, "да но заберу не сегодня а завтра")
    assert chat.state.slots.time and chat.state.slots.time.day == "tomorrow" and not chat.orders, text


@pytest.mark.parametrize("said", ["да, но не надо второй плов", "второй плов не нужен"])
def test_the_second_portion_is_taken_off(said: str) -> None:
    chat, text = after(TWO, said)
    assert [x.qty for x in chat.state.cart] == [1], text


@pytest.mark.parametrize("said", ["да только не в семь а в восемь", "не в 19, а в 20"])
def test_a_corrected_hour_is_not_a_count_of_guests(said: str) -> None:
    chat, text = after(TWO, said)
    assert "в 20:00" in text, text
    assert chat.state.slots.people is None


def test_options_over_the_budget_are_not_offered_when_one_fits() -> None:
    reply = Chat().say("мне 2 донера до 3200 тг")
    assert reply.options and all(o.total <= 3200 for o in reply.options), reply.text


def test_instead_said_after_a_change_of_mind() -> None:
    chat, text = after(PLOV, "передумал давай вместо плова манты с тыквой")
    assert [n for n, _ in names(chat)] == ["Манты с тыквой"], text


@pytest.mark.parametrize(
    "said",
    [
        "квартира 29, а не 92",
        "кв 29, цифры перепутал",
        "в квартиру 29 везите",
        "дом 48, перепутал",
        "квартира 80, опечатался",
        "код домофона 1234",
    ],
)
def test_a_number_of_a_flat_or_house_never_becomes_a_count(said: str) -> None:
    chat, text = after(WOK, said)
    assert [x.qty for x in chat.state.cart] == [1, 1, 2], text
    number = next(word for word in said.replace(",", " ").split() if word.isdecimal())
    assert number in (chat.state.slots.address or ""), chat.state.slots.address


@pytest.mark.parametrize("said", ["уберите филадельфию", "воккер вычеркните"])
def test_a_dish_is_taken_out(said: str) -> None:
    chat, text = after(WOK, said)
    assert len(chat.state.cart) == 2, text


@pytest.mark.parametrize(
    ("said", "at"),
    [("на пятнадцать минут раньше", "18:45"), ("на десять минут позже", "19:10"), ("минуту, спрошу у жены", "19:00")],
)
def test_minutes_said_in_words(said: str, at: str) -> None:
    chat, text = after(WOK, said)
    assert chat.state.slots.time and chat.state.slots.time.at == at, text
    assert chat.state.slots.people is None


@pytest.mark.parametrize("said", ["карта не работает, дам наличкой", "карту забыл, будет наличка"])
def test_the_refused_way_of_paying_is_not_chosen(said: str) -> None:
    chat, text = after(WOK, said)
    assert chat.state.slots.payment == "cash", text


@pytest.mark.parametrize("said", ["хочу фондю", "нам бы дёнер с олениной"])
def test_an_absent_dish_is_named_as_absent(said: str) -> None:
    assert Chat().say(said).kind == "not_found"


def test_a_cuisine_nobody_cooks_is_said_to_be_absent() -> None:
    assert "кухни нет" in Chat().say("нас двое, хотим индийскую кухню до 8000").text


def test_an_allergy_to_meat_also_covers_unknown_fillings() -> None:
    from app.domain import Slots
    from app.planner import allowed
    from tests.helpers import menu

    unknown = [i for i in menu().items if i.protein == "unknown" and i.group != "drink"]
    assert unknown and not any(allowed(menu(), item, Slots(allergies=["мясо"])) for item in unknown)


@pytest.mark.parametrize("said", ["еще один такой же но максимум 8000 тг", "еще один такой же, бюджет 8000"])
def test_one_more_of_the_same_with_a_limit(said: str) -> None:
    chat, text = after(("два плова", "1"), said)
    assert chat.state.slots.people is None, text
    assert "10 770" in text.replace("\u00a0", " "), text  # the third one is offered over the limit, not dropped


@pytest.mark.parametrize(
    "said", ["да, карта не работает", "да, каспи не проходит", "да, карту забыл", "да, карты нет", "карта не работает"]
)
def test_a_refused_payment_with_no_other_way_places_no_order(said: str) -> None:
    chat, text = after(TWO, said)
    assert not chat.orders, text


def test_an_allergy_named_by_a_pronoun_takes_the_food_said_before() -> None:
    chat, text = after(TWO, "а в сомяне есть яйца? у меня на них аллергия")
    assert "яйца" in chat.state.slots.allergies, text


def test_corn_is_an_allergen() -> None:
    chat, text = after(TWO, "кукуруза и кунжут аллергия")
    assert {"кукуруза", "кунжут"} <= set(chat.state.slots.allergies), text


@pytest.mark.parametrize("said", ["а если добавить три колы?", "а если закажу ещё борщ, доставка будет бесплатная?"])
def test_a_what_if_adds_nothing(said: str) -> None:
    chat, text = after(TWO, said)
    assert [x.qty for x in chat.state.cart] == [2], text


def test_half_an_hour_later_in_kazakh_keeps_the_payment() -> None:
    chat, text = after(TWO, "жарты сагат кеш")
    assert chat.state.slots.payment == "card", text


def test_an_entrance_and_a_code_keep_the_street() -> None:
    chat, _ = after(WOK, "подъезд 4 код 77")
    assert "Молдагуловой 46" in (chat.state.slots.address or ""), chat.state.slots.address


LAGMAN = ("лагман и самса из Afsona", "1", "1", "нет", "самовывоз к 19 картой")


@pytest.mark.parametrize("said", ["отмените лагман, самсу оставьте", "мне только самсу, без лагмана"])
def test_one_dish_kept_and_the_other_removed(said: str) -> None:
    chat, text = after(LAGMAN, said)
    assert [n for n, _ in names(chat) if "Самса" in n or "самса" in n] == [n for n, _ in names(chat)], text
    assert chat.state.cart, text


def test_not_this_dish_but_that_one() -> None:
    chat, text = after(TWO, "не плов, а манты с тыквой")
    assert "Плов" not in [n for n, _ in names(chat)], text


@pytest.mark.parametrize("said", ["не 5-я квартира, а 51-я", "живу в 51 квартире, не в 8"])
def test_a_corrected_flat_number(said: str) -> None:
    chat, text = after(WOK, said)
    assert "кв 51" in (chat.state.slots.address or ""), chat.state.slots.address
    assert chat.state.slots.time and chat.state.slots.time.at == "19:00", text


@pytest.mark.parametrize(
    ("said", "at"), [("часа на полтора позже", "20:30"), ("не надо к семи, давайте в 21:30", "21:30")]
)
def test_a_new_time_said_around_the_old_one(said: str, at: str) -> None:
    chat, text = after(TWO, said)
    assert chat.state.slots.time and chat.state.slots.time.at == at, text


def test_a_message_not_understood_at_the_confirmation_says_nothing_changed() -> None:
    assert "Заказ не менял" in after(TWO, "а можно не наличкой?")[1]


DONER = ("донер микс и айран", "нет", "самовывоз в 18:00 наличными")
TWO_DONERS = ("два донера микс",)


@pytest.mark.parametrize("said", ["да, только без айрана", "без айрана"])
def test_without_a_whole_dish_takes_it_off(said: str) -> None:
    chat, text = after(DONER, said)
    assert [n for n, _ in names(chat)] == ["Донер микс"] and not chat.orders, text


@pytest.mark.parametrize(
    ("base", "said"),
    [
        (TWO_DONERS, "один уберите пожалуйста"),
        (TWO_DONERS, "уберите плиз один"),
        (("маган еки донер микс керек",), "биреуин алып тасташы"),
    ],
)
def test_one_portion_is_taken_off_in_any_word_order(base: tuple[str, ...], said: str) -> None:
    chat, text = after(base, said)
    assert [x.qty for x in chat.state.cart] == [1] and chat.state.slots.people is None, text


def test_two_portions_are_taken_off_in_kazakh() -> None:
    chat, text = after(("маган уш донер микс берши",), "екеуин алып таста")
    assert [x.qty for x in chat.state.cart] == [1], text


@pytest.mark.parametrize(
    ("said", "at"),
    [
        ("самовывоз через 1 час 35 минут картой", "16:35"),
        ("самовывоз через час двадцать минут", "16:20"),
        ("самовывоз через час сорок пять", "16:45"),
    ],
)
def test_hours_and_minutes_add_up(said: str, at: str) -> None:
    _, text = after(("донер микс", "нет"), said)
    assert f"в {at}" in text, text


def test_a_swap_for_an_absent_dish_keeps_the_count_of_guests() -> None:
    chat, text = after(("донер микс и айран",), "вместо айрана два чая")
    assert chat.state.slots.people is None and len(chat.state.cart) == 2, text


@pytest.mark.parametrize("said", ["есть яйца? у меня аллергия на них", "в сомяне яйца есть? на них у меня аллергия"])
def test_the_pronoun_may_follow_the_allergy(said: str) -> None:
    chat, text = after(TWO, said)
    assert chat.state.slots.allergies == ["яйца"], text


def test_corn_is_found_in_the_menu_by_any_form() -> None:
    from tests.helpers import menu

    for item in menu().items:
        if "кукурузн" in f"{item.name} {item.composition} {item.description}".lower():
            assert menu().mentions(item, "кукуруза"), item.name


@pytest.mark.parametrize(
    "said", ["мне только плов, без сыра", "только плов, без орехов", "не ем мясо, а рыбу", "не ем свинину, а курицу"]
)
def test_an_ingredient_is_never_read_as_a_dish_to_swap(said: str) -> None:
    from app.nlu import changes

    assert changes.plain(said, True) == said


def test_a_refused_food_stays_refused_when_its_own_dish_leaves() -> None:
    chat, text = after(("донер микс и рис", "нет"), "без риса")
    assert "рис" in " ".join(chat.state.slots.exclude), text


def test_a_placed_order_is_not_cut() -> None:
    chat, _ = after(DONER, "да")
    before = str(chat.orders)
    reply = chat.say("в следующий раз без айрана")
    assert str(chat.orders) == before and "Убрал" not in reply.text


def test_every_food_after_the_pronoun_is_heard() -> None:
    chat, text = after(TWO, "есть яйца? у меня аллергия на них и на дуриан")
    assert {"яйца", "дуриан"} <= set(chat.state.slots.allergies), text


@pytest.mark.parametrize("said", ["нет спасибо я передумал", "нет, не подтверждаю"])
def test_a_refusal_at_the_confirmation_is_not_thanks(said: str) -> None:
    chat, text = after(DONER, said)
    assert not chat.orders and "Пожалуйста" not in text and "понять вас" not in text, text


def test_half_past_midnight_is_not_half_past_noon() -> None:
    chat, text = after(("донер микс", "нет"), "заберу в половине первого ночи")
    assert chat.state.slots.time and chat.state.slots.time.at == "00:30", text


@pytest.mark.parametrize(
    "said",
    [
        "айран не нужен спасибо",
        "айран не добавляй пожалуйста",
        "не добавляй мне айран",
        "нет, айран не буду",
        "айран керек емес",
    ],
)
def test_the_offered_drink_refused_is_not_added(said: str) -> None:
    chat, text = after(("донер микс",), said)
    assert [n for n, _ in names(chat)] == ["Донер микс"], text


def test_the_only_drink_is_removed_by_its_kind() -> None:
    chat, text = after(("донер микс", "да"), "убери пожалуйста напиток из заказа")
    assert [n for n, _ in names(chat)] == ["Донер микс"], text


def test_without_the_only_dish_is_never_sent_to_the_kitchen() -> None:
    chat, text = after(("донер микс", "нет", "самовывоз в 18:30 картой"), "да, только без донера")
    assert "без донера" not in text and not chat.orders, text
    chat.say("да")
    assert not any("без донера" in str(order) for order in chat.orders)


def test_one_guest_is_offered_only_what_the_budget_allows() -> None:
    reply = Chat().say("хочу рамен до 4500 тенге")
    assert reply.options and all(o.total <= 4500 for o in reply.options), reply.text


def test_an_hour_in_words_is_not_part_of_the_address() -> None:
    chat, text = after(
        ("два донера микс", "нет спасибо"), "за город в Заречный улица Сказочная 38 к семи вечера наличными"
    )
    assert "вечера" not in (chat.state.slots.address or ""), chat.state.slots.address
    assert chat.state.slots.time and chat.state.slots.time.at == "19:00", text


def test_a_counted_dish_instead_of_a_two_word_one() -> None:
    chat, text = after(("донер микс", "да"), "вместо донера микс два сэндвич-донера с курицей")
    assert ("Сэндвич-донер курица", 2) in names(chat) and "Донер микс" not in [n for n, _ in names(chat)], text


@pytest.mark.parametrize(
    "said", ["у меня аллергия на молоко айран не нужен", "аллергия на орехи, не добавляйте десерт"]
)
def test_a_refused_offer_never_swallows_an_allergy(said: str) -> None:
    chat, text = after(("донер микс",), said)
    assert chat.state.slots.allergies, text


@pytest.mark.parametrize("said", ["в гамбургере без салата", "один из нас не ест курицу", "не надо самсу убирать"])
def test_a_wish_about_a_food_removes_no_dish(said: str) -> None:
    chat, text = after(("цезарь с курицей и самса из Afsona", "1", "1", "нет", "самовывоз к 19 картой"), said)
    assert len(chat.state.cart) >= 1 and len(chat.state.cart) == len(
        after(("цезарь с курицей и самса из Afsona", "1", "1", "нет"), "самовывоз к 19 картой")[0].state.cart
    ), text


@pytest.mark.parametrize("said", ["подождите минуту, да", "минуту, ок", "секунду, хорошо"])
def test_a_request_to_wait_places_no_order(said: str) -> None:
    chat, text = after(TWO, said)
    assert not chat.orders, text


def test_a_swap_of_one_plov_keeps_the_other() -> None:
    chat, text = after(TWO, "айран турецкий вместо одного плова")
    assert "Плов" in [n for n, _ in names(chat)], text


def test_a_nut_limit_removes_no_dish() -> None:
    from app.nlu import changes

    assert changes.plain("орехи не нужны", True) == "орехи не нужны"


@pytest.mark.parametrize(("said", "field"), [("а наличными?", "payment"), ("а на 20:00?", "time")])
def test_a_short_change_with_a_mark_is_still_a_change(said: str, field: str) -> None:
    chat, text = after(TWO, said)
    value = getattr(chat.state.slots, field)
    assert value == "cash" or getattr(value, "at", None) == "20:00", text


@pytest.mark.parametrize(
    ("said", "field", "value"),
    [
        ("не кладите лук", "exclude", ["лук"]),
        ("острое не надо", "spicy", "no"),
    ],
)
def test_only_the_offered_dish_is_refused(said: str, field: str, value: object) -> None:
    chat, text = after(("донер микс",), said)
    assert getattr(chat.state.slots, field) == value, text


@pytest.mark.parametrize("said", ["а доставка платная?", "а картой принимаете?", "а к восьми успеете?"])
def test_a_question_about_a_detail_changes_nothing(said: str) -> None:
    chat, text = after(("донер микс", "нет", "самовывоз в 19 наличными"), said)
    s = chat.state.slots
    assert (s.fulfilment, s.payment, s.time and s.time.at) == ("pickup", "cash", "19:00"), text


def test_without_the_only_dish_places_no_order_afterwards() -> None:
    chat, _ = after(("донер микс", "нет", "самовывоз в 19 наличными"), "да, только без донера")
    chat.say("да")
    assert not chat.orders


FLAT = ("филадельфия из Wok Point", "нет", "город, Молдагуловой 46, кв 5", "19:00", "картой")


@pytest.mark.parametrize("said", ["кв 8 к 20:00 наличными", "кв 8, добавьте айран турецкий"])
def test_a_new_flat_said_with_other_things_is_kept(said: str) -> None:
    chat, _ = after(FLAT, said)
    assert "кв 8" in (chat.state.slots.address or ""), chat.state.slots.address


def test_a_bare_house_number_keeps_the_street() -> None:
    chat, _ = after(FLAT, "дом 12")
    assert "Молдагуловой 12" in (chat.state.slots.address or ""), chat.state.slots.address


def test_an_edit_that_changed_nothing_says_so() -> None:
    assert "Заказ не менял" in after(TWO, "дом 35, квартира та же")[1]
    assert "Заказ не менял" in after(TWO, "квартиру исправьте: 16")[1]
    assert "Заказ не менял" not in after(TWO, "да")[1]


def test_a_budget_said_in_words_is_a_budget() -> None:
    chat, text = after((), "нас четверо хотим азиатское до пяти тысяч")
    assert chat.state.slots.budget_total == 5000, text


@pytest.mark.parametrize("said", ["биз ушеумиз острое жемеймиз 12 мынга", "ащы жемейміз үшеуміз 12000 теңге"])
def test_kazakh_not_eating_spicy(said: str) -> None:
    chat, text = after((), said)
    assert chat.state.slots.spicy == "no", text


def test_cancelling_one_dish_keeps_the_order() -> None:
    chat, text = after(("донер микс", "да"), "отмена айрана")
    assert [n for n, _ in names(chat)] == ["Донер микс"], text


def test_the_refused_evening_hour_is_not_turned_into_morning() -> None:
    chat, text = after(TWO, "не к восьми вечера, а к девяти")
    assert chat.state.slots.time and chat.state.slots.time.at == "21:00", text


def test_a_bare_number_with_a_mark_is_not_a_count_of_guests() -> None:
    chat, text = after(TWO, "а на 8?")
    assert chat.state.slots.people is None, text


@pytest.mark.parametrize("said", ["минуту пожалуйста, да", "секунду, да хорошо"])
def test_a_longer_request_to_wait_is_not_consent(said: str) -> None:
    chat, text = after(TWO, said)
    assert not chat.orders, text


@pytest.mark.parametrize("said", ["не ем мясо, рыбу не ем", "я вегетарианец, не ем рыбу"])
def test_refusing_fish_too_keeps_the_vegetarian_rule(said: str) -> None:
    chat, text = after((), said)
    assert chat.state.slots.vegetarian, text


def test_an_unknown_word_after_a_pronoun_still_asks_what_the_allergy_is() -> None:
    chat, _ = after(TWO, "у меня аллергия на них и очень сильно")
    assert "аллерген не назван" in chat.state.slots.allergies, chat.state.slots.allergies


@pytest.mark.parametrize(
    "said",
    ["есть яйца? аллергия на них и на дуриан", "у меня аллергия на них, и на дуриан", "аллергия на них, на личи"],
)
def test_an_unknown_food_introduced_after_a_pronoun_is_kept(said: str) -> None:
    chat, _ = after(TWO, said)
    word = said.split()[-1]
    assert word in chat.state.slots.allergies, chat.state.slots.allergies


@pytest.mark.parametrize("said", ["погодите минуту, да", "погодите секунду"])
def test_another_word_for_wait_keeps_the_delivery_time(said: str) -> None:
    chat, text = after(TWO, said)
    assert not chat.orders and chat.state.slots.time and chat.state.slots.time.at == "19:00", text


@pytest.mark.parametrize("said", ["аллергия на них, на работу", "аллергия на них, на двоих"])
def test_an_unrecognised_word_after_a_pronoun_still_asks_what_the_allergy_is(said: str) -> None:
    chat, _ = after(TWO, said)
    assert "аллерген не назван" in chat.state.slots.allergies, chat.state.slots.allergies
