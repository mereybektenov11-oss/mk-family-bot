from app.domain import TimeWish
from app.rules import delivery_info, find_slot
from tests.helpers import at, menu


def test_delivery() -> None:
    assert delivery_info(7000, "city").free
    assert delivery_info(7000, "suburb").missing == 8000
    assert find_slot(None, "delivery", at(23, 30), None).reason == "after_close"
    assert find_slot(None, "delivery", at(15), TimeWish(at="16:02")).at == at(16, 2)
    assert find_slot(None, "delivery", at(8), None).reason == "before_open"
    assert find_slot(None, "delivery", at(23), None).at == at(10, 0, 29)
    assert find_slot(None, "delivery", at(18, 51), TimeWish(in_minutes=10)).at == at(19, 55)
    assert find_slot(None, "delivery", at(15), TimeWish(day="tomorrow")).at == at(10, 0, 29)
    assert find_slot(None, "pickup", at(15), TimeWish(at="13:00")).reason == "min_60"


def test_branches() -> None:
    r = menu().restaurant("AFSONA")
    assert find_slot(r, "pickup", at(0, 30), None).at == at(1, 30)
    slot = find_slot(r, "pickup", at(1), None)
    assert slot.at == at(9) and slot.reason == "after_close"
    assert find_slot(r, "pickup", at(22), TimeWish(at="01:00")).at == at(1, 0, 29)
    t = menu().restaurant("Traveler's Coffee")
    assert find_slot(t, "pickup", at(8), None).branch == t.branches[0].address
    assert find_slot(t, "pickup", at(0, 15), None).branch == t.branches[1].address


def test_reason_names_the_real_obstacle() -> None:
    night = find_slot(None, "delivery", at(15), TimeWish(at="03:00"))
    assert (night.at, night.reason) == (at(10, 0, 29), "after_close")
    morning = find_slot(None, "delivery", at(8), TimeWish(asap=True))
    assert (morning.at, morning.reason) == (at(10), "before_open")
    assert find_slot(None, "delivery", at(15), TimeWish(at="15:10")).reason == "min_60"
