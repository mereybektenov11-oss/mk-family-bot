from __future__ import annotations

import pytest

from app.domain import SessionState
from app.nlu import context, private
from app.nlu.rules import parse
from tests.helpers import menu


def hidden(text: str) -> bool:
    ctx = context(menu(), SessionState(session_id="t"))
    return private(text, ctx, parse(text, ctx).intent)


@pytest.mark.parametrize(
    "text",
    ["әйтеке би 12", "Абылхаир хана 50", "абая пятнадцать", "везите на Маресьева", "ЖК Нурсат", "офис 305",
     "Заречный-3",
     "я Айгуль", "это Марат", "для Ерлана", "ivan@mail.ru", "карта 4400", "мой телефон +7(701)", "жк нурсат",
     "абая тридцать", "абая сорок пять", "абая сто двадцать", "ВЕЗИТЕ НА МАРЕСЬЕВА", "Здравствуйте. Айгуль",
     "запишите Aigul", "Айгуль, хочу плов",
     "әйтеке би он бес", "әйтеке би үш", "Здравствуйте. Айгуль, хочу плов", "Абылхаир хана тридцать",
     "Есет батыра пять",
     "Маресьев сорок пять"],
)  # fmt: skip
def test_personal_data_stays_here(text: str) -> None:
    assert hidden(text)


@pytest.mark.parametrize(
    "text",
    ["ужин на четверых до 15 тысяч, не острое", "Хочу Бешбармак и Плов на 4", "что есть в Afsona или Сарқыт?",
     "Здравствуйте! Нас двое, Казахскую кухню", "оплата Каспи, к 19:30", "Маған екі Лағман беріңізші",
     "два плова и три самсы", "балаларға ащы емес бірдеңе", "пиццу Маргарита и Цезарь",
     "НУЖЕН УЖИН НА ДВОИХ", "ужин на двоих до пятнадцати тысяч", "бюджет двадцать тысяч",
     "Здравствуйте. Хочу плов", "Здравствуйте, ужин на двоих",
     "Сәлем, екі адамбыз", "Плов, самса и чай", "нас двадцать пять человек", "отыз адамға тамақ керек",
     "Здравствуйте! Хочу плов", "заказ из Taksim Fast Food"],
)  # fmt: skip
def test_an_order_reaches_the_model(text: str) -> None:
    assert not hidden(text)
