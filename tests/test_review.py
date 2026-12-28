"""Defects found by the independent check, each reproduced through the whole bot."""

import asyncio

from fastapi.testclient import TestClient

from app.domain import Reply, SessionState
from app.main import create_app
from app.service import Bot
from app.store import Store
from tests.helpers import NOW, menu
from tests.test_memory import Guest, order_doner, setup
from tests.test_web import settings


def state_of(bot: Bot, session: str) -> SessionState:
    state = bot.store.load_state(session)
    assert state
    return state


def names(state: SessionState, later: bool = False) -> list[str]:
    return [f"{x.qty} {menu().get(x.item_id).name}" for x in (state.later if later else state.cart)]


def two_places() -> tuple[Bot, Guest]:
    bot = Bot(menu(), Store("sqlite://"))
    guest = Guest(bot, "web:two")
    for text in ("хочу донер", "1", "нет", "добавь ролл калифорния", "1"):
        guest.say(text)
    state = state_of(bot, "web:two")
    assert state.cart and state.later
    return bot, guest


def waiting() -> str:
    bot, _ = two_places()
    return menu().get(state_of(bot, "web:two").later[0].item_id).name


def notes(bot: Bot) -> list[list[str]]:
    return [order.quote.operator_notes for order in bot.store.orders()]


def test_a_remembered_allergy_reaches_the_staff() -> None:
    bot, code = setup()
    first = Guest(bot, "web:a", code)
    first.say("у меня аллергия на орехи")
    order_doner(first)
    order_doner(Guest(bot, "web:b", code))
    third = Guest(bot, "web:c", code)
    third.say("повтори прошлый заказ")
    third.say("самовывоз сейчас картой")
    third.say("да")
    assert len(notes(bot)) == 3 and all(any("орех" in n for n in order) for order in notes(bot))


def test_an_older_talk_does_not_overwrite_the_memory() -> None:
    bot, code = setup()
    old = Guest(bot, "web:a", code)
    old.say("привет")
    Guest(bot, "web:z", code).say("у меня аллергия на орехи")
    old.say("привет")
    assert (bot.store.load_guest(code) or {}).get("allergies")


def test_forget_holds_in_other_talks() -> None:
    bot, code = setup()
    old = Guest(bot, "web:a", code)
    old.say("у меня аллергия на орехи")
    Guest(bot, "web:z", code).say("забудь меня")
    old.say("привет")
    assert not (bot.store.load_guest(code) or {}).get("allergies")


def test_a_guest_who_eats_meat_again_is_not_remembered_as_vegetarian() -> None:
    bot, code = setup()
    guest = Guest(bot, "web:a", code)
    guest.say("я вегетарианец")
    guest.say("я не вегетарианец, ем мясо")
    assert not (bot.store.load_guest(code) or {}).get("vegetarian")


def test_the_code_stays_after_an_order_in_whatsapp() -> None:
    bot, code = setup()
    phone = Guest(bot, "wa:7")
    phone.say(f"мой код {code}")
    order_doner(phone)
    phone.say("хочу плов")
    assert state_of(bot, "wa:7").guest == code


def test_removing_the_current_dish_brings_up_the_waiting_one() -> None:
    bot, guest = two_places()
    roll = waiting()
    reply = guest.say("убери донер")
    assert roll in reply.text and names(state_of(bot, "web:two")) == [f"1 {roll}"]


def test_both_dishes_can_be_removed_in_one_message() -> None:
    bot, guest = two_places()
    guest.say(f"убери донер и {waiting()}")
    state = state_of(bot, "web:two")
    assert not state.cart and not state.later


def test_quantity_of_a_waiting_dish() -> None:
    bot, guest = two_places()
    roll = waiting()
    guest.say(f"добавь еще 2 {roll}")
    guest.say(f"убери одну {roll}")
    state = state_of(bot, "web:two")
    assert f"2 {roll}" in [*names(state), *names(state, later=True)]


def test_a_waiting_dish_can_be_replaced_and_kept_alone() -> None:
    bot, guest = two_places()
    roll = waiting()
    guest.say(f"замени {roll} на пиццу маргарита")
    if state_of(bot, "web:two").options:
        guest.say("1")
    state = state_of(bot, "web:two")
    assert roll not in str([*names(state), *names(state, later=True)])
    bot, guest = two_places()
    guest.say("оставь только донер")
    assert not state_of(bot, "web:two").later


def first_confirmed() -> tuple[Bot, Guest]:
    bot, guest = two_places()
    guest.say("самовывоз сейчас картой")
    assert guest.say("да").kind == "confirmed"
    return bot, guest


def test_cancel_says_that_the_placed_order_stands() -> None:
    _, guest = first_confirmed()
    reply = guest.say("отмени заказ")
    assert "оператор" in reply.text
    asked: Reply = guest.say("где забрать заказ?")
    assert "Донер" in asked.text


def test_a_kitchen_note_stays_with_its_own_order() -> None:
    bot, guest = two_places()
    guest.say("донер без лука")
    guest.say("самовывоз сейчас картой")
    guest.say("да")
    guest.say("да")
    state = state_of(bot, "web:two")
    assert state.quote and not any("лук" in note for note in state.quote.operator_notes)
    assert any("лук" in note for note in notes(bot)[0])


def test_repeat_keeps_the_waiting_restaurant() -> None:
    bot, code = setup()
    guest = Guest(bot, "web:a", code)
    order_doner(guest)
    guest.say("хочу ролл калифорния")
    guest.say("1")
    guest.say("повтори прошлый заказ")
    state = state_of(bot, "web:a")
    assert state.cart and state.later


def test_voice_calls_have_their_own_limit() -> None:
    class Ear:
        calls = 0

        async def transcribe(self, audio: bytes, mime: str) -> str:
            self.calls += 1
            return "донер"

    bot = Bot(menu(), Store("sqlite://"))
    bot.ear = ear = Ear()
    for _ in range(40):
        asyncio.run(bot.hear(b"x", "audio/wav"))
    assert ear.calls <= 10
    with TestClient(create_app(settings(), bot, bot.store)) as client:
        codes = [
            client.post(
                f"/api/voice?session_id={NOW.year}0000-0000-4000-8000-{n:012d}",
                content=b"x",
                headers={"Content-Type": "audio/wav"},
            ).status_code
            for n in range(12)
        ]
    assert 429 in codes


def test_other_wordings_of_a_question_about_the_order_do_not_start_a_new_one() -> None:
    bot = Bot(menu(), Store("sqlite://"))
    guest = Guest(bot, "web:q")
    order_doner(guest)
    for text in ("донер из какого ресторана?", "а донер откуда?", "напомни, что я брал", "скоро будет готово?"):
        assert "Ваш заказ" in guest.say(text).text, text
    assert guest.say("хочу еще донер откуда угодно").options


def test_the_code_is_masked_in_the_journal() -> None:
    bot, code = setup()
    Guest(bot, "web:a").say(f"мой код {code}")
    with bot.store.engine.connect() as conn:
        rows = conn.exec_driver_sql("select text from messages").fetchall()
    assert rows and code not in str(rows)


def test_an_allergy_said_before_the_code_is_remembered() -> None:
    bot = Bot(menu(), Store("sqlite://"))
    phone = Guest(bot, "wa:1")
    phone.say("у меня аллергия на орехи")
    phone.say("мой код")
    code = state_of(bot, "wa:1").guest
    assert code and (bot.store.load_guest(code) or {}).get("allergies")
    phone.say("забудь меня")
    phone.say("у меня аллергия на орехи")
    assert (bot.store.load_guest(code) or {}).get("allergies")


def test_a_question_about_a_waiting_dish_keeps_the_current_order() -> None:
    bot, guest = two_places()
    current = names(state_of(bot, "web:two"))
    guest.say("самовывоз сейчас картой")
    guest.say(f"сколько стоит {waiting()}?")
    assert names(state_of(bot, "web:two")) == current


def test_a_refused_waiting_dish_leaves_the_basket() -> None:
    for text in ("{} не надо", "{} керек емес"):
        bot, guest = two_places()
        guest.say(text.format(waiting()))
        state = state_of(bot, "web:two")
        assert not state.later and state.cart, text


def test_keep_only_the_waiting_dish() -> None:
    bot, guest = two_places()
    roll = waiting()
    guest.say(f"оставь только {roll}")
    assert [*names(state_of(bot, "web:two")), *names(state_of(bot, "web:two"), later=True)] == [f"1 {roll}"]


def test_a_dish_is_replaced_by_one_of_another_restaurant() -> None:
    bot, guest = two_places()
    roll = waiting()
    guest.say(f"замени {roll} на пиццу маргарита")
    if state_of(bot, "web:two").options:
        guest.say("1")
    state = state_of(bot, "web:two")
    everything = str([*names(state), *names(state, later=True)])
    assert "Маргарита" in everything and roll not in everything
