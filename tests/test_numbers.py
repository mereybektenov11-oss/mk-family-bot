"""Sums written with thousands separators, and a number of guests that cannot be."""

import pytest

from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import menu
from tests.test_criteria import Say, say  # noqa: F401  (the fixture of the whole service)


@pytest.mark.parametrize(
    ("text", "sum_"),
    [
        ("бюджет 7.000", 7000),
        ("до 7.000 тенге", 7000),
        ("на двоих 7,000 ₸", 7000),
        ("12.500тг", 12500),
        ("до 40.000", 40000),
        ("бюджет 7.5 тысяч", 7500),
        ("до 2,5 тыс", 2500),
        ("7 000 тенге", 7000),
    ],
)
def test_thousands_are_not_read_as_units(text: str, sum_: int) -> None:
    assert parse(text, NluContext()).intent.budget_kzt == sum_


def test_a_clock_with_a_dot_is_still_a_time() -> None:
    time = parse("к 19.00", NluContext()).intent.time
    assert time and time.at == "19:00"


@pytest.mark.parametrize("text", ["Нас -3", "-3 человека", "нас 0 человек", "нас 1000000 человек", "-2 адам"])
def test_an_impossible_number_of_guests_is_asked_again(say: Say, text: str) -> None:  # noqa: F811
    assert menu()
    reply = say(text)
    assert any(mark in reply.text for mark in ("от 1 до 500", "1-ден 500")), reply.text
    assert not reply.options


@pytest.mark.parametrize("text", ["нас - 3", "нас — 3", "нас 3"])
def test_a_dash_between_words_is_not_a_minus(text: str) -> None:
    intent = parse(text, NluContext()).intent
    assert not intent.bad_people


@pytest.mark.parametrize(("text", "sum_"), [("тысяч пятнадцать", 15000), ("бюджет тыщ десять", 10000)])
def test_a_sum_with_the_thousands_said_first(text: str, sum_: int) -> None:
    assert parse(text, NluContext()).intent.budget_kzt == sum_


def test_a_cake_is_not_four_guests() -> None:
    assert parse("бизге торт керек туган кунге", NluContext()).intent.people is None


def test_a_childs_age_is_a_child_in_the_group() -> None:
    intent = parse("ребенку 5 лет, что можно ему", NluContext()).intent
    assert intent.children == 1 and intent.people is None and intent.action == "recommend"


def test_a_delivery_price_question_is_answered_with_delivery_terms(say: Say) -> None:  # noqa: F811
    text = say("сколько стоит доставка в Заречный").text
    assert "15" in text and "Taksim" not in text, text
