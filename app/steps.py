"""One question at a time with numbered answers: the way to finish an order when free text is not understood."""

from __future__ import annotations

from app.domain import Pending, Slot

# What the number stands for in the guest's own words (None: no preference), then the Russian and Kazakh labels.
Choice = tuple[str | None, str, str]
CHOICES: dict[Pending, tuple[Choice, ...]] = {
    "budget": (
        ("до 5000 на всех", "До 5 000 ₸", "5 000 ₸ дейін"),
        ("до 10000 на всех", "До 10 000 ₸", "10 000 ₸ дейін"),
        ("до 20000 на всех", "До 20 000 ₸", "20 000 ₸ дейін"),
        ("до 50000 на всех", "До 50 000 ₸", "50 000 ₸ дейін"),
        (None, "Не важно", "Маңызды емес"),
    ),
    "cuisine": (
        ("казахскую кухню", "Казахская", "Қазақ"),
        ("восточную кухню", "Восточная", "Шығыс"),
        ("турецкую кухню", "Турецкая", "Түрік"),
        ("азиатскую кухню", "Азиатская", "Азия"),
        ("европейскую кухню", "Европейская", "Еуропа"),
        (None, "Любая", "Бәрібір"),
    ),
    "spicy": (("острое", "Да", "Иә"), ("не острое", "Нет", "Жоқ")),
    "fulfilment": (("доставка", "Доставка", "Жеткізу"), ("самовывоз", "Самовывоз", "Өзім алып кетемін")),
    "zone": (("город", "Город", "Қала"), ("пригород", "Пригород", "Қала сырты")),
    "time": (
        ("как можно скорее", "Как можно скорее", "Мүмкіндігінше тез"),
        ("к 13:00", "К 13:00", "13:00-ге"),
        ("к 19:00", "К 19:00", "19:00-ге"),
        ("к 20:00", "К 20:00", "20:00-ге"),
    ),
    "payment": (
        ("наличными", "Наличными", "Қолма-қол"),
        ("картой", "Картой", "Картамен"),
        ("Kaspi", "Kaspi", "Kaspi"),
    ),
    "upsell": (("да", "Да", "Иә"), ("нет", "Нет", "Жоқ")),
    "switch_restaurant": (("да", "Да", "Иә"), ("нет", "Нет", "Жоқ")),
    "cancel_order": (("да", "Да", "Иә"), ("нет", "Нет", "Жоқ")),
}
# The last step is a word on purpose: a second tap on the previous number must not place the order.
# Asked in this order while the order is still empty.
FIRST: tuple[Slot, ...] = ("people", "budget", "cuisine", "spicy")
