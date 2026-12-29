"""Menu loading, derived tags and search."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.config import ROOT
from app.domain import Group, MenuItem, Protein, ReplyLine, Restaurant, RestaurantName
from app.text import fold, roots, stem, tokens

MENU_PATH = ROOT / "data" / "menu.json"
OVERRIDES_PATH = ROOT / "data" / "menu_overrides.json"

_GROUPS: dict[str, Group] = {
    "Комбо": "set",
    "Блюда на компанию": "set",
    "Детское меню": "kids",
    "Хлеб": "bread",
    "Гарнир": "side",
    "Гарниры": "side",
    "Соусы": "sauce",
    "Супы": "soup",
    "Салат": "salad",
    "Салаты": "salad",
    "Завтраки": "breakfast",
    "Сладкие завтраки": "breakfast",
    "Боул брекфест": "breakfast",
    "Снеки": "snack",
    "Горячие закуски": "snack",
    "Холодные закуски": "snack",
    "Авторский чай": "drink",
    "Лимонады": "drink",
    "Пахлава": "dessert",
    "Десерты": "dessert",
    "Сладости к чаю": "dessert",
}


def _group(category: str, name: str, weight: int | None) -> Group:
    if category in ("Гарнир", "Гарниры") and "лепешка" in name.lower():
        return "bread"
    if category in _GROUPS:
        return _GROUPS[category]
    if "напитки" in category.lower():
        return "drink"
    words = roots(name)
    if category == "Спешл меню":
        if words & roots("латте лимонад чай айс кофе"):
            return "drink"
        if "салат" in words:
            return "salad"
        if words & roots("завтрак менемен бенедикт"):
            return "breakfast"
        if words & roots("стрипсы наггетсы палочки якитори"):
            return "snack"
        if "вафли" in name.lower():
            return "dessert"
    if category in ("Выпечка", "Выпечка и хлеб", "Закуски") and words & roots("хлеб хлебная нан лепешка симит"):
        return "bread"
    if category.startswith("Выпечка") or words & roots("самса чебуреки хачапури баурсаки"):
        return "pastry"
    if "онигири" in name.lower() or (
        (category in ("Роллы", "Японская кухня") or "ролл" in words) and weight is not None and weight < 200
    ):
        return "snack"
    if category == "Закуски" and not re.search(r"бургер|сэндвич|ролл", name.lower()):
        return "snack"
    return "main"


_FISH = re.compile(
    r"\b(?:рыб|семг|лосос|осетр|судак|сазан|тунец|тунц|кревет|краб|морепродукт|"
    r"угорь|угря|кальмар|мидии|форел|дорад|анчоус|икр|балык|балық|фиш\b|окун|скумбри|треск|сельд|сибас|унаги)"
)
_MEAT = re.compile(
    r"\b(?:мяс|говя|телят|баран|бараш|ягн|конин|казы|жая\b|куриц|курин|цыпл|чикен|фарш|колбас|суджук|пеппер|пепер|"
    r"ветчин|бекон|индей|индюш|утк|утин|кость\b|костный|верблюж|печен[ьи]|сердеч|потрох|субпродукт|желуд|"
    r"птиц|сосиск|салями|ребр|ребер|корейк|свинин|ростбиф|бефстроганов|бульон|биф|"
    r"митбол|фрикадел|тавук|товук|бастурм|брискет|теляч|гусин|конск|ет\b|chicken|beef|"
    r"кабырга|крылыш|грудинк|курят|курдюк|сервелат|язык\b)"
)
_UNCLEAR = re.compile(
    r"\b(?:мант|самс|чебурек|донер|дурум|шашлы|кебаб|люля|плов|бешбармак|лагман|шницел|пельмен|"
    r"котлет|куырдак|долм|чучвар|стейк|кефте|кофте|наггетс|стрипс|рамен|ролл|суп|воккер|гювеч|"
    r"болоньез|цезар|ассорти|пиде|равиол|лазан|нарын|печен|чопшиш|"
    r"фрикасе|кесадиль|филадельфи)|бургер|burger"
)


def _protein(group: Group, text: str, details: str) -> Protein:
    if _FISH.search(text):
        return "fish"
    if _MEAT.search(text):
        return "meat"
    if not details.strip() or group in ("soup", "set") or _UNCLEAR.search(text):
        return "unknown"
    return "none"


_COUNT = re.compile(r"\b(\d+)(?:\s*[-–—]\s*\d+)?\s*(?:[хx]\b|персон|человек)")


def _item(row: dict[str, Any], override: dict[str, Any]) -> MenuItem:
    extra = override.keys() - {"why", "serves", "serves_estimated", "protein", "group"}
    if extra:
        raise ValueError(f"Unknown override fields: {extra}")
    group = _group(row["category"], row["name"], row["weight_g"])
    details = f"{row['composition']} {row['description']}"
    text = f"{row['name']} {details}".lower().replace("ё", "е")
    count = _COUNT.search(text)
    serves = int(count[1]) if count else 2 if "на двоих" in text else 1
    spicy = row["spiciness"] == "острое"
    note = row["spiciness_note"]
    warning = note if not spicy and re.search("перц|пикант|остринк", note.lower()) else None
    tags = dict(group=group, protein=_protein(group, text, details), serves=serves, spicy=spicy, spicy_warning=warning)
    return MenuItem.model_validate(row | tags | override)


_ALLERGENS = {
    stem(key): roots(key + " " + values)
    for key, values in {
        "кукуруза": "кукурузный кукурузная кукурузное кукурузные кукурузным кукурузной кукурузой початок",
        "грибы": "шампиньон шампиньоны шампиньонами шиитаке вешенки опята",
        "орехи": "орех ореховый грецкий грецкие орешки арахис арахисовый фисташек "
        "фисташки миндаль фундук кешью пекан фисташковый миндальный "
        "нутелла nutella песто пралине марципан гранола",
        "молоко": "молочный молочная сыр сливки сливочный сливочная творог сметана айран кефир йогурт "
        "моцарелла пармезан брынза шубат кумыс кымыз фета сулугуни чеддер маскарпоне латте капучино пломбир "
        "мороженое кисломолочный сырники сырный балкаймак курт страчателла "
        "каймак чиз дорблю гауда гальбани galbani нутелла nutella бешамель раф",
        "глютен": "мука пшеница пшеничная тесто хлеб лепешка лаваш "
        "багет чиабатта бриошь кляр сухарики круассан манты пельмени чебурек самса бургер донер дурум "
        "булочка паста лапша панировка пицца круассан спагетти удон "
        "пиде пиццета хачапури баурсак баурсаки пахлава пирожное торт чизкейк фетучини равиоли равиолли лагман "
        "рамен блины панкейк вафли гренки симит сэндвич бургер гамбургер чизбургер chickenburger шницель наггетсы "
        "булгур бидай кесадилья тост балиш гуштли",
        "рыба": "семга тунец тунца лосось форель осетр осетрина балык судак сазан угорь унаги анчоус "
        "анчоусы икра масаго тобико дорадо сибас скумбрия треска сельдь окунь филадельфия",
        "морепродукты": "краб краба крабовый креветки креветка мидии кальмар осьминог икра масаго",
        "яйца": "яичница омлет желток глазунья меланж скрэмбл майонез бенедикт менемен шакшука",
        "лактоза": "молоко",
        "соя": "соевый соевая соевым эдамаме тофу",
        "мед": "медовый медовая медом",
        "кунжут": "кунжутный кунжутная сезам тахини тахина",
    }.items()
}
_ALLERGENS[stem("лактоза")] = _ALLERGENS[stem("молоко")] | _ALLERGENS[stem("лактоза")]
_STOP = set(
    [
        "мен",
        "пен",
        "бен",
        "я",
        "хочу",
        "хотим",
        "можно",
        "пожалуйста",
        "можете",
        "покажите",
        "принесите",
        "закажем",
        "хотел",
        "бы",
        "хотела",
        "дайте",
        "дай",
        "мне",
        "нам",
        "на",
        "с",
        "со",
        "из",
        "и",
        "в",
        "по",
        "для",
        "а",
        "к",
        "еще",
        "добавь",
        "добавьте",
        "закажи",
        "заказать",
        "возьму",
        "порцию",
        "порции",
        "один",
        "одну",
        "два",
        "две",
        "шт",
        "керек",
        "маған",
        "бер",
    ]
)
_ALIASES = {
    stem(fold(key)): roots(values)
    for key, values in {
        "шай": "чай",
        "су": "вода бонаква",
        "сусын": "напиток",
        "ет": "мясо",
        "тауық": "курица",
        "балық": "рыба балык",
        "нан": "хлеб лепешка нан",
        "палау": "плов",
        "бешбармақ": "бешбармак",
        "бауырсақ": "баурсак",
        "сорпа": "сорпа шурпа шорпа сорпасы",
        "айран": "айран",
        "кофе": "кофе капучино латте американо раф эспрессо",
        "вок": "wok вок воккер",
        "суши": "суши ролл",
    }.items()
}
_DRINK = roots(
    "напиток чай кофе американо раф латте эспрессо капучино кола coca cola сок морс компот айран шубат кумыс кымыз "
    "лимонад вода фреш смузи коктейль милкшейк спрайт фанта фьюз боржоми мохито бонаква "
    "айс ти бамбл ред булл тоник"
)
_NOUNS = roots("пицца бургер ролл пиде салат суп паста лагман кебаб донер чай плов стейк дурум боул")


def _index(item: MenuItem) -> frozenset[str]:
    words = roots(item.name)
    category = roots(item.category) & _NOUNS
    if len(category) == 1 and not (stem("паста") in category and "wok" in words):
        words = words | category
    if item.group == "soup":
        words = words | roots("суп")
    if item.group == "drink":
        words = words | roots("напиток")
    if item.group == "bread":
        words = words | roots("хлеб")
    if item.group in ("dessert", "pastry"):
        words = words | roots("десерт")
    return words


class Menu:
    def __init__(self, items: Iterable[MenuItem], restaurants: Iterable[Restaurant]) -> None:
        self.items: tuple[MenuItem, ...] = tuple(items)
        self.restaurants: tuple[Restaurant, ...] = tuple(restaurants)
        self._by_id = {item.id: item for item in self.items}
        self._restaurants = {r.name: r for r in self.restaurants}
        self._index = {i.id: _index(i) for i in self.items}
        self._names = {i.id: tokens(i.name) for i in self.items}

    def get(self, item_id: str) -> MenuItem:
        return self._by_id[item_id]

    def restaurant(self, name: RestaurantName) -> Restaurant:
        return self._restaurants[name]

    def of(self, name: RestaurantName) -> tuple[MenuItem, ...]:
        return tuple(i for i in self.items if i.restaurant == name)

    def line(self, item_id: str, qty: int) -> ReplyLine:
        item = self.get(item_id)
        return ReplyLine(
            item_id=item_id,
            name=item.name,
            portion=item.portion,
            qty=qty,
            unit_price=item.price_kzt,
            amount=item.price_kzt * qty,
            group=item.group,
        )

    def named(self, item: MenuItem, query: str) -> bool:
        """All meaningful terms must occur in this name, without fuzzy menu ranking."""
        name = roots(fold(item.name))
        terms = [w for w in tokens(fold(query)) if w not in _STOP]
        # "уберите филадельфию": the accusative of a name ending in "-ия" is read as the name.
        forms = [w[:-1] + "я" if w.endswith("ию") else w for w in terms]
        return bool(terms) and all(
            (_ALIASES.get(stem(w), roots(w)) | roots(w) | roots(f)) & name for w, f in zip(terms, forms, strict=True)
        )

    def mentions(self, item: MenuItem, word: str) -> bool:
        words = roots(f"{item.name} {item.composition} {item.description}")
        terms = roots(word)
        if item.protein == "fish" and terms & roots("рыба морепродукты"):
            return True
        if item.protein == "meat" and terms & roots("мясо"):  # a chicken skewer need not say "мясо"
            return True
        # Dough is wheat even where the menu gives no composition.
        if (item.group in ("pastry", "bread") or item.category == "Тесто") and terms & roots("глютен"):
            return True
        return bool(terms) and all(w in words or bool(words.intersection(_ALLERGENS.get(w, ()))) for w in terms)

    def _matches(self, query: str, items: tuple[MenuItem, ...], similar: bool) -> list[MenuItem]:
        original = tokens(fold(query))
        if not similar:
            stems = [stem(w) for w in original]
            exact = [i for i in items if [stem(w) for w in self._names[i.id]] == stems]
            if exact and len(original) > 1:
                return exact
        normalized = re.sub(r"\bет асу\b", "бешбармак", " ".join(original))
        terms = [_ALIASES.get(stem(fold(w)), roots(w)) for w in normalized.split() if w not in _STOP]
        vocab = {word for i in items for word in self._index[i.id]}
        groups: list[frozenset[str]] = []
        for term in terms:
            choices: frozenset[str] = term.intersection(vocab)
            if not choices:
                choices = frozenset(
                    b
                    for a in term
                    if len(a) >= 5
                    for b in vocab
                    if len(b) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.85
                )
            if choices or not similar:
                groups.append(choices)
        if not groups:
            return []
        beverage = any(g & _DRINK for g in groups)
        pool = [i for i in items if i.group != "drink" or beverage]
        if similar:
            groups.sort(key=lambda g: not g & _NOUNS)
        for position, group in enumerate(groups):
            matches = [i for i in pool if group & self._index[i.id]]
            if matches or not similar:
                pool = matches
            elif position == 0:
                return []
        drinks = [i for i in pool if i.group == "drink"]
        return drinks if beverage and drinks else pool

    def search(self, query: str, restaurant: RestaurantName | None = None, limit: int = 5) -> list[MenuItem]:
        matches = self._matches(query, self.of(restaurant) if restaurant else self.items, False)
        # A full name wins; then "чай" means the drink rather than sweets served with it.
        beverage = bool(roots(query) & _DRINK)
        # Plain names come first: "Капучино S" represents "кофе" better than "Латте Ube ice".
        matches.sort(
            key=lambda i: (
                self._names[i.id] != tokens(query),
                beverage and i.group != "drink",
                len(self._names[i.id]),
                i.price_kzt,
            )
        )
        return matches[: max(0, limit)]

    def similar(self, query: str, limit: int = 3) -> list[MenuItem]:
        matches = self._matches(query, tuple(i for i in self.items if i.group != "kids"), True)
        return sorted(matches, key=lambda i: (i.price_kzt, -(i.weight_g or 0)))[: max(0, limit)]


def load_menu(path: Path = MENU_PATH, overrides: Path = OVERRIDES_PATH) -> Menu:
    data = json.loads(path.read_text(encoding="utf8"))
    edits = json.loads(overrides.read_text(encoding="utf8"))
    unknown = edits.keys() - {r["id"] for r in data["menu"]}
    if unknown:
        raise ValueError(f"Unknown item ids: {unknown}")
    return Menu(
        (_item(r, edits.get(r["id"], {})) for r in data["menu"]),
        (Restaurant.model_validate(r | {"cuisine_text": r["cuisine"]}) for r in data["restaurants"]),
    )
