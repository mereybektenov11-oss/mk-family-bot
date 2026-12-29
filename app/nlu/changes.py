"""Changes of an agreed order said in passing, rewritten into the plain commands the readers know."""

import re

from app.nlu import lexicon as lex

_N = r"(?:один|одну|одна|два|две|три|четыре|пять|[1-9])"
_GEN = r"(?:одного|одной|двух|трех|трёх|четырех|четырёх|пяти|[1-9])"
_DO = r"(?:сделайте|дайте|давайте|положите|лучше|поставьте)"
_THING = r"[а-яёa-z][а-яёa-z «»-]{1,40}?"
_KAZAKH = {"бір": 1, "бир": 1, "ек": 2, "үш": 3, "уш": 3, "төрт": 4, "торт": 4}
_PLAIN = [
    (r"(?i)\bподождите (?:минут\w*|секунд\w*)\b[,.!]?\s*", ""),
    (r"(?i)\bминут(?:ы)? на (\d+) (раньше|позже)", r"на \1 минут \2"),
    (r"(?i)\bвместо \d{1,2}[:.]\d\d (?:сделайте |поставьте |давайте )?(?:на |к |в )?(\d{1,2}[:.]\d\d)", r"в \1"),
    (r"(?i)\bб[іи]р са[гғ]ат(?:қа|ка)? ерте\w*", "на час раньше"),
    (r"(?i)\bб[іи]р са[гғ]ат(?:қа|ка)? (?:кеш|соң)\w*(?: \w+)?", "на час позже"),
    (r"(?i)\bкартаменен\b", "картамен"),
    (r"(?i)\b(\d{1,2}) кол\b", r"\1 колы"),
    (r"(?i)\bб[іи]реуін алып таста\w*", "убери одну"),
]
_CART = [
    (rf"(?i)^(?:а )?(?:давай(?:те)? )?(?:лучше )?({_N}) вместо {_GEN}[.!]?$", r"сделайте \1"),
    (rf"(?i)^(?:а )?давай(?:те)? лучше ({_N})[.!]?$", r"сделайте \1"),
    (rf"(?i)^(?:а )?вместо (?:одного|одной) ({_THING}) (?:{_DO} )?({_THING})[.!]?$", r"замени один \1 на \2"),
    (rf"(?i)^(?:а )?вместо ({_THING}) (?:{_DO} )?({_THING})[.!]?$", r"замени \1 на \2"),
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
    (rf"(?i)^({_THING}) (?:не нужен|не нужна|не нужны|не надо|уберите|убери)[.!]?$", r"убери \1"),
    (rf"(?i)^({_THING}) уберите, (.+)$", r"убери \1, \2"),
]


def plain(text: str, has_cart: bool) -> str:
    text = _rewritten(text, has_cart)
    if has_cart:  # "айранов сделайте три", also after "фри уберите,"
        text = re.sub(rf"(?i)\b([а-яё]+(?:ов|ев)) сделайте ({_N})\b", r"сделайте \2 \1", text)
    return text


def _rewritten(text: str, has_cart: bool) -> str:
    for pattern, new in _PLAIN:
        text = re.sub(pattern, new, text)
    if m := re.fullmatch(r"(?i)(біреу|бир[еу]+|екеу|[үу]шеу|т[өо]ртеу) (?:жаса|қыл|кыл)\w*[.!]?", text.strip()):
        stem = m[1].lower()
        number = next(n for k, n in _KAZAKH.items() if stem.startswith(k))
        return f"сделайте {number}"
    if not has_cart:
        return text
    for pattern, new in _CART:
        changed = re.sub(pattern, new, text.strip())
        # Only a dish may be swapped or taken out: "доставку вместо самовывоза" is not about the cart.
        if changed != text.strip() and (changed.startswith("сделайте") or _dishes(changed)):
            return changed
    return text


def _dishes(command: str) -> bool:
    words = re.findall(r"[а-яё]{3,}", command.lower())[1:]
    return any(lex.dish_word(word) for word in words)
