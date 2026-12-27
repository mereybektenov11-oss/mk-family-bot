import random
from datetime import timedelta

import pytest

from app.domain import Intent, SessionState
from app.engine import step
from tests.helpers import NOW, Chat, at, cart_chat, menu, note_codes, slot_of


def test_expiring_quote_and_restart() -> None:
    chat = cart_chat(("MK009", 1), fulfilment="pickup", time={"asap": True}, payment="card")
    first = chat.say("дальше")
    second = chat.say("да", NOW + timedelta(minutes=16))
    assert first.quote and second.quote and first.quote.id != second.quote.id
    assert not chat.orders
    chat.say("да", NOW + timedelta(minutes=18))
    assert chat.orders == [second.quote]
    assert chat.say("отмена").kind == "operator"
    chat.say("донер из курицы")
    assert chat.state.order_seq == 1 and not chat.state.slots.payment


def test_options_and_info() -> None:
    s = SessionState(session_id="s")
    first = step(menu(), s, Intent(action="recommend", people=2, budget_kzt=10000), NOW)
    other = step(menu(), first.state, Intent(action="another"), NOW)
    assert other.reply.options and all(o.lines[0].item_id not in first.state.shown_items for o in other.reply.options)
    cheap = step(menu(), first.state, Intent(action="cheaper"), NOW)
    assert max(o.total for o in cheap.reply.options) < min(o.total for o in first.reply.options)
    assert "cheapest_shown" in note_codes(step(menu(), cheap.state, Intent(action="cheaper"), NOW).reply)
    info = step(menu(), s, Intent(action="info", dish_query="донер из курицы"), NOW)
    assert not info.state.cart and info.reply.options
    added = step(menu(), info.state, Intent(action="answer", yes_no="yes"), NOW)
    assert added.state.cart and [e.kind for e in added.events] == ["upsell_offered"]


def test_walks() -> None:
    phrases = [
        "привет",
        "да",
        "нет",
        "1",
        "2",
        "дальше",
        "отмена",
        "самовывоз",
        "город",
        "пригород",
        "доставка",
        "наличными",
        "картой",
        "как можно скорее",
        "на 19:00",
        "улица Примерная 1",
        "донер из курицы",
        "айран",
        "плов",
        "бешбармак",
        "без острого",
        "острое",
        "нас двое",
        "на троих",
        "до 7000",
        "хочу есть",
        "корзина",
        "убери айран",
        "оператор",
        "сделай скидку",
        "тамак керек",
        "иа",
        "жоқ",
        "сейчас",
        "казахская кухня",
        "Wok Point",
        "без лука",
        "кофе",
        "стейк",
        "ыпкварп щшо",
    ]
    rng = random.Random(417)
    for _ in range(300):
        chat = Chat()
        offered = set()
        for _ in range(12):
            before = chat.state
            phrase = rng.choice(phrases)
            r = chat.say(phrase)
            s = chat.state
            assert s.questions_asked <= 2 and len(r.buttons) <= 3 and all(len(b.title) <= 20 for b in r.buttons)
            assert len({menu().get(line.item_id).restaurant for line in s.cart}) <= 1
            if r.upsell:
                assert len(r.upsell) == 1 and s.order_seq not in offered
                offered.add(s.order_seq)
            if r.kind == "confirmed":
                assert before.pending == ["confirm"] and phrase in ("да", "иа") and chat.orders[-1] == before.quote
            if s.slots.spicy == "no":
                assert not any(menu().get(line.item_id).spicy for o in r.options for line in o.lines)


def test_edit_during_checkout() -> None:
    chat = cart_chat(("MK009", 1), fulfilment="pickup", time={"asap": True}, payment="card")
    chat.say("дальше")
    result = step(menu(), chat.state, Intent(action="show_cart", payment="cash"), NOW)
    assert result.reply.quote and result.reply.quote.payment == "cash"
    no = step(menu(), result.state, Intent(action="answer", yes_no="no"), NOW)
    yes = step(menu(), no.state, Intent(action="answer", yes_no="yes"), NOW)
    assert not yes.order


def test_switch_and_allergy() -> None:
    chat = cart_chat(("MK009", 1))
    chat.say("аллергия на орехи")
    chat.say("плов")
    if chat.state.pending == ["dish_choice"]:
        chat.say("1")
    assert chat.state.pending == ["switch_restaurant"]
    cart = chat.state.cart
    chat.say("нет")
    assert chat.state.cart == cart
    chat.say("отмена")
    chat.say("донер из курицы")
    assert chat.state.slots.allergies


def test_allergen_reported_after_quote() -> None:
    chat = cart_chat(("MK009", 1), fulfilment="pickup", time={"asap": True}, payment="cash")
    assert chat.say("дальше").quote
    allergy = Intent(action="recommend", allergies=["курица"])
    result = step(menu(), chat.state, allergy, NOW)
    assert "allergy_operator" in note_codes(result.reply)
    assert not result.state.quote and result.state.cart
    assert not step(menu(), result.state, Intent(action="answer", yes_no="yes"), NOW).order


def test_dish_options_survive_time_answer() -> None:
    chat = Chat()
    choices = chat.say("плов").options
    assert len(choices) > 1
    reply = chat.say("на 19:00")
    assert reply.slots and chat.state.options == choices
    chat.say("2")
    assert chat.state.cart[0].item_id == choices[1].lines[0].item_id


def test_order_with_several_dishes_and_changes() -> None:
    chat = Chat()
    chat.say("донер бокс из говядины, 2 колы и лепешку")
    assert not chat.state.dish_queue or chat.state.pending == ["dish_choice"]
    chat = cart_chat(("MK049", 1))
    chat.say("добавь колу")
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK049", 2)]
    chat.say("одну колу убери")
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK049", 1)]


def test_tomorrow_survives_a_new_hour() -> None:
    chat = cart_chat(("MK049", 1), fulfilment="pickup")
    chat.say("завтра в 12:00")
    slot = slot_of(chat.say("лучше в 13:00"), "pickup")
    assert slot.at == at(13, 0, 29)


def test_kitchen_wish_is_not_a_diet() -> None:
    chat = cart_chat(("MK049", 1))
    reply = chat.say("картофель фри 140 гр без соуса")
    assert "kitchen_note" in note_codes(reply) and not chat.state.slots.exclude
    assert any("без соус" in note for note in chat.state.operator_notes)


@pytest.mark.parametrize("question", ["это халяль?", "скидку сделаете?", "вы робот?", "какие у вас рестораны?"])
def test_allergy_next_to_a_question_is_kept(question: str) -> None:
    chat = Chat()
    chat.say(f"у меня аллергия на орехи, {question}")
    assert chat.state.slots.allergies == ["орехи"]
    assert any("орехи" in note for note in chat.state.operator_notes)


def test_corrected_number_replaces_the_old_one() -> None:
    chat = cart_chat(("MK103", 4))
    chat.say("хотя нет, бургеров два, без лука")
    assert any("без лук" in note for note in chat.state.operator_notes)
    assert [(line.item_id, line.qty) for line in chat.state.cart] == [("MK103", 2)]


def test_session_does_not_grow_without_end() -> None:
    chat = Chat()
    for i in range(12):
        words = ", ".join(f"аллерген{chr(1072 + i)}{chr(1072 + j)}" for j in range(9))
        chat.say(f"аллергия на {words}")
    assert len(chat.state.slots.allergies) <= 20 and len(chat.state.operator_notes) <= 31
    assert any("больше" in note for note in chat.state.operator_notes)
