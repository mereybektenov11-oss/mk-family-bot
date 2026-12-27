import re
from pathlib import Path

import pytest

from app import planner
from app.domain import Slots
from app.menu import load_menu
from tests.helpers import menu, words_of


def test_tags() -> None:
    m = menu()
    assert len(m.items) == 763
    assert m.get("MK009").protein == "meat" and m.get("MK009").spicy_warning
    assert m.line("MK009", 3).amount == 3 * m.get("MK009").price_kzt
    forbidden = re.compile(r"\b(говяж|фарш|куриц|утк|птиц|кревет|семг|лосос|конин|печень|суджук|бекон|тунц|бульон)")
    for item in m.items:
        if item.protein == "none":
            assert item.description or item.composition
            assert not forbidden.search(words_of(item.id)), item.id
    assert [m.get(k).serves for k in ("MK326", "MK327", "MK328", "MK405", "MK517", "MK572")] == [6, 4, 5, 4, 3, 6]
    assert m.get("MK572").serves_estimated
    assert m.get("MK166").protein == "meat"
    assert m.mentions(m.get("MK166"), "орехи")
    assert m.get("MK041").group == "bread"
    assert m.get("MK085").group == "snack"
    assert not m.get("MK330").serves_estimated
    assert m.get("MK330").serves == 5


def test_matching() -> None:
    m = menu()
    item = m.items[0].model_copy(update=dict(name="барбарис лукум чайханский", composition="луковые фисташки сыр"))
    assert all(m.mentions(item, w) for w in ("лук", "орехи", "молоко"))
    assert not any(m.mentions(item, w) for w in ("рис", "чай", "лукумчик"))
    assert not m.mentions(item.model_copy(update={"composition": ""}), "лук")
    assert not m.search("пицца с ананасами", "Sarqyt")
    assert m.similar("пицца с ананасами")[0].id == "MK075"
    assert [i.id for i in m.search("«Донер из курицы»")] == ["MK009"]
    for query in ("кофе", "шай", "палау", "ет асу", "стейк", "капучино"):
        assert m.search(query)
    assert not m.similar("щыщыщ")
    assert m.search("капучинно")
    assert all(i.group != "drink" for i in m.search("ананас"))
    assert all(i.name == "Пицца «Маргарита»" for i in m.search("ПИЦЦА Маргарита"))


@pytest.mark.parametrize("data", ['{"bad":{}}', '{"MK009":{"typo":1}}'])
def test_bad_override(tmp_path: Path, data: str) -> None:
    path = tmp_path / "bad.json"
    path.write_text(data, encoding="utf8")
    with pytest.raises(ValueError):
        load_menu(overrides=path)


def test_hidden_allergens_are_found() -> None:
    menu = load_menu()
    nutella = next(i for i in menu.items if "нутелл" in i.description.lower())
    assert menu.mentions(nutella, "орехи") and menu.mentions(nutella, "молоко")


def test_one_word_search_prefers_the_real_thing() -> None:
    menu = load_menu()
    assert menu.search("чай")[0].group == "drink"
    assert {i.restaurant for i in menu.search("плов")} > {"Afsona Family"}
    assert menu.search("суши")


@pytest.mark.parametrize(
    ("allergy", "word"),
    [
        ("рыбу", "анчоус"),
        ("рыба", "икр"),
        ("яйца", "майонез"),
        ("лактозу", "сыр"),
        ("глютен", "багет"),
        ("сою", "соев"),
    ],
)
def test_allergy_covers_derived_products(allergy: str, word: str) -> None:
    menu = load_menu()
    found = [i for i in menu.items if re.search(rf"\b{word}", f"{i.name} {i.composition} {i.description}".lower())]
    missed = [i.name for i in found if not menu.mentions(i, allergy)]
    assert not missed


def test_undescribed_food_is_not_offered_to_allergic_guests() -> None:
    menu = load_menu()
    slots = Slots(people=2, allergies=["орехи"])
    for item in menu.items:
        if item.group != "drink" and not (item.composition + item.description).strip():
            assert not planner.allowed(menu, item, slots)


@pytest.mark.parametrize(
    ("query", "word"),
    [
        ("колу", "кола"),
        ("коки", "кола"),
        ("шаурму", "донер"),
        ("картошку", "картофель"),
        ("воды", "вода"),
        ("сока", "сок"),
        ("кашу", "каша"),
        ("чайку", "чай"),
        ("палау", "плов"),
    ],
)
def test_everyday_word_forms(query: str, word: str) -> None:
    found = load_menu().search(query)
    assert found and all(word in item.name.lower().replace("coca-cola", "кола") for item in found)


def test_coffee_means_drinks() -> None:
    assert {item.group for item in load_menu().search("кофе", None, 99)} == {"drink"}
