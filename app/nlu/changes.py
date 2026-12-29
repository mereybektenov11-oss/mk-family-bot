"""Changes of an agreed order said in passing, rewritten into the plain commands the readers know."""

import re
from collections.abc import Callable

from app.nlu import lexicon as lex

_N = r"(?:один|одну|одна|два|две|три|четыре|пять|[1-9])"
_GEN = r"(?:одного|одной|двух|трех|трёх|четырех|четырёх|пяти|[1-9])"
_DO = r"(?:сделайте|дайте|давайте|положите|лучше|поставьте)"
_THING = r"[а-яёa-z][а-яёa-z «»-]{1,40}?"
_KAZAKH = {"бір": 1, "бир": 1, "ек": 2, "үш": 3, "уш": 3, "төрт": 4, "торт": 4}
_MINUTES = {"пять": 5, "десять": 10, "пятнадцать": 15, "двадцать": 20, "тридцать": 30, "сорок": 40}
_UNITS = {"один": 1, "два": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9}
_TENS = {**_UNITS, **_MINUTES, "пятьдесят": 50}
_WORD = "|".join(sorted(_TENS, key=len, reverse=True))
# "через 1 час 35 минут", "через час сорок пять": one span of minutes.
_LONG = re.compile(
    rf"(?i)\bчерез (?:(\d) )?час(?:а|ов)?(?: и)? (\d{{1,2}}|(?:{_WORD})(?: (?:{'|'.join(_UNITS)}))?)(?: минут\w*|\b)"
)


def _after(m: re.Match[str]) -> int:
    rest = m[2].lower()
    return 60 * int(m[1] or 1) + (int(rest) if rest.isdecimal() else sum(_TENS[w] for w in rest.split()))


_PLAIN = [
    # "не к восьми вечера, а к девяти": the second hour is of the same evening.
    (r"(?i)\bне (?:к|в) [\w:.]+ вечера,? а ((?:к|в) [а-яё]+)(?! вечера| утра)(?![а-яё])", r"\1 вечера"),
    *(
        (rf"(?i)\b{word} (?=тысяч)", f"{number} ")
        for word, number in (
            ("пяти", 5),
            ("шести", 6),
            ("семи", 7),
            ("восьми", 8),
            ("девяти", 9),
            ("десяти", 10),
            ("двенадцати", 12),
            ("пятнадцати", 15),
            ("двадцати", 20),
            ("тридцати", 30),
        )
    ),
    (
        r"(?i)^(?:(?:подождите|погодите) |одну )?(?:минут(?:у|очку|ку)|секунд(?:у|очку))(?: пожалуйста)?(?:[,.!]? (?:да|ок\w*|хорошо|ладно|иә|ия|пожалуйста))+[.!]?$",
        "подождите",
    ),
    *(
        (rf"(?i)\bк {word} вечера\b", f"в {hour}:00")
        for word, hour in (("пяти", 17), ("шести", 18), ("семи", 19), ("восьми", 20), ("девяти", 21), ("десяти", 22))
    ),
    (r"(?i)^нет,? (?:спасибо,? )?(?:я )?(?:передумал\w*|не подтверждаю)[.!]?$", "нет"),
    (r"(?i)\bполовин[еу] первого ночи\b", "00:30"),
    (r"(?i)\bполовин[еу] второго ночи\b", "01:30"),
    (r"(?i)^(?:(?:одну )?минут(?:у|очку)|секунд(?:у|очку))\b[,.!]?\s*", ""),
    (r"(?i)\bне (?:сегодня|завтра),? а ", ""),
    (r"(?i)\bне надо втор\w+ (?!раз)", "убери один "),
    (r"(?i)^((?:да,? )?(?:но )?)втор\w+ ([а-яё]+) не (?:нужен|нужна|нужно|надо)", r"\1убери один \2"),
    (
        r"(?i)\b(?:карт[а-я]+|каспи|kaspi) (?:не работает|забыл\w*|нет|не проходит)\b[,.]?\s*(?=.*(?:налич|перевод|каспи|kaspi|карт))",
        "",
    ),
    (r"(?i)\bпередумал\w*[,.]?\s*(?=(?:давай\w* )?вместо)", ""),
    (r"(?i)\b([а-яё]+) вычеркни(?:те)?\b", r"убери \1"),
    (r"(?i)\bбарма\b", "бар ма"),
    (r"(?i)\bчаса? на полтора (раньше|позже)", r"на 90 минут \1"),
    (r"(?i)\bне надо (?:к|в|на) [\w:.]+,? (?=(?:а )?давайте (?:в|к|на) )", ""),
    (r"(?i)\bне \d+(?:-?(?:я|й|ая))? квартира,? а (\d+)(?:-?(?:я|й|ая))?", r"квартира \1"),
    (r"(?i)\bживу в (\d+) квартире,? не в \d+", r"квартира \1"),
    (r"(?i)\b(?:подождите|погодите) (?:минут\w*|секунд\w*)\b[,.!]?\s*", ""),
    (r"(?i)\bминут(?:ы)? на (\d+) (раньше|позже)", r"на \1 минут \2"),
    (r"(?i)\bвместо \d{1,2}[:.]\d\d (?:сделайте |поставьте |давайте )?(?:на |к |в )?(\d{1,2}[:.]\d\d)", r"в \1"),
    (r"(?i)\bб[іи]р са[гғ]ат(?:қа|ка)? ерте\w*", "на час раньше"),
    (r"(?i)\bб[іи]р са[гғ]ат(?:қа|ка)? (?:кеш|соң)\w*(?: \w+)?", "на час позже"),
    (r"(?i)\bкартаменен\b", "картамен"),
    (r"(?i)\b(\d{1,2}) кол\b", r"\1 колы"),
    (r"(?i)\bб[іи]реу[іи]н алып таста\w*", "убери одну"),
    (r"(?i)\bекеу[іи]н алып таста\w*", "убери две"),
    (r"(?i)^(?:один|одну|одно) (?:уберите|убери)(?: (?:пожалуйста|плиз))?[.!]?$", "убери один"),
    (r"(?i)^(?:уберите|убери) (?:пожалуйста|плиз) (один|одну|одно)[.!]?$", "убери один"),
]


def _if_dish(command: str) -> Callable[[re.Match[str]], str]:
    """A food named alone ("орехи не нужны") is a limit, not a dish to take out."""

    def rewrite(m: re.Match[str]) -> str:
        words = m["a"].split()
        if len(words) == 1 and any(re.fullmatch(p, words[0].lower()) for p in lex.INGREDIENTS.values()):
            return m[0]
        return m.expand(command)

    return rewrite


def _if_dishes(command: str) -> Callable[[re.Match[str]], str]:
    """Both things named are dishes. "без сыра" and "не ем мясо, а рыбу" stay as said: they are about food limits."""

    def rewrite(m: re.Match[str]) -> str:
        for thing in (m["a"], m["b"]):
            first = thing.split()[0].lower()
            if not lex.dish_word(first) or any(re.fullmatch(p, first) for p in lex.INGREDIENTS.values()):
                return m[0]
        return m.expand(command)

    return rewrite


_CART: list[tuple[str, str | Callable[[re.Match[str]], str]]] = [
    (r"(?i)^отмен(?:а|ите|и) (?!заказ)(?P<a>[а-яё\-]+)[.!]?$", r"убери \g<a>"),
    (r"(?i)^(?:а )?вместо ([а-яё\- ]+?) (два|две|три|четыре|пять) ([а-яё\- ]+?)[.!]?$", r"замени \1 на \2 \3"),
    (rf"(?i)^(?:отмените|уберите|убери) ({_THING}), ({_THING}) оставь(?:те)?[.!]?$", r"убери \1"),
    (rf"(?i)^(?:мне )?только (?P<a>{_THING}), без (?P<b>{_THING})[.!]?$", _if_dishes(r"убери \g<b>")),
    (rf"(?i)^не (?!в |к |на )(?P<a>{_THING}), а (?P<b>{_THING})[.!]?$", _if_dishes(r"замени \g<a> на \g<b>")),
    (rf"(?i)^(?:а )?(?:давай(?:те)? )?(?:лучше )?({_N}) вместо {_GEN}[.!]?$", r"сделайте \1"),
    (rf"(?i)^(?:а )?давай(?:те)? лучше ({_N})[.!]?$", r"сделайте \1"),
    (
        rf"(?i)^(?:а )?(?:давай(?:те)? )?вместо (?:одного|одной) ({_THING}) (?:{_DO} )?({_THING})[.!]?$",
        r"замени один \1 на \2",
    ),
    (rf"(?i)^(?:а )?(?:давай(?:те)? )?вместо ({_THING}) (?:{_DO} )?({_THING})[.!]?$", r"замени \1 на \2"),
    (rf"(?i)^(?:а )?(?:{_DO} )?({_THING}) вместо ({_THING})[.!]?$", r"замени \2 на \1"),
    (
        rf"(?i)^({_THING}) (?:не надо|не нужен|не нужна|не нужны),? (?:а )?(?:лучше|давайте) ({_THING}) ({_N})[.!]?$",
        r"замени \1 на \3 \2",
    ),
    (
        rf"(?i)^({_THING}) (?:не надо|не нужен|не нужна|не нужны),? (?:а )?(?:лучше|давайте) ({_THING})[.!]?$",
        r"замени \1 на \2",
    ),
    (rf"(?i)^({_N} {_THING}|{_THING}) (?:замените|поменяйте) на ({_THING})[.!]?$", r"замени \1 на \2"),
    (rf"(?i)^(?P<a>{_THING}) (?:не нужен|не нужна|не нужны|не надо|уберите|убери)[.!]?$", _if_dish(r"убери \g<a>")),
    (rf"(?i)^({_THING}) уберите, (.+)$", r"убери \1, \2"),
]


def plain(text: str, has_cart: bool) -> str:
    text = _rewritten(text, has_cart)
    if has_cart:  # "айранов сделайте три", also after "фри уберите,"
        text = re.sub(rf"(?i)\b([а-яё]+(?:ов|ев)) сделайте ({_N})\b", r"сделайте \2 \1", text)
    return text


def _rewritten(text: str, has_cart: bool) -> str:
    for word, number in _MINUTES.items():
        text = re.sub(rf"(?i)\b{word} минут", f"{number} минут", text)
    text = _LONG.sub(lambda m: f"через {_after(m)} минут", text)
    for pattern, new in _PLAIN:
        text = re.sub(pattern, new, text)
    if m := re.fullmatch(r"(?i)(біреу|бир[еу]+|екеу|[үу]шеу|т[өо]ртеу) (?:жаса|қыл|кыл)\w*[.!]?", text.strip()):
        stem = m[1].lower()
        number = next(n for k, n in _KAZAKH.items() if stem.startswith(k))
        return f"сделайте {number}"
    if not has_cart:
        return text
    for pattern, replacement in _CART:
        changed: str = re.sub(pattern, replacement, text.strip())
        # Only a dish may be swapped or taken out: "доставку вместо самовывоза" is not about the cart.
        if changed != text.strip() and (changed.startswith("сделайте") or _dishes(changed)):
            return changed
    return text


def _dishes(command: str) -> bool:
    words = re.findall(r"[а-яё]{3,}", command.lower())[1:]
    return any(lex.dish_word(word) for word in words)
