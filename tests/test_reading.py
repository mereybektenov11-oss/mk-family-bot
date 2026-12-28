"""The model reads most messages; the rules keep the names of dishes, the refusals and the consent."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app.domain import Intent, SessionState
from app.llm.errors import LLMTransientError
from app.nlu import NluContext, context, private, rules, understand
from app.nlu.gemini import GeminiProvider
from app.service import Bot, Meter
from app.store import Store
from tests.helpers import NOW, Chat, all_lines, cart_chat, menu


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


def test_a_dish_of_the_model_wins_when_the_menu_has_it() -> None:
    from app.engine import step

    def dishes(said: Intent, state: SessionState | None = None) -> str:
        return " ".join(line.name for line in all_lines(step(menu(), state or Chat().state, said, NOW).reply)).lower()

    assert "рамен" not in dishes(Intent(action="add", dish_query="рамен", or_dish="плов"))
    assert "рамен" in dishes(Intent(action="add", dish_query="рамен", or_dish="пельмени из дракона"))
    # An allergy is stronger than any reading of the model.
    allergic = Chat()
    allergic.say("аллергия на рыбу")
    result = step(menu(), allergic.state, Intent(action="add", dish_query="плов", or_dish="сибас"), NOW)
    assert "сибас" not in result.reply.text.lower() and not result.state.cart


def test_a_name_on_the_screen_is_a_choice() -> None:
    from app.engine import step

    chat = Chat()
    shown = chat.say("плов").options
    for n, option in enumerate(shown):
        name = option.lines[0].name
        others = [o for k, o in enumerate(shown) if k != n and menu().named(menu().get(o.lines[0].item_id), name)]
        if others:
            continue
        cart = step(menu(), chat.state, Intent(action="answer", or_dish=name), NOW).state.cart
        assert [line.item_id for line in cart] == [option.lines[0].item_id]


def test_a_long_message_with_a_dish_is_not_a_cancelled_order() -> None:
    chat = cart_chat(("MK059", 1))
    text = "отмените, пожалуйста, это блюдо, лучше плов возьму"
    ctx = context(menu(), chat.state)
    read = asyncio.run(understand(text, ctx, Says(action="add", dish_query="плов")))
    assert read.action == "add" and read.dish_query == "плов"
    assert asyncio.run(understand("отменяю весь заказ, спасибо большое", ctx, Says(action="cancel"))).action == "cancel"


@pytest.mark.parametrize(
    ("text", "allergies", "asked"),
    [
        ("аллергия на орехи, на молоко нет, на рыбу есть", {"орехи", "рыба"}, True),
        ("аллергия на орехи, на рыбу есть, на молоко нет", {"орехи", "рыба"}, True),
        ("на молоко нет аллергии, на орехи есть, на рыбу тоже", {"орехи", "рыба"}, True),
        ("нет аллергии на мясо, но есть на рыбу", {"рыба"}, True),
        ("нет аллергии на мясо и молоко, но есть на рыбу и орехи", {"орехи", "рыба"}, True),
        ("аллергия на орехи, а на рыбу нет, на яйца да, на молоко не знаю", {"орехи", "яйца", "молоко"}, True),
        ("жаңғаққа аллергиям бар, сүтке жоқ, балыққа бар", {"орехи", "рыба"}, True),
        ("у сына аллергия, то ли на орехи, то ли на мёд", {"орехи", "мед"}, True),
        ("аллергия на всё морское, на курицу нет", {"морепродукты"}, True),
        ("аллергия на орехи", {"орехи"}, False),
        ("аллергия на морскую рыбу что посоветуете", {"рыба"}, False),
        ("аллергия на морскую рыбу закажите плов", {"рыба"}, False),
        ("аллергия на красную икру", {"икру"}, False),
        ("аллергия на кокосовое молоко", {"молоко", "кокосовое"}, False),
        ("аллергия на свежее молоко и орехи, хочу плов", {"молоко", "орехи"}, False),
        ("аллергия на рыбу и орехи, нас четверо, до 15000", {"орехи", "рыба"}, False),
        ("аллергия на орехи, на горячее курицу", {"орехи"}, False),
        ("аллергия на орехи, на сегодня курицу", {"орехи"}, False),
    ],
)
def test_mixed_allergies_are_stored_and_read_back(text: str, allergies: set[str], asked: bool) -> None:
    chat = Chat()
    reply = chat.say(text)
    assert set(chat.state.slots.allergies) == allergies and not chat.state.cart
    assert (chat.state.pending == ["allergy"]) is asked
    if asked:
        assert all(word in reply.text for word in allergies) and ("Верно?" in reply.text or "Дұрыс па?" in reply.text)


@pytest.mark.parametrize(
    ("answer", "allergies"),
    [
        ("да", {"орехи", "рыба"}),
        ("нас четверо", {"орехи", "рыба"}),
        ("ещё молоко", {"орехи", "рыба", "молоко"}),
        ("не только, ещё мёд", {"орехи", "рыба", "мед"}),
        ("на рыбу нет", {"орехи"}),
        ("нет, только орехи", {"орехи"}),
        ("правильно, только орехи сильнее", {"орехи", "рыба"}),
        ("да, только ещё мёд", {"орехи", "рыба", "мед"}),
        ("да, только орехи сильнее", {"орехи", "рыба"}),
    ],
)
def test_the_request_goes_on_after_the_allergies_are_checked(answer: str, allergies: set[str]) -> None:
    chat = Chat()
    chat.say("аллергия на орехи, на молоко нет, на рыбу есть, хочу шашлык")
    reply = chat.say(answer)
    assert set(chat.state.slots.allergies) == allergies
    assert {f"Аллергия: {word}" for word in allergies} == set(chat.state.operator_notes)
    assert reply.options and all("шашлык" in o.lines[0].name.lower() for o in reply.options)


def test_a_bare_no_keeps_the_allergies_and_asks_once_more() -> None:
    chat = Chat()
    chat.say("аллергия на орехи, на молоко нет, на рыбу есть")
    assert "весь список" in chat.say("нет").text and chat.state.pending == ["allergy"]
    chat.say("нет")
    assert chat.state.pending != ["allergy"] and set(chat.state.slots.allergies) == {"орехи", "рыба"}


def ready() -> Chat:
    chat = Chat()
    for text in ("шакшука", "нет", "самовывоз", "19:00", "картой"):
        chat.say(text)
    assert chat.state.pending == ["confirm"]
    return chat


@pytest.mark.parametrize(
    "text",
    [
        "да, только предупредите кухню, что приборы не нужны",
        "да, и пусть позвонят за 10 минут",
        "да, соус отдельно",
        "да, оставьте у двери",
        "иә, растаймын, кешікпеңіздер",
    ],
)
def test_agreement_with_a_request_to_the_staff_places_the_order(text: str) -> None:
    chat = ready()
    assert chat.say(text).kind == "confirmed"
    [order] = chat.orders
    assert any(note.startswith("Просьба гостя: ") for note in order.operator_notes)
    assert order.slot.at.strftime("%H:%M") == "19:00"


@pytest.mark.parametrize(
    "text",
    [
        "да, но сначала позвоните мне",
        "да, если успеете, позвоните",
        "да, но не сейчас",
        "да, подождите",
        "да, соус отдельно, и ещё чай",
        "да, у меня аллергия на орехи, предупредите повара",
        "да, но две порции, позвоните за 10 минут",
        "позвоните за 10 минут",
        "да, предупредите курьера, что адрес другой, Абая 5",
        "да, скажите повару, что нас пятеро",
        "да, передайте на кухню, что заказ неправильный",
        "иә, асханаға айтыңыз, пияз салмасын",
        "да, предупредите кухню, у меня целиакия",
        "да, предупредите кухню про орехи",
        "да, предупредите повара что я веган",
        "да, скажите повару без лука",
        "да, скажите оператору что я не уверен",
        "да, оставьте у двери соседей",
        "да, попросите оператора пересчитать сумму",
        "да, приборы сколько стоят",
        "да, отдельно кока-колу",
    ],
)
def test_a_condition_or_a_change_next_to_yes_does_not_place_the_order(text: str) -> None:
    chat = ready()
    chat.say(text)
    assert not chat.orders and chat.state.slots.time and chat.state.slots.time.at == "19:00"


@pytest.mark.parametrize("text", ["да, скажите повару, лучше к восьми", "да, скажите повару, к восьми"])
def test_a_new_time_next_to_a_request_is_read_and_confirmed_again(text: str) -> None:
    chat = ready()
    reply = chat.say(text)
    assert not chat.orders and "20:00" in reply.text and chat.state.pending == ["confirm"]


@pytest.mark.parametrize(
    ("text", "name", "qty"),
    [
        ("Комбо №1 на двоих", "Комбо №1 на двоих", 1),
        ("хочу combo 1", "Комбо №1 на двоих", 1),
        ("давайте комбо номер один", "Комбо №1 на двоих", 1),
        ("два комбо №1 на двоих", "Комбо №1 на двоих", 2),
        ("комбо №2 с бургерами на двоих, пожалуйста", "Комбо №2 с бургерами на двоих", 1),
        ("комбо №3", "Комбо №3 с завтраками на двоих", 1),
    ],
)
def test_a_number_inside_a_dish_name(text: str, name: str, qty: int) -> None:
    chat = Chat()
    chat.say(text)
    assert [(menu().get(line.item_id).name, line.qty) for line in chat.state.cart] == [(name, qty)]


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


def test_a_manner_of_cooking_in_the_name_of_a_dish_and_the_quantity_stay() -> None:
    chat = Chat()
    chat.say("2 лагмана по узбекски можно?")
    assert [(menu().get(line.item_id).name, line.qty) for line in chat.state.cart] == [("Лагман по-узбекски", 2)]
    chat = Chat()
    assert chat.say("2 лагмана").options
    chat.say("Лагман по-узбекски")
    assert [(menu().get(line.item_id).name, line.qty) for line in chat.state.cart] == [("Лагман по-узбекски", 2)]
    assert rules.parse("хочу что-нибудь узбекское", NluContext()).intent.cuisine


def test_the_model_cannot_exclude_a_food_that_nobody_named() -> None:
    text = "сәлем! екі донер тауық етінен керек еді"
    wish = {"action": "add", "dish_query": "донер", "quantity": 2, "exclude": ["говядина"]}
    said = asyncio.run(understand(text, NluContext(), Says(**wish)))
    assert not said.exclude and said.quantity == 2
    wish = {"action": "add", "dish_query": "донер", "exclude": ["лук"]}
    assert asyncio.run(understand("донер, лук туда не кладите", NluContext(), Says(**wish))).exclude == ["лук"]


@pytest.mark.parametrize(
    "text",
    [
        "а рыбы нет в филадельфии?",
        "хочу блюдо где рыбы нет",
        "без рыбы можно?",
        "рыбу можно убрать?",
        "на рыбу аллергии нет?",
        "на рыбу нет или есть, не помню",
        "рыбы нет, пожалуйста",
        "только у меня орехи",
        "балықсыз болады ма",
        "балық жоқ болсын",
    ],
)
def test_a_question_or_a_wish_never_takes_an_allergen_off_the_list(text: str) -> None:
    chat = Chat()
    chat.say("аллергия на рыбу и орехи, на молоко нет")
    assert chat.state.pending == ["allergy"]
    chat.say(text)
    assert {"рыба", "орехи"} <= set(chat.state.slots.allergies)


@pytest.mark.parametrize(
    ("text", "allergies"),
    [
        ("балға және балыққа аллергиям бар", {"мед", "рыба"}),
        ("балға аллергиям жоқ, балыққа бар", {"рыба"}),
        ("нет аллергии ни на что кроме орехов", {"орехи"}),
    ],
)
def test_allergies_that_were_lost_before(text: str, allergies: set[str]) -> None:
    chat = Chat()
    chat.say(text)
    assert allergies <= set(chat.state.slots.allergies)


@pytest.mark.parametrize(
    "text", ["ладно, сначала позвоните", "ладно, позвоните если будет дороже", "ладно, упакуйте другое"]
)
def test_the_model_cannot_agree_over_a_condition(text: str) -> None:
    ctx = NluContext(pending=["confirm"], has_cart=True)
    said = asyncio.run(understand(text, ctx, Says(action="answer", yes_no="yes")))
    assert said.yes_no != "yes" and not said.consent


def test_an_illness_is_not_an_allergen_and_the_whole_order_can_be_cancelled() -> None:
    said = asyncio.run(understand("у меня диабет", NluContext(), Says(action="answer", allergies=["диабет"])))
    assert not said.allergies and said.remark == "у меня диабет"
    ctx = NluContext(pending=["confirm"], has_cart=True)
    text = "отмените всё, я передумал заказывать"
    assert asyncio.run(understand(text, ctx, Says(action="answer"))).action == "cancel"


@pytest.mark.parametrize("text", ["дайте чего попить холодного", "что-нибудь попить", "напитки"])
def test_something_to_drink(text: str) -> None:
    assert Chat().say(text).options


@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize("text", ["не кладите орехи, у меня аллергия", "у меня аллергия, не добавляйте орехи"])
def test_a_food_not_to_be_put_next_to_an_allergy_is_an_allergen(text: str, stored: bool) -> None:
    chat = Chat()
    if stored:
        chat.say("аллергия на рыбу")
    chat.say(text)
    assert "орехи" in chat.state.slots.allergies


@pytest.mark.parametrize("text", ["и " * 100, "на " * 100, "орехи и " * 60, "только " + "и " * 100])
def test_a_long_answer_about_allergies_is_read_quickly(text: str) -> None:
    start = time.perf_counter()
    rules.parse(text, NluContext(pending=["allergy"]))
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize(
    "text",
    [
        "у меня на рыбу нет, у сына есть",
        "у меня нет аллергии на рыбу, у ребёнка есть",
        "балыққа жоқ, баламда бар",
        "нет аллергия на рыбу",
        "нет аллергии на рыбу, есть сильная непереносимость",
        "на рыбу аллергии нет, но не ем",
        "на рыбу нет, хотя нет, есть",
    ],
)
def test_only_a_whole_message_shortens_the_list_of_allergies(text: str) -> None:
    chat = Chat()
    chat.say("аллергия на рыбу и орехи, на молоко нет")
    chat.say(text)
    chat.say("филадельфия из вок поинт")
    assert "рыба" in chat.state.slots.allergies and not chat.state.cart


@pytest.mark.parametrize(
    "text",
    [
        "да, не передавайте на кухню, позвоните",
        "да, не сообщайте на кухню",
        "да, не упаковывайте",
        "да, скорее не",
        "иә, аспазға айтпаңыз, қоңырау шалыңыз",
        "иә, алдымен қоңырау шалыңыз",
        "да, привезите через 40 минут горячим",
        "да, привезите за 15 минут побыстрее",
        "иә, 20 минутта тез жеткізіңіз",
        "да, позвоните",
    ],
)
def test_words_of_a_request_in_another_sense_do_not_place_the_order(text: str) -> None:
    chat = ready()
    chat.say(text)
    assert not chat.orders


def test_a_drink_next_to_a_wish_for_a_set_keeps_the_set() -> None:
    assert Chat().say("нас 4, до 20000, и попить").kind == "proposal"
    chat = Chat()
    chat.say("шакшука")
    assert not chat.say("попить не надо").options
    assert Chat().say("что есть из напитков?").options


@pytest.mark.parametrize(
    "text",
    [
        "только курицу",
        "только мясо",
        "тек тауық",
        "у меня только орехи",
        "у меня на рыбу нет",
        "у меня нет аллергии на рыбу",
    ],
)
def test_a_wish_or_an_answer_about_oneself_keeps_the_allergies_of_the_others(text: str) -> None:
    chat = Chat()
    chat.say("у меня аллергия на орехи, у сына на рыбу, на молоко нет")
    assert chat.state.pending == ["allergy"]
    chat.say(text)
    assert {"рыба", "орехи"} <= set(chat.state.slots.allergies)
    chat.say("да")
    chat.say("филадельфия из вок поинт")
    assert not chat.state.cart


def test_a_clear_correction_still_shortens_the_list() -> None:
    for text in ("только орехи", "нет, только на орехи", "на рыбу нет", "балыққа жоқ"):
        chat = Chat()
        chat.say("аллергия на рыбу и орехи, на молоко нет")
        chat.say(text)
        assert chat.state.slots.allergies == ["орехи"]


def test_only_with_a_new_allergen_asks_about_the_whole_list_again() -> None:
    chat = Chat()
    chat.say("аллергия на орехи, на молоко нет, на рыбу есть, хочу шашлык")
    assert "весь список" in chat.say("только на орехи и мёд").text and chat.state.pending == ["allergy"]
    reply = chat.say("да")
    assert set(chat.state.slots.allergies) == {"орехи", "рыба", "мед"}
    assert reply.options and all("шашлык" in o.lines[0].name.lower() for o in reply.options)
