"""Word-level normalization for menu text."""

import re
from functools import lru_cache

FOLD = str.maketrans("ёәғқңөұүіһ", "еагкноууих")


# "7.000" and "12,500" are thousands, not units with a fraction. A phone "8.701.234.56.78" is neither.
_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,]\d{3})+(?![.,]?\d)")
_HALVES = re.compile(r"(?<![\d.,])(\d{1,3})[.,](\d) ?(?:тысяч[аи]?|тыс\.?|тыщ[аи]?|мын)(?!\w)")


def fold(text: str) -> str:
    """Lower case without Kazakh letters, sums as plain digits. The length never changes: callers cut by position."""
    s = text.lower().translate(FOLD)
    s = _HALVES.sub(lambda m: str(int(m[1]) * 1000 + int(m[2]) * 100).ljust(len(m[0])), s)
    return _THOUSANDS.sub(lambda m: m[0].replace(".", " ").replace(",", " "), s)


def tokens(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", text.lower().replace("ё", "е")))


_FORMS = {
    form: base
    for base, forms in {
        "чай": "чай чая чаю чаем чаи чаек чайку",
        "лук": "лук лука луком луку луке",
        "рис": "рис риса рисом рису рисе",
        "яйцо": "яйцо яйца яиц яйцом яйцами яичный яичная яичные",
        "куриц": "куриный куриная куриное куриные куриным куриной",
        "сыр": "сыр сыра сыром сыры сыров сырный сырная сырным сырные сырной сырном сырного",
        "рыб": "рыба рыбой рыбы рыбу рыбный рыбная",
        "кофе": "кофе",
        "суп": "суп супы супа супом",
        "грецк": "грецкий грецкого грецких грецким грецкие",
        "тунец": "тунец тунца тунцом тунцу",
        "мяс": "мясо мяса мясом мясной мясным",
        "соя": "соя сою сои соей соевый соевая соевые соевое соевым соевого соевом соевыми",
        "мед": "мед меда медом меде медовый медовая медовые медовым медовой",
        "багет": "багет багета багете багетом багеты",
        "напиток": "напитки напиток напитка напитков",
        "cola": "кола колу колы колой cola кока коку коки coca",
        "картофел": "картошка картошку картошки картошечка",
        "вод": "водичка водичку водички",
        "донер": "шаурма шаурму шаурмы шаурмой шаурмички шаверма шаверму",
        "десерт": "татти десерт десерты десерта десертик сладкое сладенькое сладости",
        "искандер": "искендер искендера искендеры",
    }.items()
    for form in forms.split()
}


@lru_cache(maxsize=8192)
def stem(word: str) -> str:
    if word in _FORMS:
        return _FORMS[word]
    if word.startswith("соев"):
        return "соя"
    if word.startswith("миндал"):
        return "миндал"
    if word.startswith("луков"):
        return "лук"
    if len(word) < 4:
        return word
    if len(word) == 4:
        return re.sub(r"[ауеыияою]$", "", word)
    root = re.sub(
        r"(иями|ами|ями|ого|его|ому|ему|ыми|ими|ом|ем|ой|ей|ах|ях|ов|ая|ые|ый|ое|ий|ую|ым|им|их|ых|а|у|е|ы|и|я|о|ь)$",
        "",
        word,
    )
    return root if len(root) >= 3 else word


@lru_cache(maxsize=4096)
def roots(text: str) -> frozenset[str]:
    return frozenset(map(stem, tokens(text)))
