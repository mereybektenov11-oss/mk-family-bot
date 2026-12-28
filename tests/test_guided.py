"""Without the model an order can always be finished with numbers alone."""

from __future__ import annotations

import random

import pytest

from app.domain import Pending
from app.steps import CHOICES
from tests.helpers import Chat

NOISE = {"ru": ("абвгд ежзик", "Абая 10"), "kk": ("қылтың сылтың", "Абай көшесі 10")}


def answer(chat: Chat, asked: Pending, dice: random.Random) -> str:
    if asked == "people":
        return str(dice.randint(1, 14))
    if asked == "address":
        return NOISE[chat.state.lang][1]
    if asked in ("proposal", "dish_choice"):
        return str(dice.randint(1, max(1, len(chat.state.options))))
    if asked == "confirm":
        return "1"
    return str(dice.randint(1, len(CHOICES[asked])))


@pytest.mark.parametrize("lang", ["ru", "kk"])
@pytest.mark.parametrize("seed", range(150))
def test_numbers_alone_finish_an_order(lang: str, seed: int) -> None:
    dice, chat = random.Random(seed), Chat()
    chat.state.lang = "kk" if lang == "kk" else "ru"
    reply = chat.say(NOISE[lang][0])
    log = [reply.text]
    for turn in range(24):
        if reply.kind == "confirmed":
            assert chat.state.lang == lang
            return
        assert chat.state.pending, log[-3:]
        noise = turn % 5 == 4 and chat.state.pending[0] != "address"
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
