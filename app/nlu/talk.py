"""Small talk that must not be read as an order: the guest's own order, and "wait a moment".

Only a complete message counts, so a detail said next to such words is read by the rules as usual.
"""

import re
from typing import Literal

from app.domain import DishWish, Intent
from app.nlu.lexicon import NUMBERS

_FILLER = r"(?:(?:а|ну|так|и|ой|ок|окей) )*"
_PLEASE = r"(?: (?:пожалуйста|плиз|пж))?"

_WAIT = (
    r"(?:сейчас|щас|ща|счас) (?:скажу|напишу|отвечу|подумаю|решу|выберу)",
    r"(?:подожди|подождите|погоди|погодите)(?: (?:немного|чуть|минуту|минутку|секунду|секундочку))?",
    r"(?:одну |1 )?(?:минуту|минутку|минуточку|секунду|секундочку|сек)",
    r"(?:дай|дайте)(?: мне)? подумать",
    r"(?:я )?подумаю",
    r"қазір (?:айтамын|жазамын)",
    r"(?:сәл )?(?:күте тұрыңыз|күте тұр|тоқтай тұрыңыз|тоқтай тұр)",
    r"ойланайын|ойланып алайын",
)

_WORD = r"[а-яёәғқңөұүһі-]+"
_MINE = (
    rf"(?:с|из) как(?:ого|ой) (?:заведения|ресторана|кафе)(?: {_WORD}){{0,3}}",
    r"что (?:я|мы) (?:заказал|заказала|заказали|заказывал|заказывала|заказывали)",
    r"что (?:у меня )?в (?:моем |моём )?(?:заказе|корзине)",
    r"(?:покажи|покажите) (?:мой заказ|мою корзину)|мой заказ|моя корзина",
    r"сколько (?:стоит|вышел|получился) (?:мой )?заказ|сколько с меня",
    r"где (?:мне |нам )?(?:забрать|забирать)(?: (?:мой )?заказ)?",
    r"где (?:мой |наш )?заказ",
    r"(?:ещё |еще )?(?:долго|много)(?: (?:ещё|еще))?(?: ждать)?",
    r"(?:какой )?номер (?:моего )?заказа(?: какой)?|какой у меня номер заказа",
    r"сколько (?:всего|итого)(?: получилось| к оплате)?|(?:итого )?сколько к оплате",
    r"когда (?:будет |мой заказ будет |заказ будет )?(?:готов|готово|привезут|доставят)(?: (?:мой )?заказ)?",
    r"(?:менің )?тапсырысым (?:қандай|қайда|қашан дайын болады)",
    r"қай (?:мекемеден|мейрамханадан)(?: " + _WORD + r"){0,3}",
)


def _whole(patterns: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(rf"{_FILLER}(?:{'|'.join(patterns)}){_PLEASE}")


WAIT, MINE = _whole(_WAIT), _whole(_MINE)

# Other wordings of a question about an order that exists: asked words inside a short message without a new wish.
ASKS_BACK = re.compile(
    r"\bоткуда\b|\bкак(?:ого|ой) (?:заведения|ресторана|кафе)\b|\bчто (?:я|мы) (?:брал|взял|заказ)"
    r"|\b(?:скоро|когда)\b.*(?:\bготов|\bпривез|\bдостав)|\bқай (?:мекеме|мейрамхана)|\bқашан (?:дайын|әкел)"
)
REFUSED = re.compile(r"(?<!ничего )\b(?:не надо|не нужно|не нужен|не нужна|керек емес)[\s.!]*$")
ORDERS = re.compile(r"\b(?:хочу|хотим|закажу|закажите|добавь|добавьте|давай|давайте|ещё|еще|можно|қосыңыз|алайын)\b")


# "Давай ещё что-то купим": the guest wants to go on shopping. It must be made of these words only.
_AGAIN = {"ещё", "еще", "тағы"}
_SHOP = [
    "купим",
    "докупим",
    "докупить",
    "купить",
    "возьмём",
    "возьмем",
    "взять",
    "закажем",
    "заказать",
    "добавим",
    "добавить",
    "выберем",
    "выбрать",
    "что-то",
    "что-нибудь",
    "чего-то",
    "чего-нибудь",
    "алайық",
    "алайын",
    "қосайық",
    "қосайын",
    "бірдеңе",
    "бірнәрсе",
]
_AROUND = {
    "а",
    "ну",
    "и",
    "так",
    "возьму",
    "мне",
    "нужен",
    "нужна",
    "давай",
    "давайте",
    "хочу",
    "хотим",
    "можно",
    "надо",
    "нужно",
    "пожалуйста",
}


def more(text: str) -> bool:
    words = set(re.sub(r"[^\w\s-]", " ", text.lower()).split())
    return (
        bool(words & (_AGAIN | {"докупим", "докупить"}) and words & set(_SHOP))
        and words <= _AGAIN | set(_SHOP) | _AROUND
    )


# Food and drink that no street or district is called. Menu words will not do: "Самал 5" and "Туран 37"
# are addresses, although dishes carry these names.
_FOOD = set(
    [
        "кола",
        "колу",
        "колы",
        "кока",
        "фанта",
        "фанту",
        "спрайт",
        "айран",
        "айрана",
        "вода",
        "воду",
        "воды",
        "бонаква",
        "бонакву",
        "сок",
        "сока",
        "чай",
        "чая",
        "чаю",
        "шай",
        "кофе",
        "лимонад",
        "морс",
        "манты",
        "самса",
        "самсу",
        "самсы",
        "донер",
        "донера",
        "пицца",
        "пиццу",
        "пиццы",
        "бургер",
        "бургера",
        "ролл",
        "роллы",
        "суши",
        "плов",
        "лагман",
        "шаурма",
        "шаурму",
        "суп",
        "супа",
        "салат",
        "десерт",
        "торт",
    ]
)
_AROUND_ORDER = _AGAIN | _AROUND | {"да", "к"}
_REMOVE = {"убери", "уберите"}
_UNCLEAR = {"не", "нет", "без", "где", "есть"}
_NOT_WANTED = r"(?:не надо|не нужно|не нужна|не нужен|не хочу|нет)"
_SOMETHING = r"\bч(?:то|его)-(?:то|нибудь)\b"


def at_address(text: str) -> Intent | str | None:
    """ "Кола нет", "манты где" or "два чая" in answer to "what is the address?" speak of dishes.

    An Intent answers it, a string is read by the rules as if no address was asked, None: it may be an address.
    The cart changes only on an unmistakable message; any other talk of a dish is asked about again.
    """
    low = text.lower()
    said = re.sub(_SOMETHING, " ", low)
    words = re.findall(r"\w+", said)  # "кока-кола" is two words
    foods = [word for word in words if word in _FOOD]
    known = _AROUND_ORDER | _REMOVE | _UNCLEAR
    rest = [word for word in words if word not in _FOOD and word not in known]
    # "торт" is a food although it also reads "төрт"; other number words and digits count the food.
    if not foods or not all(word.isdecimal() or word in NUMBERS for word in rest):
        return None
    ask = Intent(action="info", inquiry="more")
    if said != low:  # "что-нибудь к чаю"
        return ask
    plain = " ".join(words)
    food = rf"((?:кока )?(?:{'|'.join(foods)}))"
    refused = re.fullmatch(rf"(?:не надо|не нужно|не нужна|не нужен|не хочу|без) {food}|{food} {_NOT_WANTED}", plain)
    # "нет колу" is no refusal: it is "no, a cola" without the comma.
    if refused:
        return Intent(action="remove", dish_query=refused[1] or refused[2])
    if "где" in words:
        return Intent(action="info", inquiry="my_order")
    if _UNCLEAR & set(words) or "?" in low:
        return ask
    counted = {word: "чай" for word in ("чая", "чаю")}  # the rules do not count "2 чая"
    counted |= {word: str(value) for word, value in NUMBERS.items() if word not in _FOOD}
    return re.sub(r"[^\W\d_]+", lambda m: counted.get(m[0].lower(), m[0]), text)


# Said instead of an address: a greeting, a question, "I do not know yet", a wish about the food.
_CHATTER = re.compile(
    r"\b(?:привет\w*|здравствуй\w*|салам\w*|сәлем\w*|добрый (?:день|вечер)|спасибо|не знаю|білмеймін"
    r"|что|чего|какой|какая|какие|сколько|когда|почему|зачем|вы|вас|можно|подскажите|позже|потом"
    r"|аллерги\w*|убери|уберите)\b|^\s*без\b|\?"
)
# Whole words only: "Саламатова 12" and "Приветливая 5" are streets.
_GREETING = re.compile(
    r"^\s*(?:приветствую|привет(?:ик)?|здравствуйте|здравствуй|салам(?: алейкум)?|сәлеметсіз бе|сәлем"
    r"|добрый (?:день|вечер))(?!\w)[\s,.!]*",
    re.I,
)
# A question about a street, or "I will tell the address later": no address, although it has the word.
_NOT_YET = re.compile(
    r"(?=.*\?).*\b(?:вез[её]те|возите|доставляете|какая|какой)\b"
    r"|\s*(?:а )?(?:адрес|мекенжай\w*) (?:я )?(?:позже|потом)(?: (?:скажу|напишу|сообщу))?[\s.!]*"
)
# Places of Astana that are named without a street or a number.
_PLACE = re.compile(r"(?:(?:жк|тц|трц|бц|гостиница|отель) \w.*|.*тұрғын үйі)", re.I)
_NOT_A_PLACE = re.compile(r"\b(?:не|закрыт\w*|работает|отмен\w*|убери\w*|добавь\w*|ещё|еще)\b")
# A number after one of these words counts guests, money or minutes; a long one is a phone.
_COUNTED = re.compile(r"\d\s*(?:человек|чел\b|тенге|тг\b|минут|час|гост)|\d{7,}|\b(?:нас|у меня|около|позвоните)\b")
_FLAT = re.compile(r"\d+\s*-?\s*(?:пәтер|үй\b)|\b(?:кв|квартира|подъезд|этаж|дом)\W*\d")
_ANSWERED = re.compile(r"^\s*(?:нет|да|жоқ|иә|не туда)\s*[,.!]\s*", re.I)


def ungreeted(text: str) -> str:
    """ "Здравствуйте, ЖК Инфинити": the greeting says nothing about what the rest is."""
    return _GREETING.sub("", text).strip()


def not_yet(text: str) -> bool:
    return bool(_NOT_YET.match(text.lower()))


def chatter(text: str) -> bool:
    """True: this is no address. Anything with a number or a street word is left to the rules."""
    from app.nlu.rules import ADDRESS, HOUSE, STREET, find
    from app.text import fold

    if not_yet(text):
        return True
    low = ungreeted(text).lower()
    if not low:
        return True
    if any(c.isdigit() for c in low) or any(find(p, fold(low)) for p in (ADDRESS, STREET, HOUSE)):
        return False
    return bool(_CHATTER.search(low))


def place(text: str) -> bool:
    """The whole message names a known kind of place and says nothing else."""
    said = ungreeted(text).strip(" .!")
    low = said.lower()
    if "?" in low or _NOT_A_PLACE.search(low) or _CHATTER.search(low):
        return False
    return bool(_PLACE.fullmatch(said)) and not _FOOD & set(re.findall(r"\w+", low))


def address_only(text: str) -> str:
    """The address without the greeting and the "нет," said before it."""
    return _ANSWERED.sub("", ungreeted(text)).strip() or text


def sure_address(text: str) -> bool:
    """A street, a known place or a house number: anything else is repeated to the guest first."""
    from app.nlu.rules import ADDRESS, HOUSE, STREET, find
    from app.text import fold

    # the allergy said beside the address does not make it doubtful
    low = fold(re.split(r"[,;.]\s*(?:у меня )?аллерги", address_only(text), maxsplit=1, flags=re.I)[0])
    if any(find(p, low) for p in (ADDRESS, STREET, HOUSE)) or place(address_only(text)) or _FLAT.search(text.lower()):
        return True
    return (
        bool(re.search(r"[^\W\d]{3,}\s*[,-]?\s*\d|\bел\s*\d|\bе-?\d", low))
        and not _COUNTED.search(low)
        and not _FOOD & set(re.findall(r"\w+", low))
    )


def without_ingredient(text: str) -> str:
    """ "Убери лук из донера" asks for a dish without onion, not for no doner."""
    from app.nlu.rules import ingredient
    from app.text import fold

    found = re.search(r"\b(?:убери|уберите) (\w+) из \w+", text.lower())
    return f"без {found[1]}" if found and ingredient(fold(found[1])) else text


_EVERYTHING = _whole((r"(?:убери|уберите|удали|удалите) вс[её](?: из корзины)?",))


def everything(text: str) -> bool:
    """ "Убери всё" empties the cart like a cancellation, it is not a dish called "всё"."""
    return bool(_EVERYTHING.fullmatch(" ".join(re.sub(r"[^\w\s-]", " ", text.lower()).split())))


def talk(text: str, has_order: bool) -> Literal["wait", "my_order"] | None:
    said = " ".join(re.sub(r"[^\w\s-]", " ", text.lower()).split())
    if WAIT.fullmatch(said):
        return "wait"
    if not has_order:
        return None
    if MINE.fullmatch(said):
        return "my_order"
    short = len(said.split()) <= 8 and not any(c.isdigit() for c in said)
    return "my_order" if short and ASKS_BACK.search(said) and not ORDERS.search(said) else None


# Words the rules read as a cuisine only, although the guest names a dish to add.
_DISHES = {"суши": r"суши", "ролл": r"ролл(?:ы|ов)?"}


def dishes(text: str, intent: Intent, has_cart: bool) -> Intent:
    """Next to another dish or a filled cart, "суши" is one more dish, not a change of the cuisine."""
    plain = has_cart and intent.dish_query and not (intent.exclude or intent.replace or intent.also)
    if plain and REFUSED.search(text.lower()):
        return intent.model_copy(update={"action": "remove", "quantity": None})
    if intent.action not in ("add", "recommend") or not (intent.dish_query or (has_cart and intent.additive)):
        return intent
    said = text.lower()
    wished = " ".join([intent.dish_query or "", *(wish.query for wish in intent.also)])
    for query, pattern in _DISHES.items():
        if re.search(rf"\b(?:{pattern})\b", said) and query not in wished:
            if not intent.dish_query:
                return intent.model_copy(update={"action": "add", "dish_query": query, "cuisine": None})
            also = [*intent.also, DishWish(query=query)]
            return intent.model_copy(update={"action": "add", "also": also, "cuisine": None})
    return intent
