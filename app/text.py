"""Word-level normalization for menu text."""

import re
from functools import lru_cache


def tokens(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", text.lower().replace("ё", "е")))


_FORMS = {
    form: base
    for base, forms in {
        "чай": "чай чая чаю чаем чаи",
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
        "напиток": "напитки напиток напитка",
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
    if len(word) < 5:
        return word
    root = re.sub(
        r"(иями|ами|ями|ого|его|ому|ему|ыми|ими|ом|ем|ой|ей|ах|ях|ов|ая|ые|ый|ое|ий|ую|ым|им|их|ых|а|у|е|ы|и|я|о|ь)$",
        "",
        word,
    )
    return root if len(root) >= 3 else word


@lru_cache(maxsize=4096)
def roots(text: str) -> frozenset[str]:
    return frozenset(map(stem, tokens(text)))
