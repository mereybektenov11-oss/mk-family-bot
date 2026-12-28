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


@pytest.mark.parametrize(
    "text",
    [
        "у нас 5000 на двоих",
        "Нас трое, у нас 9000",
        "у нас 5000",
        "для нас 5000 много",
        "нас 1000 на человека",
        "екі адамбыз, 5000 адам басына",
        "3000 адам басына",
        "нас 4, 3000 чел",
        "мы на -2 этаже, нас 3, до 9000",
        "оставьте на -1 этаже",
        "стол на 5 -6 человек до 30000",
        "бюджет 10000 гостей 5",
        "нас двое тысяч пять",
        "у нас 0 идей, посоветуйте на двоих до 8000",
    ],
)
def test_ordinary_phrases_are_not_blamed(text: str) -> None:
    assert not parse(text, NluContext()).intent.bad_people, text


@pytest.mark.parametrize("text", ["донер төрт керек", "самса төрт бересіз бе", "донер торт керек", "төрт керек"])
def test_four_in_kazakh_stays_a_number(text: str) -> None:
    intent = parse(text, NluContext()).intent
    assert 4 in (intent.quantity, intent.people), intent


def test_a_grown_son_is_not_a_child() -> None:
    assert parse("сыну 25 лет, нас 10, до 50000", NluContext()).intent.children is None


@pytest.mark.parametrize("text", ["-3", "0"])
def test_an_impossible_answer_to_the_guest_question_is_asked_again(text: str) -> None:
    intent = parse(text, NluContext(pending=["people"])).intent
    assert intent.bad_people and intent.people is None, intent


@pytest.mark.parametrize(
    ("text", "people", "sum_"),
    [
        ("екі адамбыз, 5000 адам басына", 2, 5000),
        ("бюджет 10000 гостей 5", 5, 10000),
        ("мы на -2 этаже, нас 3, до 9000", 3, 9000),
        ("у нас 5000 на двоих", 2, 5000),
    ],
)
def test_guests_and_sum_are_both_kept(text: str, people: int, sum_: int) -> None:
    intent = parse(text, NluContext()).intent
    assert (intent.people, intent.budget_kzt) == (people, sum_)


def test_after_a_bad_number_the_bot_waits_and_takes_the_next_one(say: Say) -> None:  # noqa: F811
    session = "11111111-1111-4111-8111-111111111111"
    say("хотим поесть", session=session)
    asked = say("-3", session=session)
    assert asked.kind == "question" and not asked.options and asked.questions == ["people"], asked.text
    text = say("4", session=session).text
    assert "четверых" in text or "4" in text, text


@pytest.mark.parametrize(
    ("text", "people"),
    [
        ("0 детей, 2 взрослых", 2),
        ("0 аллергий, нас 3", 3),
        ("0 идей, нас двое", 2),
        ("доставка -1 этаж, 3 человека", 3),
    ],
)
def test_a_zero_or_a_dash_inside_a_longer_answer_is_not_the_guest_number(text: str, people: int) -> None:
    intent = parse(text, NluContext(pending=["people"])).intent
    assert not intent.bad_people and intent.people == people, intent


@pytest.mark.parametrize(
    ("text", "people"),
    [
        ("заказ -3 человека, до 9000", 3),
        ("доставка -3 человека, до 9000", 3),
        ("обед на завтра -5 человек, 20000", 5),
        ("бюджет 9000 тг -3 человека", 3),
        ("ужин -4 персоны", 4),
    ],
)
def test_a_hyphen_used_as_a_dash_is_not_a_minus(text: str, people: int) -> None:
    intent = parse(text, NluContext()).intent
    assert not intent.bad_people and intent.people == people, intent


@pytest.mark.parametrize("text", ["-3 человека", "нас будет -3 человека", "мы -2 человека"])
def test_a_negative_number_of_guests_is_still_asked_again(text: str) -> None:
    assert parse(text, NluContext()).intent.bad_people


@pytest.mark.parametrize("text", ["бюджет -10000 на двоих", "нас двое, бюджет -10 000"])
def test_a_dash_after_the_word_budget_keeps_the_sum(text: str) -> None:
    intent = parse(text, NluContext()).intent
    assert (intent.people, intent.budget_kzt) == (2, 10000), intent


def test_a_long_number_with_a_dash_is_money_not_guests() -> None:
    intent = parse("-5000", NluContext(pending=["people"])).intent
    assert not intent.bad_people and intent.budget_kzt == 5000, intent


@pytest.mark.parametrize("first", ["нас -3 человека, до 9000, азиатское", "азиатское до 9000, нас 0"])
def test_what_came_with_a_bad_number_is_not_asked_again(first: str, say: Say) -> None:  # noqa: F811
    session = "22222222-2222-4222-8222-222222222222"
    say(first, session=session)
    reply = say("4", session=session)
    assert reply.kind == "proposal" and "9 000" in reply.text.replace("\xa0", " "), reply.text


@pytest.mark.parametrize(
    ("text", "kind"), [("отмените заказ, нас 0 человек", "cancelled"), ("позовите оператора, нас 0", "operator")]
)
def test_a_bad_number_does_not_swallow_a_request(text: str, kind: str, say: Say) -> None:  # noqa: F811
    session = "33333333-3333-4333-8333-333333333333"
    say("нас двое, до 7000", session=session)
    say("1", session=session)
    assert say(text, session=session).kind == kind


def test_a_named_dish_survives_a_bad_number(say: Say) -> None:  # noqa: F811
    reply = say("нас -3, 2 донера", session="44444444-4444-4444-8444-444444444444")
    assert "онер" in reply.text, reply.text


@pytest.mark.parametrize(
    "text", ["0 острого", "0 аллергий", "нас 3, у нас 0 аллергий, до 9000", "у нас 0 острого, нас 3"]
)
def test_a_zero_of_something_else_is_not_zero_guests(text: str) -> None:
    for pending in ([], ["people"]):
        assert not parse(text, NluContext(pending=pending)).intent.bad_people, pending


@pytest.mark.parametrize("text", ["нас трое, у нас -9000", "у нас -9000, нас 3"])
def test_a_long_number_after_us_is_money(text: str) -> None:
    intent = parse(text, NluContext()).intent
    assert (intent.people, intent.budget_kzt) == (3, 9000), intent
