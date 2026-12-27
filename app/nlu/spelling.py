"""Repair typos and Latin transliteration before the rules read the text."""

import re
from collections.abc import Callable
from functools import lru_cache

from app.nlu import lexicon as lex
from app.text import fold, stem

_LATIN = [("shch", "щ"), ("sch", "щ"), ("sh", "ш"), ("ch", "ч"), ("zh", "ж"), ("kh", "х"), ("ts", "ц")]
_LATIN += [("ya", "я"), ("yu", "ю"), ("yo", "е"), ("ye", "е")]
_LATIN += list(zip("abcdefghijklmnopqrstuvwxyz", "абсдефгхижклмнопкрстуввхыз", strict=True))
# Words the rules rely on. Dish names come from the menu itself.
_SERVICE = [
    "человек",
    "человека",
    "адамга",
    "адам",
    "доставка",
    "доставку",
    "самовывоз",
    "наличными",
    "острое",
    "острого",
    "неострое",
    "сколько",
    "стоит",
    "скидка",
    "скидку",
    "хочу",
    "хотим",
    "закажи",
    "заказать",
    "пожалуйста",
    "завтра",
    "сегодня",
    "сейчас",
    "вечера",
    "одного",
    "двоих",
    "троих",
    "четверых",
    "оператор",
    "тенге",
    "тысяч",
    "бюджет",
    "вегетарианец",
    "без",
    "жеткизу",
    "канша",
    "керек",
    "маган",
    "тагам",
    "тапсырыс",
    "говядины",
    "баранины",
    "курицы",
    "свинины",
    "рыбы",
    "шоколадом",
    "шоколад",
    "орехи",
    "молоко",
    "сыром",
    "грибами",
    "мясом",
]
# Common words that look like a dish with a typo.
_KEEP = set(
    [
        "борт",
        "кроме",
        "тарту",
        "борта",
        "план",
        "плана",
        "планы",
        "сорт",
        "порт",
        "торг",
        "торги",
        "суд",
        "суда",
        "сон",
        "сок",
        "мало",
        "мясо",
        "паста",
        "пост",
        "посты",
        "каша",
        "чаша",
        "место",
        "манты",
        "карта",
        "карту",
        "картой",
        "карты",
        "кофта",
        "рама",
        "рано",
        "роман",
        "ролик",
        "роль",
        "роли",
        "салон",
        "стол",
        "стола",
        "стул",
        "степь",
        "стих",
        "пицца",
        "перед",
        "после",
        "потом",
        "тоже",
        "такой",
        "такая",
        "такие",
        "какой",
        "какая",
        "какие",
        "лучше",
        "другой",
        "хороший",
        "большой",
        "маленький",
        "вместо",
        "вместе",
        "адрес",
        "город",
        "улица",
        "квартира",
        "дом",
        "подъезд",
        "завтра",
        "четыре",
        "восемь",
        "девять",
        "десять",
        "двадцать",
        "тридцать",
        "сорок",
        "супер",
        "нужен",
        "меню",
        "меня",
        "много",
        "мини",
        "таких",
        "такого",
        "того",
        "через",
        "когда",
        "года",
        "казак",
        "сказать",
        "закрыт",
        "закрыто",
        "открыт",
        "открыто",
        "салам",
        "сагат",
        "сумма",
        "сумму",
        "схема",
        "семья",
        "пусто",
        "старт",
        "тест",
        "вчера",
        "даже",
        "тоже",
        "надо",
        "куда",
        "туда",
        "сюда",
        "ночь",
        "ночи",
        "ночью",
        "очень",
        "скоро",
        "чуть",
        "около",
        "почти",
        "всего",
        "всем",
        "нами",
        "вами",
        "ваш",
        "ваша",
        "ваши",
        "наш",
        "наша",
        "мой",
        "моя",
        "мою",
        "свой",
        "свою",
        "этот",
        "этого",
        "этому",
        "эта",
        "эту",
        "эти",
        "раз",
        "штук",
        "пара",
        "пару",
        "кусок",
        "куски",
        "часть",
        "горячее",
        "горячий",
        "холодный",
        "холодное",
        "теплый",
        "свежий",
        "свежее",
        "вкусно",
        "вкусный",
        "какие",
        "нужно",
        "можно",
        "только",
        "сразу",
        "сестра",
        "брат",
        "мама",
        "папа",
        "дети",
        "ребенок",
        "гости",
        "друзья",
        "коллеги",
        "офис",
        "работа",
        "деньги",
        "денег",
        "дорого",
        "цена",
        "цены",
        "цену",
        "счет",
        "чек",
        "стоит",
        "будет",
        "было",
        "есть",
        "нету",
        "хватит",
        "спасибо",
        "привет",
        "здравствуйте",
        "добрый",
        "вечер",
        "день",
        "утро",
    ]
)


def _key(word: str) -> str:
    """How the word sounds: unstressed vowels, final devoicing and doubled letters are the usual traps."""
    word = fold(word).translate(str.maketrans("оеэыщфзбдг", "аиииш" + "вспт" + "к"))
    return re.sub(r"(.)\1+", r"\1", re.sub("[ьъ]", "", word))


def _distance(a: str, b: str, limit: int) -> int:
    """Edits between two words, a swap of neighbours counts as one."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            cost = min(row[j] + 1, current[j - 1] + 1, row[j - 1] + (x != y))
            if before and i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            current.append(cost)
        before, row = row, current
    return row[-1]


@lru_cache
def _vocabulary() -> dict[str, str]:
    words = {word for word in lex.DISHES - lex.ABSENT if len(word) >= 4 and re.fullmatch("[а-я]+", word)}
    return {word: _key(word) for word in sorted(words | set(_SERVICE) | set(lex.NUMBERS))}


@lru_cache(maxsize=4096)
def _repair(word: str, exact: bool) -> str:
    if len(word) < 4 or word in _KEEP or word in _vocabulary() or word in lex.STOP or lex.dish_word(word):
        return word
    sound = _key(word)
    limit = 0 if exact or len(sound) < 4 else 1 if len(sound) < 8 else 2
    best = min(
        (
            (_distance(sound, other, limit), _distance(word, known, 3), known)
            for known, other in _vocabulary().items()
            if other[:1] == sound[:1]
            and stem(known) != stem(word)
            # A short word has too many neighbours: only a dropped letter counts, "дурм".
            and (len(sound) > 4 or other == sound or len(other) > len(sound))
        ),
        default=(9, 9, word),
    )
    return best[2] if best[0] <= limit and best[1] <= max(2, limit + 1) else word


def cyrillic(text: str, familiar: Callable[[str], object]) -> str:
    """ "salem, eki adamga pizza kerek" -> the same words in Cyrillic. Menu names and restaurants stay as they are."""
    if re.search("[а-яёәғқңөұүһі]", text, re.IGNORECASE):
        return text
    kept = [m.span() for pattern in lex.RESTAURANTS.values() for m in re.finditer(pattern, text.lower())]

    def letters(match: re.Match[str]) -> str:
        word = match[0].lower()
        if len(word) < 2 or word in lex.DISHES or any(a <= match.start() < b for a, b in kept):
            return match[0]
        for latin, letter in _LATIN:
            word = word.replace(latin, letter)
        return word

    result = re.sub("[A-Za-z]+", letters, text)
    # Real English must stay English: at least one word has to make sense after the change.
    return result if any(familiar(w) or lex.dish_word(w) for w in re.findall("[а-я]{3,}", fold(result))) else text


def repair(text: str, familiar: Callable[[str], object], exact: bool = False) -> str:
    """Fix misspelled food and service words; familiar and unknown words stay. `exact`: only sound-alikes."""

    def word(match: re.Match[str]) -> str:
        plain = fold(match[0])
        base = re.sub("(?:ты|ти|ды|ди|ны|ни|тар|тер|дар|дер|лар|лер|дан|ден|тан|тен|нан|нен|га|ге|ка|ке)$", "", plain)
        if base != plain and len(base) > 2 and base in lex.DISHES and plain not in lex.DISHES:
            return base  # Kazakh case endings: "борщты"
        if re.search("[әғқңөұүһі]", match[0].lower()) or familiar(plain):
            return match[0]
        fixed = _repair(plain, exact)
        return match[0] if fixed == plain else fixed

    return re.sub("[А-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі]+", word, text)
