"""Without the model an order can always be finished with numbers and a final yes."""

from __future__ import annotations

import random

import pytest

from app.domain import Pending
from app.steps import CHOICES
from tests.helpers import Chat, cart_chat

NOISE = {"ru": ("абвгд ежзик", "Абая 10"), "kk": ("қылтың сылтың", "Абай көшесі 10")}


def answer(chat: Chat, asked: Pending, dice: random.Random) -> str:
    if asked == "people":
        return str(dice.randint(1, 14))
    if asked == "address":
        return NOISE[chat.state.lang][1]
    if asked in ("proposal", "dish_choice"):
        return str(dice.randint(1, max(1, len(chat.state.options))))
    if asked in ("confirm", "over_budget"):  # the guest agrees to the sum that is named
        return "да" if chat.state.lang == "ru" else "иә"
    return str(dice.randint(1, len(CHOICES[asked])))


@pytest.mark.parametrize("lang", ["ru", "kk"])
@pytest.mark.parametrize("seed", range(150))
def test_numbers_and_a_yes_finish_an_order(lang: str, seed: int) -> None:
    dice, chat = random.Random(seed), Chat()
    chat.state.lang = "kk" if lang == "kk" else "ru"
    reply = chat.say(NOISE[lang][0])
    log = [reply.text]
    for turn in range(24):
        if reply.kind == "confirmed":
            assert chat.state.lang == lang
            return
        assert chat.state.pending, log[-3:]
        noise = seed % 2 and turn % 5 == 4 and chat.state.pending[0] != "address"
        text = NOISE[lang][0] if noise else answer(chat, chat.state.pending[0], dice)
        reply = chat.say(text)
        log += [f"> {text}", reply.text]
    pytest.fail("\n".join(log[-8:]))


def test_free_text_ends_the_steps() -> None:
    chat = Chat()
    chat.say("абвгд ежзик")
    assert chat.state.guided
    reply = chat.say("ужин на двоих до 10 тысяч, не острое")
    assert reply.kind == "proposal" and not chat.state.guided


@pytest.mark.parametrize("text", ["6", "7", "10", "1 2", "0", "99"])
def test_a_number_outside_the_list_is_asked_again(text: str) -> None:
    chat = Chat()
    chat.say("абвгд ежзик")
    chat.say("2")
    reply = chat.say(text)
    assert reply.kind == "fallback" and chat.state.pending == ["budget"]
    assert chat.state.slots.budget_kzt is None


def test_an_own_amount_is_a_budget() -> None:
    chat = Chat()
    chat.say("абвгд ежзик")
    chat.say("2")
    chat.say("15 000")
    assert chat.state.slots.budget_kzt == 15000


def test_a_second_tap_does_not_place_the_order() -> None:
    chat = cart_chat(("MK439", 2))
    chat.say("абвгд ежзик")
    for text in ("2", "2", "1", "1", "1", "1"):
        assert chat.say(text).kind != "confirmed"
    assert chat.state.pending == ["confirm"]
    assert chat.say("да").kind == "confirmed"


def test_a_number_without_a_list_turns_the_list_on() -> None:
    chat = cart_chat(("MK439", 2))
    chat.say("нет")
    assert chat.state.pending == ["fulfilment"] and not chat.state.guided
    assert "2. Самовывоз" in chat.say("2").text
    assert chat.say("2").kind == "details" and chat.state.slots.fulfilment == "pickup"
