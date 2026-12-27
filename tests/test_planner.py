import pytest

from app import planner
from app.domain import CartLine, Cuisine, Slots
from app.menu import load_menu
from app.planner import cheapest, propose, upsell
from tests.helpers import check_lines, menu


def test_meals() -> None:
    m = menu()
    assert [o.total for o in cheapest(m, Slots(people=3))] == [4470, 4770]
    assert {o.total for o in propose(m, Slots(people=6, cuisine="kazakh"))} == {37990, 47940}
    options = propose(m, Slots(people=12, budget_kzt=40000))
    assert len({o.restaurant for o in options}) == 2
    for o in options:
        check_lines(o.lines, o.total)
        assert o.serves >= 12 and o.total <= 40000
        assert len({x.group for x in o.lines}) >= 2
        assert sum(x.qty for x in o.lines if x.group == "main") >= 6


def test_filters() -> None:
    m = menu()
    s = Slots(people=2, cuisine="asian", budget_kzt=3500, budget_scope="per_person", spicy="no")
    options = propose(m, s)
    assert options and all(o.restaurant == "Wok Point" and o.total <= 7000 for o in options)
    assert all(not m.get(x.item_id).spicy for o in options for x in o.lines)
    assert propose(m, s.model_copy(update={"budget_kzt": 10000}), closed={"Wok Point"})[0].restaurant == "Afsona Family"
    assert any(x.group == "kids" for o in propose(m, Slots(people=3, children=1)) for x in o.lines)
    veg = propose(m, Slots(vegetarian=True, people=2, budget_kzt=9000))
    assert veg and all(m.get(x.item_id).protein == "none" for o in veg for x in o.lines)


def test_pairing() -> None:
    m = menu()
    cart = [CartLine(item_id="MK009", qty=1)]
    assert upsell(m, cart, Slots())[0].item_id == "MK044"
    assert upsell(m, [CartLine(item_id="MK001", qty=1)], Slots())[0].group == "salad"
    assert not propose(m, Slots(people=3, budget_kzt=500))
    assert not cheapest(m, Slots(restaurant="AFSONA"), closed={"AFSONA"})
    assert upsell(m, cart, Slots(exclude=["молоко"]))[0].item_id != "MK044"
    assert upsell(m, [CartLine(item_id="MK302", qty=1)], Slots())[0].group == "drink"


@pytest.mark.parametrize("budget", [None, 7000, 12000, 20000])
@pytest.mark.parametrize("cuisine", ["asian", "kazakh", "eastern", "turkish"])
def test_cuisine_request_gets_that_cuisine(cuisine: Cuisine, budget: int | None) -> None:
    menu = load_menu()
    for option in planner.propose(menu, Slots(people=2, cuisine=cuisine, budget_kzt=budget)):
        name = option.lines[0].name.lower()
        assert not any(word in name for word in ("пицца", "бургер", "сэндвич"))
