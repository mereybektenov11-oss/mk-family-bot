"""Questions about the guest's own order, and "wait a moment": neither changes the state."""

import asyncio

import pytest

from app import engine, nlu
from app.domain import Reply
from app.nlu import talk as nlu_talk
from tests.helpers import NOW, Chat, cart_chat, check_reply, menu

DONER = next(i.id for i in menu().items if "донер" in i.name.lower())


def ask(chat: Chat, text: str) -> Reply:
    intent = asyncio.run(nlu.understand(text, nlu.context(menu(), chat.state), None))
    result = engine.step(menu(), chat.state, intent, NOW)
    chat.state = result.state
    assert result.order is None
    check_reply(result.reply, chat.state)
    return result.reply


def confirmed() -> Chat:
    chat = cart_chat((DONER, 1), fulfilment="pickup", payment="card", time={"asap": True})
    chat.say("оформляем")
    chat.say("да")
    assert chat.state.stage == "handed_off"
    chat.state.last_order_number = 1001
    return chat


@pytest.mark.parametrize(
    "text",
    [
        "с какого заведения заказан донер?",
        "из какого ресторана донер",
        "что я заказал?",
        "что у меня в заказе?",
        "сколько стоит мой заказ?",
        "где забрать?",
        "где забрать заказ",
        "когда будет готово?",
        "менің тапсырысым қандай?",
    ],
)
def test_question_about_a_confirmed_order_is_answered_from_it(text: str) -> None:
    chat = confirmed()
    before = chat.state.model_dump()
    reply = ask(chat, text)
    assert chat.state.quote is not None
    assert chat.state.quote.restaurant in reply.text
    assert menu().get(DONER).name in reply.text
    assert "1001" in reply.text
    assert chat.state.model_dump() | {"lang": "ru"} == before


def test_question_about_the_cart_before_confirmation() -> None:
    chat = cart_chat((DONER, 2))
    before = chat.state.model_dump()
    reply = ask(chat, "с какого заведения донер?")
    assert menu().get(DONER).restaurant in reply.text
    assert reply.total == 2 * menu().get(DONER).price_kzt
    assert chat.state.model_dump() | {"lang": "ru"} == before


@pytest.mark.parametrize(
    "text", ["сейчас скажу", "Щас скажу", "подожди", "минутку", "секунду", "дай подумать", "қазір айтамын"]
)
def test_wait_is_acknowledged_and_nothing_changes(text: str) -> None:
    chat = cart_chat((DONER, 1))
    chat.state.pending = ["fulfilment"]
    before = chat.state.model_dump()
    reply = ask(chat, text)
    assert reply.kind == "info" and reply.data["wait"]
    assert chat.state.model_dump() | {"lang": "ru"} == before


@pytest.mark.parametrize(
    "text",
    [
        "хочу донер",
        "самовывоз сейчас картой",
        "сейчас скажу адрес: ул. Примерная 5",
        "сколько стоит донер?",
        "что у вас есть?",
    ],
)
def test_other_phrases_are_not_taken(text: str) -> None:
    intent = asyncio.run(nlu.understand(text, nlu.context(menu(), confirmed().state), None))
    assert intent.inquiry not in ("wait", "my_order")


def test_without_an_order_the_question_is_read_as_before() -> None:
    chat = Chat()
    intent = asyncio.run(nlu.understand("из какого ресторана донер", nlu.context(menu(), chat.state), None))
    assert intent.inquiry != "my_order"


@pytest.mark.parametrize(
    "text",
    [
        "Давай еще что-то купим.",
        "давайте ещё что-нибудь закажем",
        "хочу ещё что-то добавить",
        "а давай ещё возьмём",
        "тағы бірдеңе алайық",
        "давай докупим что-то",
    ],
)
def test_a_wish_to_buy_more_is_not_taken_for_an_address(text: str) -> None:
    chat = cart_chat((DONER, 1), fulfilment="delivery", zone="city", payment="card")
    chat.say("оформляем")
    if chat.state.pending == ["upsell"]:
        chat.say("нет")
    assert chat.state.pending[:1] == ["address"]
    cart = chat.state.cart
    reply = ask(chat, text)
    assert chat.state.slots.address is None
    assert chat.state.cart == cart
    assert "Что добавить" in reply.text or "Не қосайық" in reply.text


@pytest.mark.parametrize("text", ["Абая 15", "давайте на Абая 15", "ещё раз: Достык, дом пять", "микрорайон Самал"])
def test_an_address_is_still_an_address(text: str) -> None:
    assert nlu_talk.talk(text, False) is None
    assert nlu_talk.more(text) is False


@pytest.mark.parametrize(
    "text",
    ["кола", "айран", "манты 2", "ещё колу", "и колу ещё", "ещё одну колу", "давайте еще манты", "торт", "возьму колу"],
)
def test_a_dish_named_at_the_address_question_goes_to_the_cart(text: str) -> None:
    chat = cart_chat((DONER, 1), fulfilment="delivery", zone="city", payment="card")
    chat.say("оформляем")
    if chat.state.pending == ["upsell"]:
        chat.say("нет")
    assert chat.state.pending[:1] == ["address"]
    reply = ask(chat, text)
    assert chat.state.slots.address is None
    assert reply.options or len(chat.state.cart) == 2


@pytest.mark.parametrize(
    "text", ["Туран 37", "Манаса 12", "Самал 5", "Самал-2", "Самал 2 15", "Шелковый путь 5", "Ташкент 5", "Береке 5"]
)
def test_a_street_that_shares_its_name_with_a_dish_stays_an_address(text: str) -> None:
    chat = cart_chat((DONER, 1), fulfilment="delivery", zone="city", payment="card")
    chat.say("оформляем")
    if chat.state.pending == ["upsell"]:
        chat.say("нет")
    cart = chat.state.cart
    ask(chat, text)
    assert chat.state.slots.address == text
    assert chat.state.cart == cart


def at_the_address_question(*more_lines: tuple[str, int]) -> Chat:
    chat = cart_chat((DONER, 1), *more_lines, fulfilment="delivery", zone="city", payment="card")
    chat.say("оформляем")
    if chat.state.pending == ["upsell"]:
        chat.say("нет")
    return chat


COLA = next(i.id for i in menu().items if "кола" in i.name.lower())


@pytest.mark.parametrize("text", ["не надо колу", "кола нет", "колу убери", "без колы", "кола не надо"])
def test_a_refused_dish_leaves_the_cart_and_is_not_the_address(text: str) -> None:
    chat = at_the_address_question((COLA, 1))
    ask(chat, text)
    assert chat.state.slots.address is None
    assert [line.item_id for line in chat.state.cart] == [DONER]
    assert chat.state.pending[:1] == ["address"]


@pytest.mark.parametrize(
    "text", ["манты где", "а манты есть?", "чай, да", "давай что-нибудь ещё к чаю", "манты не хочу"]
)
def test_talk_of_dishes_is_not_the_address(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None
    assert chat.state.cart[0].item_id == DONER


def test_two_teas_are_two_dishes_not_two_guests() -> None:
    chat = at_the_address_question()
    reply = ask(chat, "два чая")
    assert chat.state.slots.people is None
    assert reply.options or sum(line.qty for line in chat.state.cart) == 3


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("убери 1 колу", 2),
        ("убери одну колу", 2),
        ("нет, колу", 3),
        ("нет, давайте колу", 3),
        ("нет, хочу колу", 3),
        ("нет, 2 колы", 3),
        ("не колу, а фанту", 3),
        ("кола есть?", 3),
        ("надо колу?", 3),
        ("нет колу", 3),
        ("нет - колу", 3),
        ("хочу ещё колу", 4),
        ("надо ещё колу", 4),
        ("нужно ещё 2 колы", 5),
        ("кола 20:00", 3),
        ("кола к 19:30", 3),
    ],
)
def test_an_unclear_message_never_empties_the_cart(text: str, left: int) -> None:
    chat = at_the_address_question((COLA, 3))
    ask(chat, text)
    assert chat.state.slots.address is None
    assert sum(line.qty for line in chat.state.cart if line.item_id == COLA) == left


@pytest.mark.parametrize("text", ["кока-кола", "кока-колу", "2 кока-колы", "айран и кока-кола"])
def test_a_hyphenated_drink_is_not_the_address(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None


@pytest.mark.parametrize(
    "text",
    ["привет", "здравствуйте", "не знаю адрес", "что у вас вкусного", "а вы в Косшы возите?", "без лука пожалуйста"],
)
def test_chatter_at_the_address_question_is_not_the_address(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None


def test_an_allergy_said_at_the_address_question_is_kept() -> None:
    chat = at_the_address_question()
    ask(chat, "у меня аллергия на орехи")
    assert chat.state.slots.address is None
    assert chat.state.slots.allergies


@pytest.mark.parametrize("text", ["ЖК Нурсая", "гостиница Думан", "улица Достык, что у почты"])
def test_a_place_without_a_number_is_an_address(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address == text


@pytest.mark.parametrize("text", ["где мой заказ", "а где мой заказ?", "долго ещё?", "номер заказа какой"])
def test_more_questions_about_a_confirmed_order(text: str) -> None:
    chat = confirmed()
    reply = ask(chat, text)
    assert "1001" in reply.text


@pytest.mark.parametrize("text", ["убери всё", "удалите всё"])
def test_remove_everything_empties_the_cart(text: str) -> None:
    chat = cart_chat((DONER, 1))
    intent = asyncio.run(nlu.understand(text, nlu.context(menu(), chat.state), None))
    assert engine.step(menu(), chat.state, intent, NOW).state.cart == []


@pytest.mark.parametrize(
    ("text", "address"),
    [
        ("Здравствуйте, ЖК Инфинити", "ЖК Инфинити"),
        ("привет жк Инфинити", "жк Инфинити"),
        ("Добрый вечер, ТЦ Керуен", "ТЦ Керуен"),
    ],
)
def test_a_place_said_with_other_words_is_still_the_address(text: str, address: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address == address


def test_a_cancellation_beside_a_place_cancels() -> None:
    chat = at_the_address_question()
    ask(chat, "ЖК Лея, отмена")
    assert chat.state.stage == "cancelled"


@pytest.mark.parametrize("text", ["бц закрыт, давайте отменим", "отель не подскажу"])
def test_a_remark_about_a_place_is_not_the_address(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None


@pytest.mark.parametrize(
    "text", ["адрес потом скажу", "адрес позже", "улица какая?", "а на улицу Иманова везёте?", "кола холодная?"]
)
def test_a_question_or_a_later_address_saves_nothing(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None
    assert [line.item_id for line in chat.state.cart] == [DONER]


@pytest.mark.parametrize("text", ["мне айран", "нужен айран", "айран нужен"])
def test_a_drink_asked_for_is_not_the_address(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None


def test_taking_an_ingredient_out_keeps_the_dish() -> None:
    chat = at_the_address_question()
    ask(chat, "убери лук из донера")
    assert [line.item_id for line in chat.state.cart] == [DONER]
    assert chat.state.slots.address is None


@pytest.mark.parametrize("text", ["кола нету", "чай, наверное", "ну такое", "мм ладно", "давайте как обычно"])
def test_an_unclear_message_is_repeated_before_it_becomes_the_address(text: str) -> None:
    chat = at_the_address_question()
    reply = ask(chat, text)
    assert chat.state.slots.address is None
    assert chat.state.pending[:1] == ["address"]
    if chat.state.offered_address:
        assert "Записать адрес" in reply.text
        ask(chat, "да")
        assert chat.state.slots.address == text


def test_an_unclear_address_can_be_refused() -> None:
    chat = at_the_address_question()
    chat.state.offered_address = "на работу"
    ask(chat, "нет")
    assert chat.state.slots.address is None
    assert chat.state.offered_address is None


@pytest.mark.parametrize("text", ["Абая 15", "улица Достык", "ЖК Нурсая"])
def test_a_clear_address_is_not_asked_about(text: str) -> None:
    chat = at_the_address_question()
    reply = ask(chat, text)
    assert chat.state.slots.address == text
    assert "Записать адрес" not in reply.text


@pytest.mark.parametrize(
    "text",
    [
        "ЖК Лея, Сауран 5, кв 12",
        "жк Инфинити, подъезд 3, этаж 7, кв 85",
        "ТЦ Евразия, Петрова 24",
        "гостиница Думан, номер 305",
        "возле Керуена, Достык 9",
        "напротив Байтерека, дом 14, кв 3",
        "Нұрсая тұрғын үйі, 12 пәтер",
    ],
)
def test_a_long_address_is_saved_whole(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address == text


@pytest.mark.parametrize(
    "text",
    ["ЖК Лея, убери колу", "жк Лея, 2 колы", "около часа дня", "возле работы", "нас 5 человек",
     "отель классный у вас", "напротив Хан Шатыра"],
)  # fmt: skip
def test_a_doubtful_message_is_never_saved_silently(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address is None


def test_an_allergy_beside_a_place_is_recorded() -> None:
    chat = at_the_address_question()
    ask(chat, "ЖК Лея, у меня аллергия на орехи")
    assert chat.state.slots.allergies


def test_a_leading_refusal_is_not_part_of_the_address() -> None:
    chat = at_the_address_question()
    ask(chat, "нет, Абая 15")
    assert chat.state.slots.address == "Абая 15"


@pytest.mark.parametrize(
    "text",
    ["Саламатова 12, кв 3", "Саламат Мұқашев көшесі 12", "Приветливая 5, подъезд 2", "Сәлемет 5, 12 пәтер",
     "Саламатова 12", "Мангилик Ел 20", "Мангилик Ел 55/22", "Сарыарка, 12", "Е-10 7"],
)  # fmt: skip
def test_a_street_is_saved_at_once_and_whole(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address == text


@pytest.mark.parametrize("text", ["Абая 15, у меня аллергия на орехи", "ЖК Лея, аллергия на арахис, кв 12"])
def test_an_allergy_said_with_the_address_is_recorded(text: str) -> None:
    chat = at_the_address_question()
    ask(chat, text)
    assert chat.state.slots.address == text
    assert chat.state.slots.allergies
