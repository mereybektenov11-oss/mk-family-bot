"""Bonus: dietary wishes with honest composition answers, and an order for a company with a visible split."""

from __future__ import annotations

import pytest

from tests.helpers import Chat, menu, note_codes, raw


@pytest.mark.parametrize(
    "text",
    [
        "нас 12, четверо вегетарианцы, остальные едят мясо, 50 тысяч на всех",
        "корпоратив на 12, из них 4 без мяса, до 50000",
        "12 адамбыз, 4 адам ет жемейді, 50 мың",
    ],
)
def test_company_with_guests_who_eat_no_meat(text: str) -> None:
    reply = Chat().say(text)
    assert reply.options
    for option in reply.options:
        mains = [line for line in option.lines if line.group == "main"]
        assert sum(line.qty for line in mains) == 12 and option.total <= 50000
        meatless = [line for line in mains if line.item_id in option.veg_items]
        assert sum(line.qty for line in meatless) == 4
        assert all(menu().get(line.item_id).protein == "none" for line in meatless)
        assert option.per_person == option.total // 12
    assert "diet_unknown" in note_codes(reply), "the menu text is not the full composition"


def test_vegan_part_of_a_company_gets_no_cheese() -> None:
    reply = Chat().say("нас 12, из них 3 вегана, бюджет 60000")
    assert reply.options and "веганам: 3" in reply.text
    for option in reply.options:
        for item_id in option.veg_items:
            assert not any(menu().mentions(menu().get(item_id), word) for word in ("сыр", "молоко", "яйца"))


def test_number_of_vegetarians_is_not_the_number_of_guests() -> None:
    chat = Chat()
    chat.say("нас двое вегетарианцев, что посоветуете")
    assert chat.state.slots.vegetarian and chat.state.slots.people == 2 and not chat.state.slots.veg_people


def test_composition_is_quoted_from_the_menu() -> None:
    reply = Chat().say("что в составе шакшуки?")
    item = reply.options[0].lines[0].item_id
    text = f"{raw()[item]['composition'] or raw()[item]['description']}"
    assert reply.kind == "info" and " ".join(text.split())[:40] in reply.text


def test_ingredient_question_never_promises_absence() -> None:
    reply = Chat().say("в пицце маргарита есть орехи?")
    assert note_codes(reply) == {"not_mentioned"} and "не указано: орехи" in reply.text and "оператор" in reply.text
    found = Chat().say("в том яме есть креветки?")
    assert "contains" in note_codes(found)


def test_question_about_the_order_keeps_it() -> None:
    chat = Chat()
    chat.say("Wok Point: Том-ям 2")
    before = list(chat.state.cart)
    pending = list(chat.state.pending)
    reply = chat.say("а что в составе?")
    assert reply.kind == "info" and chat.state.cart == before and chat.state.pending == pending


def test_understood_wish_is_repeated_with_the_question() -> None:
    assert "Понял: без мяса и рыбы" in Chat().say("я вегетарианец, что можно?").text
