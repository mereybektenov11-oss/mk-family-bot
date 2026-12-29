"""The guest's limit holds on every way into the cart; a dish for a group is counted for the group."""

import pytest

from tests.helpers import Chat, raw

PLOV = "Плов чайханский"


def cart(chat: Chat) -> list[tuple[str, int]]:
    return [(raw()[line.item_id]["name"], line.qty) for line in chat.state.cart]


def spent(chat: Chat) -> int:
    return sum(raw()[line.item_id]["price_kzt"] * line.qty for line in [*chat.state.cart, *chat.state.later])


@pytest.mark.parametrize("first", ["нас 9, хотим плова на всех до 1200", "на девятерых плов, бюджет 1200 тенге"])
def test_a_dish_for_nine_is_counted_for_nine_and_the_short_limit_is_said(first: str) -> None:
    chat = Chat()
    reply = chat.say(first)
    assert reply.options and all(option.lines[0].qty == 9 for option in reply.options)
    assert "30 510" in reply.text.replace("\u00a0", " ")
    reply = chat.say("2")
    assert reply.kind == "over_budget" and not chat.state.cart and not chat.orders
    assert chat.state.slots.budget_total == 1200


def test_only_the_options_inside_the_limit_are_offered() -> None:
    chat = Chat()
    reply = chat.say("бес киси боламыз, плов керек бюджет 18000")
    assert reply.options and all(option.total <= 18000 and option.lines[0].qty == 5 for option in reply.options)


def test_one_more_portion_over_the_limit_waits_for_a_yes() -> None:
    chat = Chat()
    chat.say("два чайханских плова, потолок 6780")
    assert cart(chat) == [(PLOV, 2)]
    chat.say("нет")  # the upsell
    reply = chat.say("ещё один")
    assert reply.kind == "over_budget" and reply.total == 10170 and cart(chat) == [(PLOV, 2)]
    chat.say("нет")
    assert spent(chat) == 6780


@pytest.mark.parametrize("consent", ["да", "согласен на 10170"])
def test_consent_applies_exactly_the_announced_change(consent: str) -> None:
    chat = Chat()
    chat.say("два чайханских плова, потолок 6780")
    chat.say("нет")
    chat.say("ещё один")
    chat.say(consent)
    assert cart(chat) == [(PLOV, 3)]
    assert chat.say("ещё один").kind == "over_budget" and cart(chat) == [(PLOV, 3)]


def test_a_stale_yes_does_not_exceed_the_limit() -> None:
    chat = Chat()
    chat.say("два чайханских плова, потолок 6780")
    chat.say("нет")
    chat.say("ещё один")
    chat.say("а что в составе?")
    chat.say("да")
    assert cart(chat) == [(PLOV, 2)]


def test_a_named_drink_over_the_limit_is_asked_about() -> None:
    chat = Chat()
    chat.say("один чайханский плов до 3390")
    reply = chat.say("добавь компот")
    assert reply.kind == "over_budget" and reply.total == 4480 and cart(chat) == [(PLOV, 1)]


def test_a_per_person_limit_follows_the_number_of_people() -> None:
    chat = Chat()
    chat.say("до 3400 на человека, нас 3")
    chat.say("1")
    before = cart(chat)
    reply = chat.say("будет четверо")
    assert chat.state.slots.budget_total == 13600
    assert spent(chat) <= 13600
    assert reply.kind == "over_budget" or cart(chat) != before


def test_a_bare_new_number_after_the_cart_is_asked_about() -> None:
    chat = Chat()
    chat.say("плов чайханский")
    chat.say("нет")
    reply = chat.say("передумал, давай три")
    assert reply.kind == "question" and cart(chat) == [(PLOV, 1)] and chat.state.slots.people is None
    chat.say(reply.buttons[0].id)
    assert cart(chat) == [(PLOV, 3)]


def test_a_question_about_the_dish_shows_the_amount_in_the_cart() -> None:
    chat = Chat()
    chat.say("плов чайханский")
    chat.say("ещё одну такую же")
    reply = chat.say("а что в составе?")
    assert [(line.qty, line.amount) for line in reply.lines] == [(2, 6780)]


def test_one_drink_for_all_stays_one() -> None:
    chat = Chat()
    chat.say("плов чайханский на четверых")
    chat.say("нет")
    chat.say("один компот из сухофруктов на всех")
    assert dict(cart(chat))["Компот из сухофруктов"] == 1


def waiting() -> Chat:
    chat = Chat()
    chat.say("два чайханских плова, потолок 6780")
    chat.say("нет")
    chat.say("ещё один")
    return chat


@pytest.mark.parametrize("text", ["до 15000, у меня аллергия на орехи", "нет, у меня аллергия на арахис"])
def test_an_allergy_said_with_the_answer_is_not_lost(text: str) -> None:
    chat = waiting()
    chat.say(text)
    assert chat.state.slots.allergies and any("Аллергия" in note for note in chat.state.operator_notes)


@pytest.mark.parametrize("text", ["отмените заказ, 15000 это слишком", "позовите оператора, у меня есть 15000"])
def test_a_sum_said_with_another_request_is_not_consent(text: str) -> None:
    chat = waiting()
    chat.say(text)
    assert spent(chat) <= 6780


def test_a_bare_new_number_voids_the_announced_total() -> None:
    chat = Chat()
    chat.say("плов чайханский")
    chat.say("нет")
    chat.say("самовывоз в 19:00 картой")
    assert chat.state.quote
    chat.say("передумал, давай три")
    chat.say("да")
    assert not chat.orders


def test_a_held_change_leaves_no_note_for_the_kitchen() -> None:
    chat = Chat()
    chat.say("один чайханский плов до 3390")
    notes = list(chat.state.operator_notes)
    assert chat.say("добавь еще один плов без лука").kind == "over_budget"
    assert [n for n in chat.state.operator_notes if "лук" in n] == [n for n in notes if "лук" in n]
    chat.say("да")
    assert any("лук" in n for n in chat.state.operator_notes)


def test_yes_to_the_offered_drink_does_not_accept_more_portions() -> None:
    chat = Chat()
    reply = chat.say("один чайханский плов до 3390")
    assert reply.upsell
    chat.say("да, и плова три")
    assert spent(chat) <= 3390 + reply.upsell[0].amount
