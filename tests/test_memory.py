"""The guest's personal code: the bot remembers allergies and earlier orders in any channel."""

import asyncio

from app.domain import Reply
from app.memory import CODE
from app.service import Bot
from app.store import Store
from tests.helpers import NOW, menu


class Guest:
    def __init__(self, bot: Bot, session: str, code: str | None = None) -> None:
        self.bot, self.session, self.code, self.n = bot, session, code, 0

    def say(self, text: str) -> Reply:
        self.n += 1
        reply = asyncio.run(
            self.bot.handle_message("web", self.session, text, NOW, f"{self.session}-{self.n}", guest=self.code)
        )
        assert reply
        return reply


def setup() -> tuple[Bot, str]:
    bot = Bot(menu(), Store("sqlite://"))
    return bot, bot.store.create_guest(NOW)


def order_doner(guest: Guest) -> None:
    guest.say("хочу донер")
    guest.say("1")
    guest.say("нет")
    guest.say("самовывоз сейчас картой")
    assert guest.say("да").kind == "confirmed"


def test_a_code_is_long_random_and_new_each_time() -> None:
    bot, code = setup()
    assert CODE.fullmatch(code) and code != bot.store.create_guest(NOW)


def test_a_new_talk_remembers_the_allergy_and_the_last_order() -> None:
    bot, code = setup()
    first = Guest(bot, "web:a", code)
    first.say("у меня аллергия на орехи")
    order_doner(first)
    reply = Guest(bot, "web:b", code).say("привет")
    assert "орех" in reply.text and "Донер" in reply.text and "повтори" in reply.text.lower()
    state = bot.store.load_state("web:b")
    assert state and state.slots.allergies


def test_the_code_said_in_another_channel_brings_the_memory() -> None:
    bot, code = setup()
    order_doner(Guest(bot, "web:a", code))
    phone = Guest(bot, "wa:77000000000")
    reply = phone.say(f"мой код {code.lower()}")
    assert "Донер" in reply.text
    repeated = phone.say("повтори прошлый заказ")
    assert repeated.lines and repeated.questions == ["fulfilment"]


def test_repeat_after_an_order_in_the_same_talk_makes_a_new_order() -> None:
    bot, code = setup()
    guest = Guest(bot, "web:a", code)
    order_doner(guest)
    reply = guest.say("повтори прошлый заказ")
    assert reply.lines and reply.kind != "already_confirmed"


def test_the_guest_can_ask_what_is_stored_and_erase_it() -> None:
    bot, code = setup()
    guest = Guest(bot, "web:a", code)
    order_doner(guest)
    assert code in guest.say("мой код").text
    assert "Донер" in guest.say("что ты обо мне помнишь?").text
    guest.say("забудь меня")
    assert bot.store.load_guest(code) == {}
    assert "Донер" not in Guest(bot, "web:b", code).say("привет").text


def test_no_address_or_phone_is_stored() -> None:
    bot, code = setup()
    guest = Guest(bot, "web:a", code)
    guest.say("хочу донер")
    guest.say("1")
    guest.say("нет")
    guest.say("доставка по городу, ул. Примерная 5, сейчас, картой")
    guest.say("да")
    assert "Примерная" not in str(bot.store.load_guest(code))


def test_an_unknown_code_is_said_to_be_unknown() -> None:
    bot, _ = setup()
    reply = Guest(bot, "web:a").say("мой код MK-AAAAAAAA")
    assert "не нашёл" in reply.text


def test_forget_me_also_drops_the_offered_address() -> None:
    bot, code = setup()
    guest = Guest(bot, "web:a", code)
    for text in ("хочу донер", "1", "нет", "доставка по городу", "ул. Примерная 5", "сейчас картой"):
        guest.say(text)
    assert guest.say("да").kind == "confirmed"
    for text in ("хочу донер", "1", "нет"):
        guest.say(text)
    assert "Примерная" in guest.say("доставка по городу").text
    guest.say("удали мои данные")
    guest.say("да")
    state = bot.store.load_state("web:a")
    assert state and state.slots.address is None and state.offered_address is None
