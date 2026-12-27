"""Folded vocabulary and menu-derived dish tokens."""

import json
import re
from pathlib import Path

from app.domain import Cuisine, RestaurantName

FOLD = str.maketrans("ёәғқңөұүіһ", "еагкноууих")


def fold(text: str) -> str:
    return text.lower().translate(FOLD)


RESTAURANTS: dict[RestaurantName, str] = {
    "Afsona Family": r"(?:afsona|аф+сон[аыеу]?)\s+(?:family|ф[аеэ]мил[иы]я?|семейн\w*)",
    "AFSONA": r"afsona|аф+сон[аыеу]?",
    "Taksim Fast Food": r"(?:ta[кkx]s?im|такс[иы]м[аеу]?)(?:\s+fast\s*food)?",
    "Wok Point": r"(?:wok|вок)[ -]?(?:point|по[ий]нт[аеу]?)",
    "Friday": r"friday|фра[йи]д[еэ][ийяе]?",
    "NAN Cakes&Bakes": r"(?:nan|нан)\s+(?:cakes|ке[ий]кс)(?:\s*&\s*(?:bakes|бе[ий]кс))?|nan|(?<=в )нан|(?<=из )нан",
    "Sarqyt": r"sar[qk][yi]t|сарк[ыи]т[аеу]?",
    "Traveler's Coffee": r"(?:travell?er['’]?s|тр[еэ]велл?[еэ]рс[аеу]?)(?:\s+(?:coffee|кофе))?",
}
CUISINES: dict[Cuisine, str] = {
    "asian": r"(?:пан)?азиат\w*|вок|лапш\w* по-азиатски|суши",
    "turkish": r"турецк\w*",
    "kazakh": r"казахск\w*|улттык тагам\w*",
    "eastern": r"узбекск\w*|восточн\w*",
    "fastfood": r"фаст[ -]?фуд\w*",
    "bakery": r"выпечк\w*|пекарн\w*",
    "european": r"европейск\w*",
    "coffee": r"кофейн[яюие]",
}

RU = [
    "один",
    "два",
    "три",
    "четыре",
    "пять",
    "шесть",
    "семь",
    "восемь",
    "девять",
    "десять",
    "одиннадцать",
    "двенадцать",
    "тринадцать",
    "четырнадцать",
    "пятнадцать",
    "шестнадцать",
    "семнадцать",
    "восемнадцать",
    "девятнадцать",
    "двадцать",
]
KK = ["бир", "еки", "уш", "торт", "бес", "алты", "жети", "сегиз", "тогыз", "он"]
NUMBERS = {word: i for words in (RU, KK) for i, word in enumerate(words, 1)}
NUMBERS.update({"жийырма": 20, "жиырма": 20, "одна": 1, "одно": 1, "одному": 1, "одного": 1, "две": 2})
for forms in (
    "двое трое четверо пятеро шестеро семеро восьмеро девятеро десятеро",
    "двоих троих четверых пятерых шестерых семерых восьмерых девятерых десятерых",
    "екеумиз ушеумиз тортеумиз бесеумиз алтауымыз жетеумиз",
):
    NUMBERS.update({word: i for i, word in enumerate(forms.split(), 2)})

for tens, base, units in (("он", 10, KK), ("жиырма", 20, KK), ("двадцать", 20, RU)):
    NUMBERS.update({f"{tens} {unit}": base + i for i, unit in enumerate(units[:9], 1)})

INGREDIENTS = {
    "лук": r"лук[ауе]?|луком|пияз",
    "молоко": r"молок[оау]|молочн\w*|сут",
    "грибы": r"гриб\w*|саныраукулак",
    "орехи": r"орех\w*|жангак\w*",
    "рыба": r"рыб[ауыой]*|балык\w*",
    "мясо": r"мяс[оау]|ет",
    "сыр": r"сыр[ау]?|иримшик",
    "курица": r"куриц[ауы]|тауык",
    "чеснок": r"чеснок[ау]?|сарымсак",
    "перец": r"перец|перц[ау]|бурыш",
    "яйца": r"яиц\w*|яйц\w*|жумыртка",
    "помидоры": r"помидор\w*|томат\w*",
    "говядина": r"говядин[ауы]",
    "сахар": r"сахар[ау]?|кант",
    "глютен": r"глютен[ау]?",
}
PREFERENCE = r"легк\w*|легче|(?:по)?сытн\w*|вкусн\w*|романтич\w*|детск\w*|офисн\w*|семья|семейн\w*"
FOOD = (
    r"что[ -]?(?:нибудь|то)|бирдене|тамак|еда|еду|поесть|кушать|обед\w*|ужин\w*|завтрак\w*|"
    r"набор\w*|накорм\w*|кухн\w*|голод\w*|посоветуй\w*|предложи\w*"
)
STOP = set(
    [
        "для",
        "без",
        "под",
        "на",
        "по",
        "над",
        "или",
        "из",
        "со",
        "от",
        "как",
        "мне",
        "нам",
        "хочу",
        "надо",
        "керек",
        "можно",
        "пожалуйста",
        "любой",
        "любая",
        "еще",
        "все",
        "да",
        "нет",
        "сам",
        "лучше",
        "добавь",
        "убери",
        "два",
        "три",
        "раз",
        "порция",
        "большой",
        "маленький",
        "классический",
        "фирменный",
    ]
)


def menu_words() -> set[str]:
    data = json.loads((Path(__file__).resolve().parents[2] / "data/menu.json").read_text(encoding="utf-8"))
    words = {w for row in data["menu"] for w in re.findall(r"[а-яa-z]{3,}", fold(row["name"]))}
    words.update(
        [
            "нан",
            "палау",
            "сорпа",
            "бауырсак",
            "кымыз",
            "куырдак",
            "шай",
            "ет",
            "манты",
            "бешбармак",
            "донер",
            "кола",
            "айран",
            "пицца",
            "стейк",
            "плов",
            "маргарита",
            "ананас",
            "бургер",
            "шаурма",
            "суши",
        ]
    )
    return {w for w in words - STOP if not re.fullmatch(f"{FOOD}|{PREFERENCE}", w)}


DISHES = menu_words() | {"торт"}


def dish_word(word: str) -> bool:
    if word in DISHES:
        return True
    stem = re.sub(r"(?:ами|ями|ов|ом|ой|ей|а|у|ы|и|ю|я)$", "", word)
    return len(stem) >= 3 and any(stem + end in DISHES for end in ("", "а", "я", "ы", "и", "о", "ь", "й"))
