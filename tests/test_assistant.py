"""Free answers about food: the model talks, the menu gives names and prices, the order never changes."""

import asyncio
from datetime import datetime, timedelta

import pytest

from app import assistant, rules
from app.domain import TZ, Intent, Reply, SessionState
from app.menu import load_menu
from app.nlu import NluContext
from app.service import Bot
from app.store import Store

NOW = datetime(2026, 12, 29, 15, 0, tzinfo=TZ)


class Talking:
    def __init__(self, answer: assistant.Chat | Exception | None = None, action: str = "answer") -> None:
        self.answer = answer
        self.action = action
        self.asked: list[str] = []

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        return Intent.model_validate({"action": self.action})

    async def converse(self, text: str, context: str) -> assistant.Chat:
        self.asked.append(text)
        if isinstance(self.answer, Exception):
            raise self.answer
        assert self.answer is not None
        return self.answer


def talk(provider: Talking, *texts: str) -> tuple[list[Reply], Store]:
    store = Store("sqlite://")
    bot = Bot(load_menu(), store, provider)

    async def run() -> list[Reply]:
        replies = [await bot.handle_message("web", "web:a", text, NOW) for text in texts]
        return [reply for reply in replies if reply]

    return asyncio.run(run()), store


def _state(store: Store) -> SessionState:
    state = store.load_state("web:a")
    assert state
    return state


def chat(reply: str = "Вот он.", *dishes: str, topic: str = "talk") -> assistant.Chat:
    return assistant.Chat.model_validate({"topic": topic, "reply": reply, "dishes": list(dishes)})


def test_a_price_question_is_answered_from_the_menu_and_orders_nothing() -> None:
    item = load_menu().get("MK001")
    replies, store = talk(Talking(chat("Конечно, вот цена.", item.id)), "а один такой почём?")
    assert replies[0].text.startswith("Конечно, вот цена.")
    assert item.name in replies[0].text
    assert replies[0].lines[0].unit_price == item.price_kzt
    state = store.load_state("web:a")
    assert state and not state.cart


@pytest.mark.parametrize("answer", [chat("Стоит 500 тенге."), RuntimeError("down"), chat(topic="order")])
def test_a_written_price_a_failure_or_an_order_keeps_the_usual_reply(answer: assistant.Chat | Exception) -> None:
    replies, _ = talk(Talking(answer), "что лучше?")
    assert "500" not in replies[0].text
    assert not replies[0].data.get("chat")


@pytest.mark.parametrize("text", ["иди нахуй", "вы там охуели", "что за хуйня, бля", "котакбас"])
def test_swearing_gets_a_polite_request_without_the_model(text: str) -> None:
    provider = Talking()
    replies, _ = talk(provider, text)
    assert replies[0].text == assistant.POLITE["ru"]
    assert not provider.asked


@pytest.mark.parametrize("text", ["хлеба дайте", "что за блюдо?", "не употребляю", "оскорбляете", "застрахуйте"])
def test_ordinary_words_are_not_swearing(text: str) -> None:
    assert not assistant.rude(text)


@pytest.mark.parametrize("text", ["а сколько стоит тонер?", "что к нему взять попить"])
def test_questions_without_a_known_dish_reach_the_model(text: str) -> None:
    provider = Talking(chat(), action="info" if "стоит" in text else "answer")
    talk(provider, "1 донер из курицы", text)
    assert provider.asked == [text]


def test_an_address_never_reaches_the_talking_model() -> None:
    provider = Talking(chat())
    talk(provider, "сколько ехать на Абая 15?")
    assert not provider.asked


@pytest.mark.parametrize("text", ["отмените заказ, бля", "у меня аллергия на орехи, сука"])
def test_swearing_with_a_request_is_still_obeyed(text: str) -> None:
    replies, _ = talk(Talking(chat()), "1 донер из курицы", text)
    assert replies[1].text != assistant.POLITE["ru"]


def test_a_question_of_the_model_cannot_take_a_yes() -> None:
    replies, store = talk(Talking(chat("Он сытный. Добавить айран?")), "1 донер из курицы", "он сытный?")
    assert replies[1].data.get("chat")
    assert "Добавить айран" not in replies[1].text
    state = store.load_state("web:a")
    assert state and state.pending


def test_a_free_answer_has_no_buttons_of_an_unasked_question() -> None:
    replies, _ = talk(Talking(chat("Он сытный.")), "1 донер из курицы", "он сытный?")
    assert replies[1].data.get("chat") and not replies[1].buttons


def test_a_diet_said_in_a_question_is_kept() -> None:
    provider = Talking(chat())
    _, store = talk(provider, "что есть без лука?")
    state = store.load_state("web:a")
    assert state and state.slots.exclude and provider.asked


@pytest.mark.parametrize("text", ["можно ещё колу?", "добавьте 2 колы, сколько будет?", "лучше 2 донера"])
def test_an_order_worded_as_a_question_is_not_lost(text: str) -> None:
    provider = Talking(chat())
    _, store = talk(provider, "1 донер из курицы", text)
    state = store.load_state("web:a")
    assert state and sum(line.qty for line in [*state.cart, *state.later]) > 1
    assert not provider.asked


def test_nothing_goes_to_the_talking_model_while_the_address_is_asked() -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", "нет", "доставка", "у мамы на жилгородке, что еще надо?")
    assert not any("жилгородке" in text for text in provider.asked)


@pytest.mark.parametrize("text", ["кто президент америки?", "а из какого ресторана", "он острый?", "спасибо"])
def test_questions_and_chat_are_answered_by_the_model_and_order_nothing(text: str) -> None:
    provider = Talking(chat(), action="add")
    replies, store = talk(provider, "1 донер из курицы", text)
    assert replies[1].data.get("chat")
    state = store.load_state("web:a")
    assert state and [line.qty for line in state.cart] == [1]


@pytest.mark.parametrize(
    "text", ["а десерты есть", "а картой можно платить?", "чем платить можно?", "как погода сегодня"]
)
def test_more_questions_reach_the_model(text: str) -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", "нет", text)
    assert provider.asked[-1:] == [text]


@pytest.mark.parametrize(
    "text", ["в донере есть орехи?", "там свинина есть?", "это без глютена?", "реши задачу, у меня аллергия на мёд"]
)
def test_health_and_ingredients_stay_with_the_engine(text: str) -> None:
    provider = Talking(chat("Орехов нет."))
    replies, _ = talk(provider, "1 донер из курицы", text)
    assert not provider.asked and not replies[1].data.get("chat")


def test_a_health_topic_of_the_model_goes_to_the_engine() -> None:
    replies, _ = talk(Talking(chat(topic="health")), "он мне не навредит?")
    assert not replies[0].data.get("chat")


def test_a_short_answer_to_an_offer_is_not_small_talk() -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", "ладно")
    assert not provider.asked


def test_a_hello_is_answered_with_a_hello() -> None:
    replies, _ = talk(Talking(chat("Чем порадовать?"), action="greet"), "привет")
    assert replies[0].text.startswith("Привет!")


@pytest.mark.parametrize(
    "text",
    ["а можно картой?", "сам приеду, где вы?", "ещё айран, есть?", "сделайте два, сколько выйдет?", "можно побыстрее?"],
)
def test_a_change_worded_as_a_question_reaches_the_engine(text: str) -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", "нет", "доставка", "Абая 15, город", text)
    assert text not in provider.asked


@pytest.mark.parametrize(
    "text",
    [
        "я на жилгородке, сколько доставка?",
        "живу у вокзала, что посоветуете?",
        "сколько стоит доставка до 28 школы?",
        "сколько стоит доставка на 8 марта?",
        "мы на жилгородке, что посоветуете?",
        "я рядом с цумом, долго ждать?",
        "проживаю в авангарде, что вкусного?",
    ],
)
def test_where_the_guest_lives_stays_on_the_server(text: str) -> None:
    class Recording(Talking):
        def __init__(self) -> None:
            super().__init__(chat())
            self.read: list[str] = []

        async def extract(self, said: str, ctx: NluContext) -> Intent:
            self.read.append(said)
            return await super().extract(said, ctx)

    provider = Recording()
    talk(provider, text)
    assert not provider.asked and not provider.read


@pytest.mark.parametrize(
    "text", ["когда приедете на жилгородок возле вокзала", "где рынок, там и мы", "что у вокзала, туда везти?"]
)
def test_a_landmark_at_the_address_step_stays_on_the_server(text: str) -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", "нет", "доставка", "в город", text)
    assert text not in provider.asked


def test_a_greeting_suggests_dishes_to_tap() -> None:
    replies, _ = talk(Talking(action="greet"), "привет")
    assert len(replies[0].lines) == 3
    assert [button.id for button in replies[0].buttons] == [line.name for line in replies[0].lines]


def test_an_order_for_in_an_hour_is_confirmed_by_yes() -> None:
    bot = Bot(load_menu(), Store("sqlite://"), [])
    now = datetime(2026, 12, 29, 15, 0, 7, tzinfo=TZ)

    async def run() -> str:
        reply = None
        for i, text in enumerate(["1 донер из курицы", "нет", "самовывоз", "через час, картой", "да"]):
            reply = await bot.handle_message("web", "web:test:hour", text, now + timedelta(seconds=8 * i))
        assert reply
        return reply.text

    assert "принят" in asyncio.run(run())


def test_a_dish_price_written_by_the_model_never_reaches_the_guest() -> None:
    menu = load_menu()
    doner = next(i for i in menu.items if i.name == "Донер из курицы")
    provider = Talking(chat(f"Отличный выбор. Всего {doner.price_kzt} тенге.", doner.id))
    replies, _ = talk(provider, "1 донер из курицы", "а из какого ресторана")
    assert replies[-1].text.startswith("Отличный выбор.")
    assert f"{doner.price_kzt} тенге" not in replies[-1].text


@pytest.mark.parametrize(
    "text",
    [
        "можно оплатить каспи?",
        "самовывоз, сколько всего?",
        "айран тоже, сколько стоит?",
        "можно на семь вечера, долго?",
    ],
)
def test_a_change_at_the_confirmation_is_read_by_the_engine(text: str) -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", "нет", "доставка", "в городе", "Абая 15", "через час", "наличными", text)
    assert text not in provider.asked


@pytest.mark.parametrize(
    "text", ["у меня язва, что лучше?", "что туда кладут?", "там есть сыр?", "какая начинка?", "там есть пшеница?"]
)
def test_a_health_question_is_never_the_models(text: str) -> None:
    provider = Talking(chat())
    talk(provider, "1 донер из курицы", text)
    assert text not in provider.asked


def test_a_dish_named_in_a_free_answer_can_be_picked_by_number() -> None:
    menu = load_menu()
    provider = Talking(chat("Вот варианты.", "MK001", "MK002"))
    _, store = talk(provider, "что посоветуете?", "беру второе")
    assert [x.item_id for x in _state(store).cart] == ["MK002"]
    assert menu.get("MK002")


def test_suggestions_do_not_hold_the_next_step_of_the_order() -> None:
    provider = Talking(chat("Есть морс.", "MK002"))
    replies, store = talk(provider, "1 донер из курицы", "что посоветуете попить?", "доставка")
    assert replies[1].buttons
    assert [x.item_id for x in _state(store).cart] == ["MK009"]
    assert "dish_choice" not in _state(store).pending


def test_at_night_only_open_places_are_suggested() -> None:
    menu = load_menu()
    night = datetime(2026, 12, 29, 3, 30, tzinfo=TZ)
    shut = [i for i in menu.items if not rules.open_now(menu.restaurant(i.restaurant), night)]
    state = SessionState(session_id="web:t")
    said = assistant.reply(menu, state, night, "ru", chat("Вот.", shut[0].id), [], "что посоветуете?")
    assert said and "закрыто" in said.text
    answer = Reply(kind="info", lang="ru", text="Привет!")
    assistant.greeting(menu, state, night, answer)
    served = {rules.open_now(menu.restaurant(menu.get(x.item_id).restaurant), night) for x in answer.lines}
    assert served in ({True}, {False})  # never a closed place while another one is open


@pytest.mark.parametrize("dishes", [("MK001",), ("MK001", "MK002")])
def test_a_yes_after_a_free_answer_adds_nothing(dishes: tuple[str, ...]) -> None:
    _, store = talk(Talking(chat("Вот.", *dishes)), "что посоветуете?", "да")
    assert not _state(store).cart
