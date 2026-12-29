"""Talk around the order: questions about prices and about two dishes, "how are you", praise, a complaint.

A message is read this way only when it holds nothing else. With an order, a wish or an allergy in it,
the rules read it as before, so that nothing said by the guest is lost.
Patterns are written for folded text: lower case, Kazakh letters as Russian ones.
"""

import re
from collections.abc import Callable

from app.domain import Inquiry
from app.nlu import lexicon as lex
from app.text import fold

_LEAD = r"(?:(?:а|и|ну|ой|ого|так|вы|у вас|просто) )*"
_TAIL = r"(?: (?:ребят\w*|бот\w*|друг\w*|пожалуйста))?"

_SMALL: tuple[tuple[Inquiry, str], ...] = (
    (
        "howareyou",
        r"(?:привет |здравствуйте |салем\w* )?(?:как (?:у (?:тебя|вас) )?(?:дела|делишки|жизнь|настроение)|как (?:ты|вы|сам|поживаете)|"
        r"(?:калайсын|калайсыз|калыныз калай|калын калай|жагдай(?:ын|ыныз)? калай))",
    ),
    (
        "praise",
        r"(?:вы|ты|сиз|сен) (?:лучш\w*|крут\w*|класс\w*|супер\w*|молод\w*|керемет\w*)|"
        r"(?:все )?(?:было )?(?:очень )?(?:вкусно|понравилось)(?: было)?|(?:молодцы|молодец|красав\w*|супер|круто|отлично работаете)|"
        r"(?:ете )?(?:дамди болды|керемет|тамаша)(?: болды)?",
    ),
    (
        "rude",
        r"(?:ты|вы) (?:\w+ )?(?:туп\w*|глуп\w*|бесполезн\w*|ужасн\w*|плох\w*)(?: бот)?|(?:туп\w*|глуп\w*) бот|"
        r"(?:мне |нам )?(?:не понравил\w*|было (?:очень )?невкусно)(?: (?:в )?(?:прошлый раз|еда|заказ|у вас))*|"
        r"(?:было )?(?:очень )?невкусно(?: было)?|унамады|дамсиз болды",
    ),
)

_SUPERLATIVE = re.compile(
    r"\b(?:(?:сам\w+ )(?:(?P<high>дорог\w*)|(?P<low>дешев\w*))|(?:(?P<high_than>дороже)|(?P<low_than>дешевле)) всего|"
    r"ен (?:(?P<high_kk>кымбат\w*)|(?P<low_kk>арзан\w*)))\b"
)
# What may stand around "самое дорогое" in a question; anything else makes the message a wish or an order.
_ASKING = set(
    re.findall(
        r"[\w-]+",
        "а ну что какой какои какая какое какие у вас тут там есть бывает блюдо блюда еда еды из в стоит по цене цена "
        "меню ресторане мейрамханада не кайсы кандай кайсысы тагам ас сиздерде деген какои-нибудь сейчас самое",
    )
)
_ASKED = re.compile(r"\b(?:что|как\w+|кайс\w*|кандай)\b")
_DISCOUNT = (
    r"(?:а )?(?:у вас )?(?:есть )?(?:ли )?(?:какие[- ]нибудь )?(?:скидк\w*|скидос\w*|промокод\w*|женилдик\w*)"
    r"(?: (?:у вас|есть|бывают|бар ма|бар|какие[- ]нибудь|сегодня))*"
)
_VS = re.compile(
    r"^(?:а )?(?:чем (?:отличается|отличаются)|в чем (?:разница|отличие) (?:между )?|что (?:лучше|вкуснее|больше|сытнее)|"
    r"какая разница между) (?P<pair>.+)$"
    r"|^(?:а )?(?P<before>.+?) (?:что|какой|какои|какая|какое) (?:лучше|вкуснее|сытнее)$"
)
_BETWEEN = re.compile(r" (?:от|или|и|с|либо|vs|или же|аид|алде) ")


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s-]", " ", fold(text)).split())


def small(text: str) -> Inquiry | None:
    said = _clean(text)
    return next((kind for kind, pattern in _SMALL if re.fullmatch(f"{_LEAD}(?:{pattern}){_TAIL}", said)), None)


def asks_discount(text: str) -> bool:
    """A plain question about discounts gets a friendlier answer than a demand for one."""
    return re.fullmatch(_DISCOUNT, _clean(text)) is not None


def _a_dish(words: str) -> bool:
    """Every word names food: "плов", "лагман с говядиной", but not "наличными"."""
    named = [word for word in words.split() if len(word) > 2]
    return bool(named) and any(map(lex.dish_word, named))


def extreme(text: str, choosing: bool) -> tuple[Inquiry, str] | None:
    """ "Что самое дорогое?", "какой плов самый дешёвый в Wok Point?": the kind and the dish asked about."""
    said = re.sub(r"^(?:(?:а|и|ну) )+", "", _clean(text))
    found = _SUPERLATIVE.search(said)
    # Next to sets on the screen "самое дешёвое" means the cheapest of them, unless it is asked as a question.
    if not found or (choosing and "?" not in text and not _ASKED.search(said)):
        return None
    kind: Inquiry = "priciest" if found["high"] or found["high_than"] or found["high_kk"] else "cheapest"
    rest = said[: found.start()] + " " + said[found.end() :]
    for pattern in lex.RESTAURANTS.values():
        rest = re.sub(rf"\b(?:{pattern})\w{{0,4}}\b", " ", rest)
    words = [word for word in rest.split() if word not in _ASKING]
    if not all(map(lex.dish_word, words)) or len(words) > 2:
        return None
    return kind, " ".join(words)


def pair(text: str, known: Callable[[str], bool] = _a_dish) -> tuple[str, str] | None:
    """The two dishes of "что лучше, плов или лагман?"."""
    found = _VS.match(_clean(text))
    if not found:
        return None
    sides = _BETWEEN.split(found["pair"] or found["before"] or "")
    if len(sides) != 2 or not all(map(known, sides)):
        return None
    return sides[0], sides[1]
