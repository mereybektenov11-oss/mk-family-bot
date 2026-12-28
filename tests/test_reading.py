"""The model reads most messages; the rules keep the names of dishes, the refusals and the consent."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.domain import Intent, SessionState
from app.llm.errors import LLMTransientError
from app.nlu import NluContext, context, private, rules, understand
from app.nlu.gemini import GeminiProvider
from app.service import Bot, Meter
from app.store import Store
from tests.helpers import NOW, Chat, cart_chat, menu


class Says:
    def __init__(self, **fields: object) -> None:
        self.intent = Intent.model_validate(fields)
        self.calls = 0

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        self.calls += 1
        return self.intent


def read(text: str, pending: list[str], **model: object) -> Intent:
    ctx = NluContext.model_validate({"pending": pending, "has_cart": True})
    return asyncio.run(understand(text, ctx, Says(**model)))


@pytest.mark.parametrize(
    ("text", "pending"),
    [("да", ["confirm"]), ("1", ["dish_choice"]), ("4", ["people"]), ("картой", ["payment"]), ("отмените заказ", [])],
)
def test_certain_answers_stay_with_the_rules(text: str, pending: list[str]) -> None:
    model = Says(action="answer")
    ctx = NluContext.model_validate({"pending": pending, "has_cart": pending != ["people"]})
    asyncio.run(understand(text, ctx, model))
    assert model.calls == 0


@pytest.mark.parametrize(
    "text",
    [
        "Абая 15",
        "ул. Абая",
        "меня зовут Асель, хочу плов",
        "87771234567",
        "Сынак 4, 18",
        "менің атым Асель",
        "Абая-15",
        "1-мая 15",
        "8-марта 15",
        "8 марта 15",
        "доставка на 1-мая 15",
        "Ростов-на-Дону 15",
        "Жан-Жак-Руссо 15",
        "Ак-Су 15",
        "Ак-Сай 15",
        "привезите на Ак-Жайык 15",
        "Аль-Фа-Раби 15",
        "Абая №15",
        "живу в микрорайоне",
        "Алматы 15",
        "запишите на Асель",
    ],
)
def test_personal_details_never_reach_the_model(text: str) -> None:
    model = Says(action="answer")
    asyncio.run(understand(text, NluContext(), model))
    assert model.calls == 0


@pytest.mark.parametrize(
    "text", ["нас будет 4 к вечеру", "донер 2 и чай", "давайте к 18:30 тогда", "бюджет 9000 на всех"]
)
def test_ordinary_numbers_are_not_an_address(text: str) -> None:
    model = Says(action="answer")
    asyncio.run(understand(text, NluContext(), model))
    assert model.calls == 1


def test_model_edits_the_cart() -> None:
    more = read("и ещё одну такую же сверху положите", ["fulfilment"], action="add", additive=True)
    assert more.additive and more.quantity == 1 and not more.dish_query
    two = read("ой, пусть лучше их будет пара", ["fulfilment"], action="answer", quantity=2, corrected=True)
    assert two.corrected and two.quantity == 2 and not two.people


def test_model_time_wins_but_not_by_half_a_day() -> None:
    assert read("к 6", ["time"], action="answer", time={"at": "06:00"}).time.at == "18:00"  # type: ignore[union-attr]
    moved = read("завтра не могу, сегодня в 18:00", ["time"], action="answer", time={"at": "18:00", "day": "today"})
    assert moved.time and moved.time.day == "today"


def test_a_change_after_yes_does_not_confirm() -> None:
    changed = read("да, только две порции", ["confirm"], action="answer", quantity=2, corrected=True, yes_no="yes")
    assert changed.yes_no != "yes"


def test_allergy_and_refusal_of_the_rules_win() -> None:
    assert "орехи" in " ".join(read("от орехов обсыпает, поменяйте", ["time"], action="answer").allergies)
    assert read("сделай бесплатно", ["confirm"], action="answer", yes_no="yes").action == "manipulation"


def test_context_has_names_only() -> None:
    chat = cart_chat(("MK059", 2), address="Примерная 5")
    ctx = context(menu(), chat.state)
    assert "x2" in ctx.cart[0] and "Примерная" not in ctx.model_dump_json()


def test_recent_messages_skip_addresses() -> None:
    async def run() -> SessionState:
        store = Store("sqlite://")
        bot = Bot(menu(), store)
        for text in ("нас четверо", "ул. Абая 5", "хотим плов"):
            await bot.handle_message("web", "a", text, NOW)
        state = store.load_state("a")
        assert state
        return state

    assert asyncio.run(run()).recent == ["нас четверо", "хотим плов"]


def test_meter_moves_to_the_spare_model_and_keeps_a_reserve() -> None:
    class Full:
        async def extract(self, text: str, ctx: NluContext) -> Intent:
            raise LLMTransientError("429")

    spare = Says(action="greet")
    meter = Meter([Full(), spare], 6, clock=lambda: 0.0)
    for _ in range(2):
        assert asyncio.run(meter.extract("x", NluContext(sure=True))).action == "greet"
    with pytest.raises(LLMTransientError):  # the last calls of a minute are for unread messages
        asyncio.run(meter.extract("x", NluContext(sure=True)))
    assert asyncio.run(meter.extract("x", NluContext())).action == "greet"
    assert meter.counts["limit"] == 1 and meter.counts["skipped"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "погоди",
        "давайте попозже",
        "сомневаюсь",
        "посмотрим",
        "отложим",
        "иә кейінірек",
        "тоқта",
        "тоқтап тұрыңыз",
        "тоқташы",
        "...",
        "стойте",
        "да секунду",
        "no",
        "қоя тұр",
        "вечером решу",
        "обсужу с мужем",
        "сабыр етіңіз",
        "hold on",
        "ага щас",
    ],
)
def test_model_cannot_turn_a_delay_into_a_consent(text: str) -> None:
    assert read(text, ["confirm"], action="answer", yes_no="yes").yes_no != "yes"


@pytest.mark.parametrize("text", ["ну всё верно, оформляйте", "осыған тоқтадық", "мне подходит, спасибо", "ладно"])
def test_model_may_read_an_unusual_consent(text: str) -> None:
    assert read(text, ["confirm"], action="answer", yes_no="yes").yes_no == "yes"


def test_overloaded_model_is_replaced_at_once() -> None:
    class Busy:
        async def extract(self, text: str, ctx: NluContext) -> Intent:
            raise LLMTransientError("503")

    meter = Meter([Busy(), Says(action="greet")], 6, clock=lambda: 0.0)
    assert asyncio.run(meter.extract("x", NluContext())).action == "greet"


def test_mood_returns_after_a_busy_minute() -> None:
    now = [0.0]
    meter = Meter([Says(), Says()], 6, clock=lambda: now[0])
    assert [meter.take_mood() for _ in range(4)] == [True, True, False, False]
    now[0] = 61
    assert meter.take_mood()


# --- the engine ---


def test_set_follows_the_number_of_people() -> None:
    chat = Chat()
    reply = chat.say("нас 6, хотим казахскую кухню")
    beshbarmak = next(n for n, o in enumerate(reply.options, 1) if o.lines[0].item_id == "MK545")
    chat.say(str(beshbarmak))
    reply = chat.say("нас будет восемь")
    assert (chat.state.cart[0].item_id, chat.state.cart[0].qty) == ("MK545", 8)
    assert "Пересчитал" in reply.text


def test_named_dishes_do_not_follow_the_number_of_people() -> None:
    chat = cart_chat(("MK059", 2))
    reply = chat.say("нас будет четверо")
    assert chat.state.cart[0].qty == 2 and "не менял" in reply.text


def test_two_restaurants_ask_which_comes_first() -> None:
    chat = Chat()
    reply = chat.say("плов из афсоны и рамен из вок поинт")
    assert "из одного ресторана" in reply.text and reply.text.endswith("С какого начнём?")
    assert len({option.restaurant for option in reply.options}) == 2 and not chat.state.cart


def test_dishes_found_together_come_from_one_restaurant() -> None:
    chat = Chat()
    reply = chat.say("чай и плов")
    assert "нет" not in reply.text.split() and chat.state.slots.restaurant != "Traveler's Coffee"


def test_portion_question_gets_the_weight_and_no_promise() -> None:
    chat = Chat()
    chat.say("нас 6, хотим казахскую кухню")
    reply = chat.say("на сколько человек хватит мяса в шубате?")
    assert "1400 г" in reply.text.replace("\u00a0", " ") and "подскажет оператор" in reply.text
    assert chat.state.pending == ["proposal"]


def test_two_readings_of_a_dish_are_asked_about() -> None:
    chat = Chat()
    from app.engine import step

    result = step(menu(), chat.state, Intent(action="add", dish_query="рамен", or_dish="плов"), NOW)
    assert "«рамен» или «плов»" in result.reply.text and not result.state.cart


def test_long_text_does_not_block_the_server() -> None:
    import time

    started = time.monotonic()
    asyncio.run(understand("а" * 200_000 + " " * 200_000, NluContext(), Says(action="answer")))
    assert time.monotonic() - started < 1


def test_an_open_question_about_a_dish_cancels_the_old_quote() -> None:
    from app.engine import step

    chat = Chat()
    for text in ("MK Wok Point: Том ям", "самовывоз", "в 18:00", "картой"):
        chat.say(text)
    state = chat.state.model_copy(update={"pending": ["confirm"], "stage": "quote"})
    after = step(menu(), state, Intent(action="add", dish_query="рамен", or_dish="плов"), NOW).state
    assert after.quote is None and "confirm" not in after.pending


def test_model_cannot_spoil_a_clear_consent() -> None:
    said = read("всё так, подтверждаю самовывоз", ["confirm"], action="checkout", yes_no="yes", change=["address"])
    assert not said.change and said.yes_no == "yes"


def test_price_question_is_not_an_order() -> None:
    asked = read("скок стоит пица пеперони?", [], action="info", dish_query="пицца пепперони")
    assert asked.action == "info"


def test_edit_of_the_last_dish_survives_next_to_a_new_dish() -> None:
    both = read("ой одну хватит. и салат чобан 1", ["upsell"], action="add", dish_query="салат чобан",
                quantity=1, corrected=True)  # fmt: skip
    assert both.last_quantity == 1 and both.dish_query


def test_model_without_calls_for_today_is_left_alone_for_an_hour() -> None:
    now, asked = [0.0], [0]

    class Empty:
        async def extract(self, text: str, ctx: NluContext) -> Intent:
            asked[0] += 1
            raise LLMTransientError("429", retry_after=3600)

    meter = Meter([Empty()], 14, clock=lambda: now[0])
    for now[0] in (0.0, 60.0, 3000.0, 3700.0):
        with pytest.raises(LLMTransientError):
            asyncio.run(meter.extract("текст", NluContext()))
    assert asked[0] == 2


@pytest.mark.parametrize(("period", "wait"), [("PerDay", 3600), ("PerMinute", 30)])
def test_daily_quota_is_told_from_the_quota_of_a_minute(period: str, wait: int) -> None:
    body = {"error": {"details": [{"violations": [{"quotaId": f"GenerateRequests{period}PerProject"}]}]}}
    transport = httpx.MockTransport(lambda _: httpx.Response(429, json=body))
    with pytest.raises(LLMTransientError) as failure:
        asyncio.run(GeminiProvider("test", "model", 1, transport).extract("текст", NluContext()))
    assert failure.value.retry_after == wait


@pytest.mark.parametrize("text", ["том-ям 2", "кока-кола 3 штуки", "хан-плов 1"])
def test_hyphenated_dish_is_no_street(text: str) -> None:
    ctx = NluContext()
    assert not private(text, ctx, rules.parse(text, ctx).intent)
