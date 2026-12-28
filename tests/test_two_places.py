"""One basket, several restaurants: each restaurant becomes its own order, one after another."""

import asyncio

from app.engine import step
from app.nlu import context, understand
from tests.helpers import NOW, Chat, cart_chat, menu


def first(word: str) -> str:
    return next(i.id for i in menu().items if word in i.name.lower() and i.group != "kids")


DONER, ROLL = first("донер"), first("ролл")


def other_place() -> str:
    assert menu().get(DONER).restaurant != menu().get(ROLL).restaurant
    return menu().get(ROLL).restaurant


def test_a_dish_of_another_restaurant_joins_the_basket() -> None:
    chat = cart_chat((DONER, 1))
    reply = chat.say(f"добавь {menu().get(ROLL).name}")
    if reply.options:
        reply = chat.say("1")
    assert [menu().get(x.item_id).restaurant for x in chat.state.cart] == [menu().get(DONER).restaurant]
    assert chat.state.later and {menu().get(x.item_id).restaurant for x in chat.state.later} == {other_place()}
    assert reply.later and other_place() in reply.text
    assert "switch_restaurant" not in chat.state.pending


def test_both_restaurants_are_ordered_one_after_another() -> None:
    chat = cart_chat((DONER, 1), fulfilment="pickup", payment="card", time={"asap": True})
    chat.say(f"добавь {menu().get(ROLL).name}")
    if chat.state.options:
        chat.say("1")
    while chat.state.stage != "quote":
        chat.say("нет" if chat.state.pending == ["upsell"] else "оформляем")
    reply = chat.say("да")
    assert reply.kind == "confirmed" and other_place() in reply.text
    assert chat.state.later == [] and chat.state.cart
    assert str(chat.state.stage) != "handed_off"
    reply = chat.say("да")
    while chat.state.stage != "quote":
        reply = chat.say("нет" if chat.state.pending == ["upsell"] else "оформляем")
    assert reply.quote and reply.quote.restaurant == other_place()
    chat.say("да")
    assert str(chat.state.stage) == "handed_off"
    assert [o.restaurant for o in chat.orders] == [menu().get(DONER).restaurant, other_place()]
    assert len({o.id for o in chat.orders}) == 2


def test_two_dishes_of_two_restaurants_in_one_message_are_both_kept() -> None:
    chat = Chat()
    for text in ("донер", "1"):
        chat.say(text)
    chat.say(f"добавь {menu().get(ROLL).name}")
    for _ in range(4):
        if chat.state.options:
            chat.say("1")
    places = {menu().get(x.item_id).restaurant for x in [*chat.state.cart, *chat.state.later]}
    assert len(places) == 2


def test_sushi_next_to_a_cart_is_a_dish_not_only_a_cuisine() -> None:
    chat = cart_chat((DONER, 1))
    ctx = context(menu(), chat.state)
    intent = asyncio.run(understand("добавь суши", ctx, None))
    assert intent.dish_query == "суши"
    both = asyncio.run(understand("донер и суши", context(menu(), Chat().state), None))
    assert [both.dish_query, *(w.query for w in both.also)] == ["донер", "суши"]


def test_a_dish_can_be_taken_out_of_the_other_restaurant() -> None:
    chat = cart_chat((DONER, 1))
    chat.say(f"добавь {menu().get(ROLL).name}")
    if chat.state.options:
        chat.say("1")
    chat.say(f"убери {menu().get(chat.state.later[0].item_id).name}")
    assert chat.state.later == [] and chat.state.cart


def test_the_second_wish_is_offered_after_the_first_choice() -> None:
    chat = Chat()
    intent = asyncio.run(understand("донер и суши", context(menu(), chat.state), None))
    chat.state = step(menu(), chat.state, intent, NOW).state
    assert next(option.restaurant for option in chat.state.options) == menu().get(DONER).restaurant
    chat.say("1")
    assert chat.state.options and all(o.restaurant != menu().get(DONER).restaurant for o in chat.state.options)
    chat.say("1")
    assert chat.state.cart and chat.state.later


def test_the_first_order_is_still_known_while_the_second_is_built() -> None:
    chat = cart_chat((DONER, 1), fulfilment="pickup", payment="card", time={"asap": True})
    chat.say(f"добавь {menu().get(ROLL).name}")
    if chat.state.options:
        chat.say("1")
    while chat.state.stage != "quote":
        chat.say("нет" if chat.state.pending == ["upsell"] else "оформляем")
    chat.say("да")
    intent = asyncio.run(understand("с какого заведения донер?", context(menu(), chat.state), None))
    reply = step(menu(), chat.state, intent, NOW).reply
    assert menu().get(DONER).restaurant in reply.text and menu().get(DONER).name in reply.text
