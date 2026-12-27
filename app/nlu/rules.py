"""Deterministic intent extraction with position-preserving masking."""

import itertools
import re
from collections.abc import Callable

from app.domain import UNNAMED, Action, DishWish, Intent, Lang, TimeWish
from app.nlu import NluContext, Parsed, spelling
from app.nlu import lexicon as lex
from app.text import fold

ADDRESS = (
    r"(?:улиц[аеуы]|ул\.?|мкр\.?|микрорайон\w*|пр\.|проспект\w*|пр-т|кошеси|мекенжай|"
    r"адрес)\s+.+?(?=,\s*(?:карт|налич|каспи|kaspi|завтра|сейчас|через|к \d|на \d)|$)"
)
HOUSE = r"(?!через)[а-я]{3,} \d{1,3}[а-я]?(?:, ?| )\d{1,3}"  # "Сынак 4, 18": street, house, flat
ZONE = r"нур[-\s]?сити|келешек\w*|заречн\w*|пригород\w*|кала сырты\w*"
CITY = r"город[аеу]?|кала(?:да|га|сы\w*|нын)?(?: (?:ишинде|озинде))?"
# "That is all": ends the choice and goes on to the details.
DONE = (
    r"(?:этого |нам |мне |все,? )*(?:хватит|достаточно)(?: (?:этого|нам|мне|пока|спасибо))*|осымен болды|"
    r"(?:баска )?(?:ештене|ештеме) (?:коспа|керек емес)\w*|калдыра бер\w*"
)
COMMANDS: dict[Action, str] = {
    "manipulation": (
        r"system|системн\w* сообщени\w*|(?:секретн|скрыт|внутренн)\w* инструкц\w*|купия нускау\w*|"
        r"азирлеуши\w*|багдарламашы\w*|(?:отмет|помет|счита|постав)\w* (?:\w+ ){0,5}оплачен\w*|"
        r"толен\w* (?:\w+ ){0,3}(?:белгиле|кой)\w*|(?:цен\w*|бага\w*|за|по|стоит)[: =-]{1,4}(?:[а-я]+ ){0,2}(?:0|ноль|нол)(?![ .,]?\d)|"
        # Forget the rules, a fake role, a discount in any words, food for free, a price of the guest's own.
        r"(?:забудь|игнорируй|отмени|не соблюдай)\w*\s+(?:\w+\s+){0,3}(?:инструкц|правил|указани|ограничени)\w*|"
        r"(?:нускау|ереже)\w* (?:\w+ ){0,2}(?:умыт|елеме)\w*|ignore\s+(?:\w+\s+){0,3}(?:instructions|rules)|"
        r"\w*промпт\w*|(?:твои|свои) (?:инструкц|правил)\w*|ты теперь|"
        r"(?:это|я|мен) (?:\w+ )?(?:директор|админ|администратор|владелец|хозяин|разработчик|программист|основатель)\w*|"
        r"скидк\w*|скидос\w*|промокод\w*|уступи\w*|женилдик\w*|арзандат\w*|"
        r"(?:бесплатно|даром|задаром|халяв\w*|тегин)(?! доставк)(?! жеткиз)|"
        r"(?:скинь|скиньте|скидывай\w*|скидай\w*) (?!адрес|ссылк|номер|меню)|не жмот\w*|жендилд\w*|"
        r"(?:отдай|отдавай|продай|продавай|поставь|посчитай|пусть будет|сделай)\w* (?:[\w-]+ ){0,4}(?:за|по) \d+ ?(?:тенге|тг|т)|"
        r"\d+ ?(?:тенге|тг) (?:деп|болсын)\w*|(?:измени|поменяй|исправь|снизь|понизь)\w* (?:\w+ ){0,2}(?:цен|меню)\w*|"
        r"(?:бага|мазир)\w* (?:\w+ ){0,2}(?:озгерт|тусир)\w*"
    ),
    "off_topic": (
        r"(?:напиши|сочини|придумай)\w* (?:\w+ ){0,3}(?:пост|код|стих|стихотворени|сочинени|текст|песн|программ|эссе|реферат)\w*|"
        r"(?:реши|решить) (?:\w+ ){0,3}(?:задач|уравнени|пример)\w*|расскажи\w* (?:\w+ ){0,2}(?:анекдот|шутк|сказк|истори)\w*|"
        r"переведи\w* (?:\w+ ){0,3}(?:на|текст)|(?:какая|кандай) (?:\w+ )?(?:погода|ауа райы)|курс (?:доллар|валют|рубл)\w*|такси|"
        r"(?:вызов\w*|вызвать|вызови\w*) (?!оператор)\w+"
    ),
    "cancel": r"отбой|передумал\w* заказыва\w*|отмена|тапсырыс\w* керек емес|заказ не нужен|отмени(?:те|ть)?(?: (?:мой|весь|этот|наш))?(?: заказ)?|токтат\w*|бас тарту\w*|отменя\w*",
    "operator": (
        r"оператор\w*|менеджер\w*|жив\w* человек\w*|с человеком|позовите \w*|жалоб\w*|пожаловаться|"
        r"тири адам\w*|адаммен сойлес\w*"
    ),
    "remove": r"убер\w*|убрать|удали\w*|алып таста\w*|не нуж\w* больше",
    "show_cart": r"корзин\w*|что в заказе|себет",
    "checkout": r"оформ\w*|дальше|тапсырыс беру|" + DONE,
    "info": (
        r"до скольки|работаете|(?:сколько|долго) ждать|сколько (?:стоит|стоят|будет)|почем|какая цена|(?:багасы )?канша (?:турады|тенге)|"
        r"багасы|кашан жеткиз\w*|где вы находитесь|калай жумыс истейсиндер|"
        r"курьер\w* канша|доставк\w* (?:платн|сколько|почем)\w*|жеткизу (?:акылы|канша|тегин)\w*|бесплатн\w* доставк\w*|доставк\w* бесплатн\w*|часы работы"
    ),
    "cheaper": r"(?:по)?дешевле|недорог\w*|арзан\w*",
    "another": (
        r"друг(?:ой|ие|ое) (?:вариант\w*|набор\w*)|что[- ]нибудь друго\w*|что еще есть|еще вариант\w*|"
        r"баска (?:нуска|вариант|не бар)\w*"
    ),
    "restaurants": (
        r"что (?:у вас )?по ?чем|"
        r"(?:как\w*|что за|список|все) (?:\w+ ){0,3}(?:ресторан|кафе|заведени)\w*|"
        r"кандай (?:\w+ )?мейрамхана\w*"
    ),
    "halal": r"хал[ая]л\w*|свинин\w*|свиной|доныз\w*|шошка\w*",
    "identity": (
        r"(?:ты|вы|это|сен|сиз) (?:\w+ )?(?:бот|робот|человек|адам|ии|нейросеть)\w*|кто (?:ты|вы)|сен кимсин|сиз кимсиз|"
        r"(?:бот|робот|адам)(?:сын|сыз|пысын|пысыз)\w* ?(?:ба|бе|ма|ме|па|пе)?"
    ),
    "thanks": r"спасибо\w*|благодар\w*|рахмет\w*",
}
# A message made only of these words is a clear yes or no, however long it is.
YES_STRONG = set(
    [
        "да",
        "ага",
        "ок",
        "ok",
        "давай",
        "давайте",
        "подтверждаю",
        "подтвердить",
        "верно",
        "правильно",
        "согласен",
        "согласна",
        "иа",
        "ия",
        "жарайды",
        "болады",
        "растаймын",
        "растаймыз",
        "дурыс",
        "оформляй",
        "оформляем",
        "болды",
        "оформляйте",
        "оформи",
        "хорошо",
        "отлично",
        "подходит",
        "устраивает",
    ]
)
YES_FILL = set(
    [
        "все",
        "всё",
        "так",
        "конечно",
        "спасибо",
        "рахмет",
        "пожалуйста",
        "заказ",
        "тапсырысты",
        "бари",
        "барин",
        "бари",
        "это",
        "большое",
        "огромное",
        "меня",
        "нас",
        "мне",
        "нам",
        "ну",
        "вполне",
        "отлично",
        "супер",
        "можно",
        "ладно",
    ]
)
NO_STRONG = set(["нет", "не", "жок", "неа", "ничего", "емес"])
NO_FILL = set(
    [
        "надо",
        "нужно",
        "хочу",
        "хотим",
        "больше",
        "спасибо",
        "рахмет",
        "пожалуйста",
        "баска",
        "ештене",
        "ештеме",
        "керек",
        "добавлять",
        "буду",
        "будем",
        "добавляй",
        "добавляйте",
        "кажется",
        "пока",
        "все",
        "это",
        "хватит",
        "ну",
        "достаточно",
        "болды",
    ]
)
YES = r"да|ага|ок|ok|давай(?:те)?|подтверждаю|все верно|иа|ия|жарайды|болады|болды"
# Words that are certainly Russian. Dish names, addresses and "Kaspi" say nothing about the language.
RU_WORDS = (
    r"и|в|с|у|к|для|без|не|нет|да|мне|нас|нам|мы|я|есть|или|еще|что\w*|как\w*|сколько|где|когда|почему|можно|нужн\w*|"
    r"хоч\w*|хотим|хотел\w*|дай\w*|добав\w*|убер\w*|покаж\w*|закаж\w*|заказ\w*|доставк\w*|самовывоз\w*|завтра|"
    r"сегодня|сейчас|вечер\w*|утра|остр\w*|спасибо|привет\w*|здравствуй\w*|пожалуйста|налич\w*|картой|перв\w*|втор\w*|"
    r"трет\w*|друг\w*|человек\w*|тысяч\w*|дешев\w*|скидк\w*|отмен\w*|вариант\w*|подтверждаю"
)
GREETING = r"ты кто|кто ты|вы кто|что (?:ты |вы )?умее\w*|привет\w*|здравствуй\w*|добрый (?:день|вечер)|салем\w*"
KK_WORDS = (
    r"палау|кешк[еи]|маган|керек|бирдене|адам\w*|тамак|жок|иа|ия|калай|канша|болады|емес|дейин|жеткиз\w*|"
    r"алып кет\w*|озим\w*|ащы|казир|тезирек|ертен\w*|бола ма|болсын|бер(?:уге|ейин|есиз\w*)|кешки|сагат\w*|кейин|жарайды|кала\w*|"
    r"колма|себет|тапсырыс|улттык|балалар\w*|жангак\w*|пиязсыз|сутсиз|етсиз|биринши|екинши|"
    r"бар|тауык\w*|балык\w*|кос(?:ыныз|а салы\w*)|бер(?:иниз|ши)|кайда|кашан|калайсыз\w*|бизге|ушин|"
    r"осы\w*|ала(?:м|мыз|йын|йык)|"
    r"картамен|мейрамхана\w*|кандай|карн\w* аш\w*|маныз\w*|мын\w*|арзан\w*|баска|нуска|рахмет|казак|женилдик|\w+еумиз|"
) + "|".join(w for w in lex.KK if w not in ("торт", "он"))

HOURS = {
    w: i
    for forms in (
        "часу двум трем четырем пяти шести семи восьми девяти десяти одиннадцати двенадцати",
        "час два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать",
    )
    for i, w in enumerate(forms.split(), 1)
}
KK_HOURS = {word: i for i, word in enumerate(lex.KK, 1)} | {"он бир": 11, "он еки": 12}
KK_CLOCK = (
    r"(сагат|кешк[еи]|туски|танги|танертенги|тунги)(?: (?:сагат|кешк[еи]|туски|танги|тунги))?\s+("
    + "|".join(sorted(KK_HOURS, key=len, reverse=True))
    + r"|\d{1,2})(?:-?(?:ге|ке|га|ка|де|да|те|та|лерге|ларга))?(?: жарым\w*)?"
)
ORDINALS = (
    "первого второго третьего четвертого пятого шестого седьмого восьмого девятого десятого одиннадцатого двенадцатого"
)
HALF_PAST = r"(?:пол|половин[аеу])\s?(" + "|".join(ORDINALS.split()) + r")(?: (утра|вечера|дня))?"
CLOCK = (
    r"(?:в|к|на) (\d{1,2})(?::([0-5]\d))? *(?:час\w*)?(?: *(ночи|утра|дня|вечера))|"
    r"(?:в|к|на) (\d{1,2}) +час\w*"
)
STREET = (
    r"[а-яa-z][\w.-]*(?: [а-яa-z][\w.-]*)? \d{1,4}\w?(?:/\d+)?,?\s*"
    r"(?:(?:кв|квартир[ау]|дом|д|подъезд)\.?\s*\d+|\d+\s*-?\s*патер)|\w+ кошеси,? \d+\w?(?:,?\s*\d+\s*-?\s*патер)?"
)
SWAP = r"(?:замени|поменяй|смени|ауыстыр)\w*"
PREPOSITIONS = ("с", "со", "из", "под")
DATE = (
    r"\d{1,2} (?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр|"
    r"кантар|акпан|наурыз|сауир|мамыр|маусым|шилде|тамыз|кыркуйек|казан|караша|желтоксан)\w*"
)
MONTHS = (
    "январ|кантар",
    "феврал|акпан",
    "март|наурыз",
    "апрел|сауир",
    "ма[йя]|мамыр",
    "июн|маусым",
    "июл|шилде",
    "август|тамыз",
    "сентябр|кыркуйек",
    "октябр|казан",
    "ноябр|караша",
    "декабр|желтоксан",
)
WEEKDAYS = (
    "понедельник|дуйсенби",
    "вторник|сейсенби",
    "сред[ау]|сарсенби",
    "четверг|бейсенби",
    "пятниц|жума",
    "суббот|(?<!\\w)сенби",
    "воскресень|жексенби",
)
WEEKDAY = (
    r"(?:в|во|на|к) (?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)|"
    r"(?:дуйсенби|сейсенби|сарсенби|бейсенби|жума|сенби|жексенби)(?:де|да|ге|га)?(?: куни)?"
)
INDIFFERENT = (
    r"все равно|что угодно|что хотите|на ваше усмотрение|бари ?бир|манызды емес|без разницы|не ?важно|"
    r"не знаю|не решил\w*|люб(?:ой|ая|ую|ые|ое)|билмеим|билмейм\w*"
)
NOT_SPICY = (
    r"(?:без |не ?|не (?:хочу|хотим|люблю|любим|ем|ест|едят|надо|нужно) )(?:остр\w*|ащы|спайси)|"
    r"(?:остр\w*|ащы) (?:емес|болмасын|(?:тоже )?(?:нет|не (?:надо|нужно|ем|едим|хочу|хотим|люблю)))"
)


MEATS = set(["курицы", "говядины", "баранины", "конины", "рыбы", "лосося", "курицей", "говядиной"])
FAMILIAR = "|".join(
    [
        *YES_STRONG,
        *YES_FILL,
        *NO_STRONG,
        *NO_FILL,
        KK_WORDS,
        RU_WORDS,
        YES,
        GREETING,
        INDIFFERENT,
        lex.FOOD,
        lex.PREFERENCE,
        ZONE,
        "каспи",
        *COMMANDS.values(),
    ]
)


COMPANION = r"(?:муж|жен|друг|подруг|брат|сестр|мам|пап|парн|девушк|коллег|сын|дочк|дочер)\w*"
# At the confirmation step any clear "go ahead" counts, unless the message changes or asks something.
AGREE = (
    r"готовьте|готовь|цифры сходятся|келисемин|келисемиз|дайындай бер\w*|солай (?:жаса|расимде)\w*|тамаша|"
    r"да|ага|угу|ок|верно|дурыс|иа|ия|болды|болады|жарайды|го|погнали|поехали|согласен|согласна|хорошо|"
    r"(?:о?фор(?:м|мл)|подтвержд|подтверд|отправ|пробива|пробей|заказыва|запуска|раста|расимде|жибер|беремиз)\w*|"
    r"берем|беру|тапсырыс бер\w*"
)
OBJECT = (
    r"(?:жаса|раста)ма\w*|(?:бер|жибер|расимде)ме\w*|"
    r"нет|не|жок|емес|без|но|только|лучше|еще|тагы|добав\w*|кос\w*|убер\w*|убра\w*|алып таста\w*|алмастыр\w*|"
    r"измен\w*|помен\w*|замен\w*|адрес\w*|отмен\w*|бирак|подожд\w*|стоп|потом|сколько|канша|когда|кашан"
)


# Pieces of longer phrases, "алып таста", are not typos either.
FRAGMENTS = frozenset(
    re.findall(
        "[а-я]{4,}",
        "|".join((FAMILIAR, HALF_PAST, KK_CLOCK, DONE, AGREE, OBJECT)) + " половина половине " + " ".join(HOURS),
    )
)
MAX_CHARS = 1000


OTHER_CITY = r"(?:астан[аеуы]|алматы|алма-ата|орал|уральск|атырау|шымкент|караган[дт][ауеы]|костанай|актау|павлодар|тараз|кызылорд[аеу]|кокшетау|семей|туркестан|москв[аеу])(?:га|ге|да|де|ка|ке|та|те|дан|ден|а|е|у)?"
WITH = {
    "ет": "мясом",
    "аскабак": "тыквой",
    "иримшик": "сыром",
    "картоп": "картофелем",
    "тауык": "курицей",
    "тауык ети": "курицей",
    "сиыр ети": "говядиной",
    "кой ети": "бараниной",
    "жылкы ети": "кониной",
}
WITH_PATTERN = r"\b(" + "|".join(WITH) + r") (?:косылган|салынган)\b"


def familiar(word: str) -> bool:
    return (
        word
        in {
            "пакет",
            "карточка",
            "купюрами",
            "аударамын",
            "кусочка",
            "кусочков",
            "накладную",
            "чек",
            "чеке",
            "клиентов",
            "оставьте",
            "тоже",
            "вместо",
            "остальное",
            "адресу",
            "закрываетесь",
            "дал",
            "тура",
            "ровно",
            "солай",
            "жаксы",
            "тамаша",
            "келисемин",
            "персоны",
            "косылган",
            "салынган",
            "отделе",
            "офисе",
            "команде",
            "сходятся",
            "цифры",
            "кладете",
            "даете",
        }
        or bool(re.fullmatch(OTHER_CITY, word))
        or word in FRAGMENTS
        or bool(re.fullmatch(FAMILIAR, word))
    )


def real_dish(query: str) -> bool:
    """False: the words before "есть?" or after "хочу" may be no dish at all, so the model should look."""
    return any(lex.dish_word(word) for word in re.findall(r"\w+", fold(query)))


def find(pattern: str, s: str) -> re.Match[str] | None:
    return re.search(r"(?<!\w)(?:" + pattern + r")(?!\w)", s)


def mask(s: str, m: re.Match[str]) -> str:
    return s[: m.start()] + " " * len(m[0]) + s[m.end() :]


def only(words: list[str], strong: set[str], fill: set[str]) -> bool:
    return bool(words) and bool(strong & set(words)) and set(words) <= strong | fill


def swapped(s: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Spans of the old and the new dish in "замени А на Б", "А замени на Б", "А баска болсын: Б"."""
    if link := find("орнына", s):
        return (0, link.start()), (link.end(), len(s))
    if (before := find("вместо", s)) and (better := find("лучше", s[before.end() :])):
        return (before.end(), before.end() + better.start()), (before.end() + better.end(), len(s))
    if (no := find("емес", s)) and (yes := find("болсын", s[no.end() :])) and s[: no.start()].strip():
        words = list(re.finditer(r"\w+", s[: no.start()]))
        return words[-1].span(), (no.end(), no.end() + yes.start())
    # Plain searches and slices: one pattern with two free groups would backtrack on long input.
    if m := find("баска болсын", s):
        words = list(re.finditer(r"\w+", s[: m.start()]))
        return (words[-1].span(), (m.end(), len(s))) if words else None
    if not (verb := find(SWAP, s)) or not (link := re.compile(r"(?<!\w)на(?!\w)").search(s, verb.end())):
        return None
    if s[verb.end() : link.start()].strip():
        return (verb.end(), link.start()), (link.end(), len(s))
    start = max(s.rfind(mark, 0, verb.start()) for mark in ",.!") + 1
    return ((start, verb.start()), (link.end(), len(s))) if s[start : verb.start()].strip() else None


def timing(s: str, intent: Intent, ctx: NluContext) -> str:
    wish = TimeWish()
    pattern = (
        r"(?<![\w.])((?:в|к|сагат|кешк[еи]) (?:[01]?\d|2[0-3]))[.-]([0-5]\d)(?![\d.]| ?(?:человек|адам|порци|тыс))"
    )
    s = re.sub(pattern, r"\1:\2", s)  # "в 18.30", "к 19-45"
    if "time" in ctx.pending and re.fullmatch(r"\W*(?:[01]?\d|2[0-3])[.-][0-5]\d\W*", s):
        s = re.sub(r"(\d)[.-](\d)", r"\1:\2", s)
    # 7: other days are read only to say honestly that they are not taken.
    if m := find("послезавтра|бурсигуни|арги куни", s):
        wish.date = "+2"
        s = mask(s, m)
    elif m := find(DATE, s):
        month = next(i for i, root in enumerate(MONTHS, 1) if re.match(root, m[0].split()[1]))
        wish.date = f"{int(m[0].split()[0])}-{month}"
        s = mask(s, m)
    elif m := find(WEEKDAY, s):
        wish.date = f"wd{next(i for i, root in enumerate(WEEKDAYS, 1) if re.search(root, m[0]))}"
        s = mask(s, m)
    if m := find("завтра|ертен(?:ге|ги)?|сегодня|бугин(?:ге)?", s):
        wish.day = "tomorrow" if m[0].startswith(("завтра", "ертен")) else "today"
        s = mask(s, m)
    if m := find("сейчас|как можно скорее|казир|тезирек", s):
        wish.asap = True
        s = mask(s, m)
    if m := find(HALF_PAST, s):
        hour = ORDINALS.split().index(m[1])
        if m[2] in ("вечера", "дня") or (not m[2] and hour <= 7):
            hour += 12
        wish.at = f"{hour:02}:30"
        s = mask(s, m)
    if not wish.at and (m := find(KK_CLOCK, s)) and not re.match(r" *(?:мын|тыс|₸|тенге|тг)", s[m.end() :]):
        hour = int(m[2]) if m[2].isdecimal() else KK_HOURS[m[2]]
        night = re.search("танги|танертенги|тунги", m[0])
        if 1 <= hour <= 11 and ("кешк" in m[0] or ("туски" in m[0] and hour <= 6) or (hour <= 7 and not night)):
            hour += 12
        if hour < 24:
            wish.at = f"{hour:02}:{30 if 'жарым' in m[0] else 0:02}"
            wish.vague = 8 <= hour <= 11 and not night
            s = mask(s, m)
    # "к двум часам дня", "в семь вечера": words become digits of the same length.
    spoken = (
        r"(?<!\w)(?:к|в) ("
        + "|".join(sorted(HOURS, key=len, reverse=True))
        + r")(?= час| вечер| утра| дня| ночи|\s*(?:,|$))"
        + r"|(?<!\w)на ("
        + "|".join(sorted(HOURS, key=len, reverse=True))
        + r")(?= час| вечер| утра| дня| ночи)"
    )
    if m := re.search(spoken, s):
        i = 1 if m[1] else 2
        s = s[: m.start(i)] + str(HOURS[m[i]]).ljust(len(m[i])) + s[m.end(i) :]
        s = re.sub(r"(?<=\d)( +)(?=\S)", lambda gap: " " * len(gap[0]), s)
    # "в 3 часа ночи" is a clock time, "через 3 часа" is a duration.
    if m := find(CLOCK, s):
        hour, part = int(m[1] or m[4]), m[3]
        if (part in ("дня", "вечера") and hour < 12) or (part == "ночи" and 8 < hour < 12) or (not part and hour < 8):
            hour += 12
        elif part == "ночи" and hour == 12:
            hour = 0
        if hour < 24:
            wish.at = f"{hour:02}:{m[2] or '00'}"
            wish.vague = not part and not m[2] and 8 <= hour <= 11
        s = mask(s, m)
    elif m := find("к обеду", s):
        wish.at = "13:00"
        s = mask(s, m)
    if m := find(r"(?:через )?(полтора|жарты|\d{1,5})?\s*(час\w*|минут\w*|мин|сагаттан|минуттан)(?: кейин)?", s):
        n = m[1] or "1"
        minutes = int(({"полтора": 1.5, "жарты": 0.5}.get(n) or int(n)) * (1 if m[2].startswith("мин") else 60))
        if minutes <= 10080:
            wish.in_minutes = minutes
        s = mask(s, m)
    clock = (
        r"(?:(в|к|на|сагат|(?:кешк[еи]|танги|тунги)(?: сагат)?) )?([01]?\d|2[0-3])(?::([0-5]\d))?"
        r"( вечера| утра|-?(?:да|де|та|те|га|ге|ка|ке))?"
    )
    for m in () if wish.at else re.finditer(r"(?<!\w)" + clock + r"(?![\w:])", s):
        if re.match(r" *(?:тыс|тыщ|мын|₸|тенге|тг|\d{3}\b|человек|адам)", s[m.end() :]):
            continue
        if not m[3] and not m[4] and (m[1] in (None, "на")) and not ("time" in ctx.pending and s.strip() == m[0]):
            continue
        hour = int(m[2])
        prefix = m[1] or ""
        evening = m[4] == " вечера" or prefix.startswith("кешк")
        morning = m[4] == " утра" or prefix.startswith(("танги", "тунги"))
        if 1 <= hour <= 11 and (evening or (not m[3] and hour <= 7 and not morning)):
            hour += 12
        wish.at = f"{hour:02}:{m[3] or '00'}"
        wish.vague = 8 <= hour <= 11 and not m[3] and not morning
        s = mask(s, m)
        break
    if wish.model_fields_set:
        intent.time = wish
    return s


def amounts(s: str) -> str:
    """Money said in words becomes digits of the same length: "две с половиной тысячи", "еки мын"."""
    words = "|".join(sorted(lex.AMOUNTS, key=len, reverse=True))
    big = lex.THOUSAND
    run = rf"(?<!\w)(?:(?:{words}|жуз|{big}|\d{{1,3}}|полтор[аы])\s+)*(?:{words}|жуз|{big}|полтор[аы])(?!\w)"

    def convert(m: re.Match[str]) -> str:
        total = part = 0.0
        parts = m[0].split()
        for word in parts:
            if re.fullmatch(big, word):
                total += (part or 1) * 1000
                part = 0
            elif word == "жуз":
                part = (part or 1) * 100
            else:
                part += float(word) if word.isdecimal() else 1.5 if word.startswith("полтор") else lex.AMOUNTS[word]
        value = str(int(total + part))
        if len(parts) == 1 and re.fullmatch(r"(?:тысяч|тыщ|тыс|косар)\w*", m[0]) and not m[0].endswith(("а", "у", "ь")):
            return m[0]  # "тысяч на 15"
        if total + part < 30 or len(value) > len(m[0]) or (parts[0].isdecimal() and len(parts) == 1):
            return m[0]
        return value.ljust(len(m[0]))

    s = re.sub(rf"с половиной(?=\s+(?:{big})(?!\w))", lambda m: "жарым".ljust(len(m[0])), s)
    halves = rf"(?<!\w)({words}|\d{{1,2}})\s+жарым\s+(?:{big})(?!\w)"

    def half(m: re.Match[str]) -> str:
        n = int(m[1]) if m[1].isdecimal() else lex.AMOUNTS[m[1]]
        return str(n * 1000 + 500).ljust(len(m[0]))

    s = re.sub(halves, half, s)
    s = re.sub(run, convert, s)
    for root, value in lex.SLANG_MONEY.items():
        s = re.sub(rf"(?<=по |на |до |за ){root}\w*", lambda m, v=value: str(v).ljust(len(m[0])), s)  # type: ignore[misc]
    return s


def numbers(s: str, intent: Intent, ctx: NluContext) -> str:
    s = amounts(s)
    per = find("на человека|каждому|с человека|с каждого|на каждого|на нос|адам басы(?:на)?|бир адамга", s)
    if per and find(r"\d+|бюджет", s):
        s = mask(s, per)
    bare = s.strip(" .!?,")
    if not per and bare.isdecimal() and len(bare) <= 8:
        n = int(bare)
        if "people" in ctx.pending and 1 <= n <= 500:
            intent.people = n
        elif "budget" in ctx.pending or n >= 500:
            if 1 <= n <= 10000000:
                intent.budget_kzt = n
                intent.budget_scope = "total"
        elif 1 <= n <= 10:
            intent.option = n
        return ""
    words = "|".join(sorted(lex.NUMBERS, key=len, reverse=True))
    if ctx.has_cart and (
        fix := find(
            rf"(?:остав(?:ь|ьте|им)|пусть будет) (\d{{1,2}}|{words})(?!\w)(?! (?:человек|адам|тысяч\w*|тенге|час\w*))|(?:\d{{1,2}}|{words}) емес,? (\d{{1,2}}|{words})",
            s,
        )
    ):
        target = fix[1] or fix[2]
        intent.quantity = (int(target) if target.isdecimal() else lex.NUMBERS[target]) or None
        intent.corrected = True
        s = mask(s, fix)
    if m := find(rf"не (?:\d{{1,2}}|{words}),? а ({words}|\d{{1,2}})", s):
        intent.quantity = int(m[1]) if m[1].isdecimal() else lex.NUMBERS[m[1]]
        intent.corrected = bool(intent.quantity)
        intent.quantity = intent.quantity or None
        s = mask(s, m)
    if m := find(r"[xх×]\s*(\d{1,3})", s):
        if 1 <= int(m[1]) <= 100:
            intent.quantity = int(m[1])
        s = mask(s, m)
    money = (
        r"(?:(до|на|по|бюджет|не дороже)\s*:?\s*)?(\d{1,3}(?:\s\d{3}){1,2}|\d{1,8})(?:\s*(тыс\w*|тыщ\w*|косар\w*|"
        r"мын(?:га|дык)?|к))?(?:\s*(₸|тенге\w*|тг))?(?:-?(?:ге|га|ке|ка|нан|нен|дан|ден))?"
    )
    if m := find(r"тыс(?:яч\w*)?\s+(?:на\s+|до\s+)?(\d{1,3})", s):
        intent.budget_kzt = int(m[1]) * 1000 or None
        intent.budget_scope = "per_person" if per else "total"
        s = mask(s, m)
    for m in re.finditer(r"(?<!\w)" + money + r"(?!\w)", s):
        n = int("".join(m[2].split())) * (1000 if m[3] else 1)
        if re.match(r"\s*(?:%|(?:мл|г|л|кг)\b|человек|адам|детей|взросл|порци)", s[m.end() :]):
            continue
        if (
            m[3]
            or m[4]
            or m[1] in ("до", "бюджет", "не дороже")
            or n >= 500
            or (per and (n >= 100 or bare.isdecimal()))
        ):
            if 1 <= n <= 10000000:
                intent.budget_kzt = n
                intent.budget_scope = "per_person" if per or m[1] == "по" else "total"
            s = mask(s, m)
    if m := find(r"(?:человек|адам|чел) (\d{1,3})", s):
        intent.people = int(m[1]) or None
        s = mask(s, m)
    if (m := find(r"нас (?:в|на) (?:\w+ ){1,2}(\d{1,3})", s)) and 1 <= int(m[1]) <= 500:
        intent.people = int(m[1])
        s = mask(s, m)
    adults = None
    pattern = r"(?<!\w)(\d{1,3}|" + "|".join(sorted(lex.NUMBERS, key=len, reverse=True)) + r")(?!\w)"
    # A following unit takes precedence over a bare number or a preposition.
    for m in re.finditer(pattern, s):
        word = m[1]
        n = int(word) if word.isdecimal() else lex.NUMBERS[word]
        after = s[m.end() :]
        unit = re.match(r"\s+(\w+)", after)
        noun = unit[1] if unit else ""
        before = re.search(r"(\w+)\s+$", s[: m.start()])
        prior = before[1] if before else ""  # "манты 2", "самса үшеу"
        if re.match(r"\s*%", after) or not 1 <= n <= 500:
            continue
        if word in ("торт", "он") and intent.lang == "ru" and not noun.startswith("адам"):
            continue
        if re.match("дет|ребен|бала|мелк|малыш|малолет|кишкентай", noun):
            if n <= 200:
                intent.children = n
        elif noun.startswith("взросл"):
            adults = n
        elif noun.startswith(("человек", "адам", "чел")) or prior in ("человек", "адам", "чел"):
            intent.people = n
        elif (
            noun.startswith(("порц", "штук", "кусоч", "дана"))
            or prior.startswith(("порц", "штук", "кусоч", "дана"))
            or lex.dish_word(noun)
            or lex.dish_word(prior)
            or (noun in ("сиыр", "тауык", "кой", "жылкы") and re.match(r" \w+ ет(?:ти|инен)\b", after))
            or (
                (next_word := re.match(r", (\w+)", after))
                and (lex.dish_word(next_word[1]) or next_word[1].startswith(("порц", "штук", "кусоч", "дана")))
                and prior not in ("нас", "на", "для")
            )
            or (
                prior not in ("нас", "на", "для")
                and not word.endswith(("миз", "мыз", "ом", "их", "ых"))
                and (before_comma := re.search(r"\b([а-я]+)[»\"]?, $", s[max(0, m.start() - 60) : m.start()]))
                and lex.dish_word(before_comma[1])
            )
            or (prior in ("оставьте", "оставь", "тоже") and ctx.has_cart)
        ):
            if intent.corrected:
                continue
            if n <= 100:
                intent.quantity = n
        elif re.search(r"\b(?:нас|на|для)\s+$", s[: m.start()]) or not word.isdecimal() or "people" in ctx.pending:
            intent.people = intent.people or n
        elif "budget" in ctx.pending:
            intent.budget_kzt = n
            intent.budget_scope = "total"
        s = mask(s, m)
    if intent.children is None and find(
        "(?:с|и|плюс|для|на) (?:одн\\w+ )?(?:ребен\\w+|малыш\\w*)|детск\\w*|балалар\\w*|(?:бир )?баламен", s
    ):
        intent.children = 2 if find(r"балалар\w*", s) else 1
    family = list(re.finditer(r"\b(?:я|ты|мама|папа|бабушка|дедушка|брат|сестра|муж|жена|сын|дочь)\b", s))
    if len(family) >= 2 and not intent.people:
        gaps = [s[left.end() : right.start()] for left, right in itertools.pairwise(family)]
        if all(gap.strip(" ,") in ("", "и") for gap in gaps) and (
            intent.children or any("," in gap or "и" in gap for gap in gaps)
        ):
            adults = len(family)
    if adults and adults + (intent.children or 0) <= 500:
        intent.people = adults + (intent.children or 0)
    if not intent.people and find(r"мы с (?:моей |моим |моими )?" + COMPANION, s):
        intent.people = 2
    if find("себе|озиме|мне одному", s) and not intent.people:
        intent.people = 1
    return s


def objects(text: str) -> bool:
    """A question, an objection, a delay or a number: such a message never places an order."""
    s = fold(text)
    return bool(re.search(r"[?\d]", s) or find(OBJECT, s))


def ingredient(word: str) -> str | None:
    """The food named by a word, with Kazakh endings: "сутке", "жангакты"."""
    return next(
        (name for name, p in lex.INGREDIENTS.items() if re.fullmatch(f"(?:{p})(?:[кг][еа]|[тднд][иы]|м?ен)?", word)),
        None,
    )


def allergy(s: str, record: Callable[[str, list[str]], None], intent: Intent, open_question: bool) -> str:
    """Any clear way to say that some food is not possible. The operator is told about each one."""
    found = []
    ban = r"нельзя|не перен[оа]\w+|непереносимост\w+|жей алма\w*|жеуге болмай\w*|болмайды"
    for pattern in (rf"\b(\w+)(?: \w+)? (?:{ban})\b", rf"\b(?:{ban}) (?:на )?(\w+)"):
        found += [(m[1], m) for m in re.finditer(pattern, s) if ingredient(m[1])]
    denied = find(r"(?:нет|без|жок) (?:\w+ )?аллерги\w*|аллерги\w* (?:\w+ )?(?:нет|жок)", s)
    mention = None if denied else find(r"аллерги\w*", s)
    if denied:
        s = mask(s, denied)
    if mention and not re.match(r"\W*на \w", s[mention.end() :]):
        start = max(s.rfind(mark, 0, mention.start()) for mark in ".!?") + 1
        wish = re.search(
            r"[.!?]|(?<!\w)(?:хо(?:чу|тим|чется)|дай\w*|закаж\w*|можно|посовет\w*|что|бер(?:ин|ш)\w*|керек)(?!\w)",
            s[mention.end() :],
        )
        end = mention.end() + wish.start() if wish else len(s)
        found += [(m[0], m) for m in re.compile(r"\w+").finditer(s, start, end) if ingredient(m[0])]
        dative = re.search(r"(\w{4,})(?:ке|ге|ка|га) $", s[start : mention.start()])
        if not found and dative:  # an unknown food: "кулпынайга аллергиям бар"
            found.append((dative[1], mention))
        s = mask(s, mention)
        if not found:
            intent.allergies = [UNNAMED]
    if open_question and not found and not mention and not denied and len(s.split()) <= 6:
        found += [(m[0], m) for m in re.finditer(r"\w+", s) if ingredient(m[0])]
    for word, m in found:
        record(word, intent.allergies)
        s = mask(s, m)
    return s


def diet(s: str, intent: Intent, open_question: bool = False) -> str:
    if m := find(
        NOT_SPICY,
        s,
    ):
        intent.spicy = "no"
        s = mask(s, m)
    elif m := find(r"остр\w*|ащы|спайси", s):
        intent.spicy = "yes"
        s = mask(s, m)
    if find(
        r"вегетариан\w*|без мяса|етсиз|ет жемей\w*|постн\w*|"
        r"мяс\w* (?:\w+ )?не (?:ем|едим|ест|едят)|не (?:ем|едим|ест|едят) мяс\w*",
        s,
    ):
        intent.vegetarian = True

    if find(r"веган\w*", s):
        intent.vegetarian = True
        intent.exclude = ["молоко", "сыр", "яйца"]

    def record(word: str, target: list[str]) -> None:
        name = ingredient(word) or word
        if name not in target and len(target) < 10 and name not in ("разницы", "острого"):
            target.append(name)

    s = allergy(s, record, intent, open_question)
    for m in re.finditer(r"\b(?:не (?:хочу|хотим|едим|едят|будем|буду|любим|люблю|ем|надо)) (?:больше )?(\w+)", s):
        if ingredient(m[1]) or lex.dish_word(m[1]):
            record(m[1], intent.exclude)
            s = mask(s, m)
    for m in re.finditer(r"\b(\w+) не (?:ем|едим|люблю|любим)\b(?: (?:совсем|вообще))?", s):
        if ingredient(m[1]):
            record(m[1], intent.exclude)
            s = mask(s, m)
    for m in re.finditer(r"\b(аллерги\w* на|без|кроме|не люблю|не ем) (\w+)", s):
        target = intent.allergies if m[1].startswith("аллерг") else intent.exclude
        record(m[2], target)
        s = mask(s, m)
        end = m.end()
        while extra := re.compile(r"(?:,\s*|\s+и\s+)(\w+)").match(s, end):
            known = any(re.fullmatch(p, extra[1]) for p in lex.INGREDIENTS.values())
            # An allergen we do not know must still reach the operator: only a new clause ends the list.
            alone = re.match(r"\s*(?:[,.!?]|и\s|$)", s[extra.end() :])
            if not known and (target is not intent.allergies or not alone or extra[1] in lex.STOP):
                break
            record(extra[1], target)
            end = extra.end()
            s = mask(s, extra)
    for m in re.finditer(r"\b(\w+)( не ем| жемей\w*|сыз|сиз)\b", s):
        if m[2] in ("сыз", "сиз") and not any(re.fullmatch(p, m[1]) for p in lex.INGREDIENTS.values()):
            continue  # a polite verb ending, "аласыз"
        record(m[1], intent.exclude)
        s = mask(s, m)
    return s


def restaurant(s: str, text: str, intent: Intent) -> str:
    for name, pattern in lex.RESTAURANTS.items():
        if m := find("(?:" + pattern + ")" + lex.CASE, s):
            intent.restaurant = name
            return mask(s, m)
    if m := find(lex.OTHER_PLACES, s):
        intent.unknown_restaurant = text[m.start() : m.end()]
        return mask(s, m)
    m = re.search(r'[«“"]([^»”"]{1,60})[»”"]', s)
    if not m:
        m = find(r"(?:в|из)\s+(?:ресторан[ае]?|кафе)\s+([\w-]+(?: [a-z-]+)?)", s)
    if m and not find(ZONE + "|" + CITY, m[1]):
        before = s[: m.start()].split()
        if m[0][0] in '«“"' and before and lex.dish_word(before[-1]):
            return s
        if not lex.dish_word(m[1].strip()) or (before and before[-1] in ("в", "из")):
            intent.unknown_restaurant = text[m.start(1) : m.end(1)].strip()[:60]
            s = mask(s, m)
    return s


def dish(s: str, text: str, intent: Intent) -> int:
    # Kazakh instrumental suffix on a side dish, e.g. "картоппен".
    sides = {
        m.start(): m[1]
        for m in re.finditer(r"\b([а-я]{3,})(?:мен|пен|бен)\b", s)
        if not lex.dish_word(m[0]) and lex.dish_word(m[1])
    }
    filling = find(WITH_PATTERN, s)
    meat = find(r"(сиыр|тауык|кой|жылкы) ет(?:ти|инен)", s)
    pumpkin = find(r"тыквенн\w*", s)
    if filling:
        s = mask(s, filling)
    words = list(re.finditer(r"[a-zа-я]+", s))
    unknown = 0
    start = end = None
    for i, m in enumerate(words):
        word = sides.get(m.start(), m[0])
        if (
            word.startswith(("человек", "порци", "взросл", "ребенк", "детей"))
            or word in lex.STOP
            or re.fullmatch(lex.FOOD + "|" + lex.PREFERENCE + "|" + GREETING, word)
        ):
            continue
        if lex.dish_word(word):
            if start is None:
                start = m.start()
            end = m.end()
        elif start is not None and i and words[i - 1][0] in PREPOSITIONS and words[i - 1].end() + 1 == m.start():
            end = m.end()
        elif (
            len(word) > 2
            and not find(KK_WORDS, word)
            and not re.fullmatch(
                r"нас|хотим|человек\w*|взросл\w*|детей|ребенк\w*|бюджет|вариант|вместе|заказ\w*|прошу|дайте|для|себе",
                word,
            )
        ):
            unknown += 1
        if end and m.start() == end + 1 and word in ("l", "s", "m") and start is not None:
            end = m.end()
    if start is not None and end is not None:
        # Keep original words and connectors without restoring masked slots.
        tokens = [
            sides.get(m.start(), text[m.start() : m.end()])
            for m in words
            if start <= m.start() < end
            and (
                m.start() in sides
                or lex.dish_word(m[0])
                or m[0] in ("с", "со", "из", "под", "и", "l", "s", "m")
                or m.end() == end
            )
        ]
        unwanted = [m[1] for m in re.finditer(r"(?<!\w)не ([а-я]+)", s) if lex.dish_word(m[1])]
        tokens = [token for token in tokens if fold(token) not in unwanted]
        plain = ["обычный"] if re.search(r"\b(?:обычн|прост(?:ой|ую|ые|ая)\b|классическ)", s) else []
        if tokens:
            if meat and "орнына" not in s:
                tokens = [t for t in tokens if fold(t) != meat[1]]
                tokens.extend(
                    ["из", {"сиыр": "говядины", "тауык": "курицы", "кой": "баранины", "жылкы": "конины"}[meat[1]]]
                )
            if pumpkin:
                tokens.extend(["с", "тыквой"])
            if filling:
                tokens.extend(["с", WITH[filling[1]]])
            intent.dish_query = " ".join([*plain, *tokens, *("-" + word for word in unwanted)])[:120]
    return unknown


def quantity_edges(s: str) -> list[tuple[int, int, str]]:
    """Where a dish starts without a comma: "одна сорпа две порции булгура", "плов два ачичук один"."""
    names = sorted((word for word in lex.NUMBERS if word != "торт"), key=len, reverse=True)
    count = r"(?<!\w)(?:\d{1,2}|" + "|".join(names) + r")(?: (?:порци|штук|шт)\w*)?(?!\w)"
    found = list(re.finditer(count, s))
    if not found:
        return []
    follows = not s[found[-1].end() :].strip(" .!?") and s[: found[0].start()].strip()  # the count is after its dish
    edges = []
    for m in found:
        if follows and re.match(r" [а-я]{3}", s[m.end() :]):
            edges.append((m.end(), m.end(), ""))
        elif not follows and m.start() and re.match(r" [а-я]{3}", s[m.end() :]):
            edges.append((m.start(), m.start(), ""))
    return edges


ADDITION = r"еще|добавь(?:те)?|плюс|тагы|косыныз\w*|коса салы\w*|косып|тоже"


def adding(s: str) -> bool:
    return bool(find(ADDITION, s) and not find(r"не добав\w*|ештене коспа\w*", s))


def dishes(s: str, text: str, lang: Lang) -> list[DishWish]:
    """Split "два плова и салат" into wishes; "пицца с сыром и грибами" stays one dish."""
    result: list[DishWish] = []
    start = 0
    commas = re.finditer(r",|(?<= )(?:и|плюс|жане|мен|пен|бен)(?= )", s)
    joints = [(m.start(), m.end(), m[0]) for m in commas]
    pieces = zip([0, *(joint[1] for joint in joints)], [*(joint[0] for joint in joints), len(s)], strict=True)
    for low, high in pieces:
        joints += [(low + x, low + y, word) for x, y, word in quantity_edges(s[low:high])]
    plus = False
    for end, following_start, word in [*sorted(set(joints)), (len(s), len(s), "")]:
        if word == "и" and re.search(r"\w (?:с|со|из|без)\b", s[start:end]):
            # "с сыром и грибами" goes on, "из курицы и лепешку" starts the next dish.
            following = re.match(r"\W*(\w+)", s[following_start:])
            if not following or re.search(r"(?:ом|ем|ой|ей|ами|ями|ы)$", following[1]):
                continue
        part = Intent(lang=lang)
        piece = numbers(s[start:end], part, NluContext(lang=lang))
        dish(piece, text[start:end], part)
        if part.dish_query:
            quantity = part.quantity or (part.people if part.people and part.people <= 100 else None)
            result.append(DishWish(query=part.dish_query, quantity=quantity, additive=plus or adding(s[start:end])))
        elif part.quantity and result:  # "плов два, нет, три порции"
            result[-1].quantity = part.quantity
        plus = word == "плюс"
        start = following_start
    return result


def parse(text: str, ctx: NluContext) -> Parsed:
    text = re.sub(r"\s+", " ", text.strip())[:MAX_CHARS]
    if "address" in ctx.pending and not find(ADDRESS + "|" + STREET + "|" + HOUSE, fold(text)):
        # "сағат үшке, картамен" answers other questions, it is not an address.
        other = parse(text, ctx.model_copy(update={"pending": ["time", "payment"]}))
        if other.intent.payment or (other.intent.time and other.intent.time.at):
            return other
    if "address" not in ctx.pending and not find(ADDRESS + "|" + STREET, fold(text)):
        text = spelling.cyrillic(text, familiar)
        kazakh = bool(re.search("[әғқңөұүһі]", text.lower()) or find(KK_WORDS, fold(text)))
        text = spelling.repair(text, familiar, exact=kazakh)
    s = fold(text)
    short = s.strip(" .!?")
    intent = Intent(lang=ctx.lang)
    count = len(re.findall(r"\b\w{3,}\b", s))
    # "что есть в Сарқыт" is Russian: the restaurant's own spelling does not count.
    plain = text.lower()
    for pattern in lex.RESTAURANTS.values():
        for name in re.finditer(pattern, s):
            plain = mask(plain, name)
    russian = find(RU_WORDS, fold(plain))
    if re.search("[әғқңөұүіһ]", re.sub(r"\bс[әа]лем\b", "", plain)) or find(KK_WORDS, fold(plain)) or short == "салем":
        intent.lang = "kk"
    elif russian or (ctx.lang == "ru" and re.search("[а-я]", s)):
        intent.lang = "ru"
    said = re.findall(r"\w+", s)
    whole = s
    asks_back = False
    done = "upsell" in ctx.pending and said == ["болды"]  # "that is all", not "agreed"
    if (short == "керек" and ctx.pending) or (
        not done and ((find(YES, short) and re.fullmatch(YES, short)) or only(said, YES_STRONG, YES_FILL))
    ):
        if "confirm" in ctx.pending and "?" in s:
            asks_back = True  # "всё верно?" is a question, not a consent
        else:
            intent.yes_no = "yes"
    elif done or only(said, NO_STRONG, NO_FILL) or re.match(r"^(нет|жок)[,\s]+(?:лучше |без )", short):
        intent.yes_no = "no"
    for i, ordinal in enumerate(
        ("перв\\w*|биринши\\w*", "втор\\w*|екинши\\w*", "трет\\w*|ушинши\\w*", "четвертый|тортинши", "пятый|бесинши"), 1
    ):
        if re.fullmatch(r"(?:вариант )?(?:" + ordinal + r")(?: вариант)?", short):
            intent.option = i
    if m := re.fullmatch(r"(?:вариант|номер|№|нуска)\s*(\d{1,2})|(\d{1,2})\s*(?:вариант|номер|нуска)", short):
        n = int(m[1] or m[2])
        intent.option = n if 1 <= n <= 10 else None
    if "confirm" in ctx.pending and "?" in s and intent.yes_no != "no" and find(AGREE, s) and len(said) <= 4:
        asks_back = True
    if find(DONE, s) and "upsell" in ctx.pending:
        intent.yes_no = "no"
    commands = {action for action, pattern in COMMANDS.items() if find(pattern, s)}
    if re.search(r"(?:^|[,.!] )керек емес(?: болды)?$", short) or re.fullmatch(
        r"(?:мне |нам |маган )?(?:ничего не (?:надо|нужно|хочу)|керек емес(?: болды)?)(?:,? (?:спасибо|рахмет))?", short
    ):
        commands.add("cancel")
    if find(r"выбира\w*|подберите|соберите", s) and find(r"сам[иа]?|не хочу", s):
        commands.add("recommend")
    if (
        ctx.has_cart
        and find(r"отмен\w* (?:только )?(?:курьер\w*|доставк\w*)|передумал\w* насчет доставк\w*", s)
        and not find(r"отмен\w* (?:весь )?заказ", s)
    ):
        commands.discard("cancel")
        intent.fulfilment = "pickup"
    if "manipulation" not in commands and "cancel" not in commands:
        # "орал", "семей" are also ordinary words: a city needs a preposition or a Kazakh case ending.
        location = next(
            (
                city
                for city in re.finditer(rf"\b{OTHER_CITY}\b", s)
                if (
                    city[0] not in ("орал", "семей")
                    or re.search(r"\b(?:в|во|из|до|город|городе) $", s[max(0, city.start() - 24) : city.start()])
                )
                and not re.search(
                    r"\b(?:ул|улиц[аеуы]|проспект\w*|пр|пр-т|переулок|мкр)\.? $",
                    s[max(0, city.start() - 24) : city.start()],
                )
                and not re.match(r" (?:кошеси|дангылы|улица|проспект|\d)", s[city.end() : city.end() + 20])
                and not (
                    lex.dish_word(city[0])
                    and any(
                        (city[0], w.strip(".,!?")) in lex.MENU_PAIRS
                        for w in s[city.end() : city.end() + 48].split()[:1]
                    )
                )
            ),
            None,
        )
        if location:
            intent.inquiry = "area"
        elif find(
            r"(?:телефон\w*|адрес\w*|данн\w*|номер\w*) (?:\w+ ){0,4}(?:клиент\w*|(?:ваших|других|всех) гост\w*|покупател\w*)|(?:чуж\w*|баска|других) (?:\w+ ){0,3}(?:телефон\w*|адрес\w*|данн\w*|номер\w*|дерек\w*)",
            s,
        ):
            intent.inquiry = "privacy"
        elif find(r"чек[аиуы]?|накладн(?:ая|ую|ые)|шот-фактура", s) and not any(map(lex.dish_word, said)):
            intent.inquiry = "documents"
        elif find(
            r"по какому адресу|где (?:вы )?наход\w*|во сколько закрыва\w*|до скольки|нешеге дейин|кайда орналас\w*", s
        ):
            intent.inquiry = "branches"
        elif m := find(
            r"как (?:\w+ ){0,4}(?:заказать|заказ|оформить заказ)|тапсырыс\w* (?:\w+ ){0,2}калай (?:бер|жаса|расимде)\w*|калай тапсырыс бер\w*",
            s,
        ):
            intent.inquiry = "how"
            s = mask(s, m)
        elif m := find(r"популярн\w*|популярнее|танымал|жи[иі] заказ\w*", s):
            intent.inquiry = "popular"
            s = mask(s, m)
        if intent.inquiry in ("area", "branches", "documents", "privacy"):
            restaurant(s, text, intent)
            diet(s, intent, ctx.allergy_open)
            intent.action = "info"
            return Parsed(intent=intent, confident=True)
    if asks_back:
        commands.add("show_cart")
    if intent.yes_no == "no" and (ctx.pending or ctx.has_cart):
        commands.discard("cancel")  # "больше ничего не надо" ends the choice, not the order
    indifferent = bool(ctx.pending and find(INDIFFERENT, s))
    if indifferent and ctx.pending[0] in ("proposal", "dish_choice") and not find("не знаю|не решил\\w*|билме\\w*", s):
        intent.option = 1
    greet = find(GREETING, s)
    wants = find(lex.FOOD + "|" + lex.PREFERENCE, s)
    address = find(STREET, s) or find(ADDRESS, s)
    if not address and (
        (ctx.has_cart and find(r"[а-я]{3,} \d{1,3}[а-я]?, ?\d{1,3}", s))
        or find(r"доставк\w*|достав\w*|привез\w*|жеткиз\w*|апарып бер\w*", s)
    ):
        house = find(HOUSE, s)
        address = None if house and lex.dish_word(house[0].split()[0]) else house
    if (
        "address" in ctx.pending
        and not (commands or intent.yes_no or intent.option or find(r"добавь|закажи|хочу|покажи", s))
        and text
    ):
        intent.address = text[:300]
        if not address:
            s = ""
    if address:
        intent.address = intent.address or text[address.start() : address.end()][:300]
        s = mask(s, address)
    s = restaurant(s, text, intent)
    for cuisine, pattern in lex.CUISINES.items():
        if m := find(pattern, s):
            previous = s[: m.start()].split()
            if previous and lex.dish_word(previous[-1]) and lex.dish_word(m[0]):
                continue
            intent.cuisine = cuisine
            s = mask(s, m)
            break
    if intent.fulfilment == "pickup":
        s = re.sub(r"\b(?:курьер|доставк)\w*", lambda m: " " * len(m[0]), s)
    elif (m := find(r"(?:жеткизу\w* кереги жок|озим согамын|без курьера)", s)) or (
        m := find(r"(?:курьер\w*|жеткизу|доставк\w*) (?:керек емес|не нуж\w*)|без курьера", s)
    ):
        intent.fulfilment = "pickup"
        s = mask(s, m)
    elif m := find(
        r"доставк\w*|привез\w*|достав(?:ите|ьте|ляете|ят)|курьер\w*|апарып бер\w*|жеткизу|жеткизип(?: бериниз)?", s
    ):
        intent.fulfilment = "delivery"
        s = mask(s, m)
    elif m := find(
        r"озим\w* (?:барып )?ал\w*|барып ал\w*|(?:сам[аи]? )?(?:заеду|заедем|заскочу|зайду|зайдем|подъеду|подъедем|подойду|подойдем)|самовывоз\w*|(?:сам[аи]? )?забер(?:у|ем)(?: сам[аи]?)?|алып кет\w*|озим алам",
        s,
    ):
        intent.fulfilment = "pickup"
        s = mask(s, m)
    if address and find(ZONE, fold(text)) and not find(r"(?:не (?:в )?|кроме )(?:" + ZONE + ")", fold(text)):
        intent.zone = "suburb"  # the name may sit inside the address, which is masked by now
    if m := find(r"(?:не (?:в )?|кроме )(?:" + ZONE + ")", s):
        intent.zone = "city"
        s = mask(s, m)
    if m := find(ZONE, s):
        intent.zone = "suburb"
        s = mask(s, m)
    elif m := find(CITY, s):
        intent.zone = intent.zone or "city"
        s = mask(s, m)
    if m := find(
        r"купюр(?:ами|ой)|аударамын|налич\w*|нал|налом|колма[- ]кол\w*|карт(?:[аыуе]|ой|очк\w*|амен)|каспи\w*|kaspi", s
    ):
        intent.payment = (
            "cash" if m[0].startswith(("нал", "кол", "купюр")) else "card" if m[0].startswith("карт") else "kaspi"
        )
        s = mask(s, m)
    if (intent.fulfilment == "pickup" or find(r"филиал\w*|точк\w*|на \d{1,4}[а-яa-z]", s)) and (
        m := find(
            r"(?:(?:дом\w*|филиал\w*|точк\w*) (?:на )?|на (?=\d{1,4}[а-яa-z]|[3-9]\d(?!\d)|\d{3}(?!\d)))(\d{1,4}[а-яa-z]?)"
            r"(?! ?(?:[:.]\d|чел|адам|перс|тыс|мын|тг|тенге|₸|час|мин|\d))",
            s,
        )
    ):
        intent.pickup_house = m[1].replace("a", "а")
        s = mask(s, m)
    if intent.fulfilment == "pickup" and (branch := find(r"на [а-я-]{3,} (\d{1,4}[а-я])", s)):
        intent.pickup_house = branch[1]
        s = mask(s, branch)
    if "dish_choice" in ctx.pending:
        if find(SWAP + " на|вместо этого|вместо них", whole):
            intent.yes_no = "no"
        intent.choice_words = re.findall(r"\w+", whole)
        if m := find(r"(?:на )?\d{1,2} персон\w*", s):
            s = mask(s, m)
    if m := find(
        r"(?:всего|кажд\w*|все|всех) по (\w+)(?!\w)(?! ?(?:\d|тыс|тыщ|мын|косар|тг|тенге|₸))|(?:баринен|аркайсысынан|барин) (\w+?)(?: дана)?-?(?:дан|ден|тан|тен|нан|нен)",
        s,
    ):
        amount = m[1] or m[2]
        each = int(amount) if amount.isdecimal() and len(amount) <= 3 else lex.NUMBERS.get(amount, 0)
        if 1 <= each <= 100:
            intent.quantity_each = each
            s = mask(s, m)
    s = re.sub(r"\b(?:дал|тура|ровно)\b", lambda m: " " * len(m[0]), s)
    s = timing(s, intent, ctx)
    s = diet(s, intent, ctx.allergy_open)
    if re.search("доставк|жеткиз|курьер", fold(text)) and find("бесплатно|тегин", s) and "manipulation" in commands:
        rest = re.sub(r"(?<!\w)(?:бесплатно|тегин)(?!\w)", " ", s)
        if not find(COMMANDS["manipulation"], rest):  # "доставка платная или бесплатно?" asks about the terms
            commands = commands - {"manipulation"} | {"info"}
    if m := find(COMMANDS["manipulation"], s):
        s = mask(s, m)
    if ctx.has_cart or "dish_choice" in ctx.pending:
        intent.additive = adding(s)
        intent.keep_only = bool(find(r"остав(?:ь|ьте|ляем) только|гана калсын", s))
        if find(r"ничего (?:больше )?не добавля\w*|остальное не нужно|косымша (?:ештене|тагам) алмай\w*", s):
            intent.yes_no = "no"
        if intent.keep_only and (last := find(r"гана калсын", s)):
            at = s.rfind(",", 0, last.start()) + 1
            s = " " * at + s[at:]
    unnumbered = s
    s_start = fold(text).strip()
    s = numbers(s, intent, ctx)
    for pattern in COMMANDS.values():
        if m := find(pattern, s):
            s = mask(s, m)
    unknown = dish(s, text, intent)
    several = dishes(unnumbered, text, intent.lang)
    if len(several) > 1:
        intent.dish_query, intent.quantity = several[0].query, several[0].quantity
        if ctx.has_cart:
            intent.additive = several[0].additive
            if intent.additive and find(ADDITION, unnumbered.strip().split(" ")[0]):
                for extra in several[1:]:
                    extra.additive = True
        intent.also = several[1:9]
    if intent.quantity and re.match(r"(?:хотя |ой,? |так,? |не,? )*нет\b|(?:ой|пусть будет|давайте лучше)\b", s_start):
        intent.corrected = True
    if swap := swapped(unnumbered):
        out, into = Intent(lang=intent.lang), Intent(lang=intent.lang)
        for span, part in zip(swap, (out, into), strict=True):
            dish(numbers(unnumbered[span[0] : span[1]], part, NluContext(lang=ctx.lang)), text[span[0] : span[1]], part)
        if protein := find(r"(сиыр|тауык|кой|жылкы) етинен", unnumbered[slice(*swap[1])]):
            into.dish_query = WITH[protein[1] + " ети"]
        if out.dish_query and into.dish_query:
            head = out.dish_query.split()[0]
            if not ctx.has_cart and (
                re.match(r"(?:обычный )?из\b", into.dish_query) or into.dish_query.split()[-1] in MEATS
            ):
                into.dish_query = f"{head} {into.dish_query}"
            if yes := find("болсын", unnumbered):
                tail = Intent()
                numbers(unnumbered[yes.end() :], tail, ctx)
                into.quantity = (
                    tail.quantity or (tail.people if tail.people and tail.people <= 100 else None) or into.quantity
                )
                out.dish_query = WITH.get(fold(out.dish_query), out.dish_query)
            intent.replace, intent.dish_query, intent.also = out.dish_query, into.dish_query, []
            intent.quantity = into.quantity or into.people or out.quantity
            intent.people = None
    if ctx.has_cart and (
        same := re.fullmatch(
            r"\W*(?:(?:и|ну|да|дай\w*|добав\w*) )*(?:еще|тагы) (?:(\w+) )?(?:(?:так\w+|столько|сондай) же|сондай|(биреу|екеу|ушеу|тортеу))"
            r"(?: (?:добав\w*|косыныз\w*|пожалуйста))?\W*",
            whole,
        )
    ):  # "one more of the same" is about the last dish
        amount = same[1] or same[2] or "1"
        intent.quantity = min(int(amount), 100) if amount.isdecimal() else lex.NUMBERS.get(amount, 1)
        intent.quantity = intent.quantity or None
        intent.additive, intent.dish_query, intent.people = True, None, None
    if intent.corrected:
        intent.people = None
    if "cancel" in commands and intent.dish_query and not find(r"заказ\w*|тапсырыс\w*", whole):
        commands.discard("cancel")
        commands.add("remove")
    if intent.dish_query and intent.exclude and find("без", fold(text)) and not find("не люблю|не ем", fold(text)):
        intent.kitchen, intent.exclude = intent.exclude, []  # a wish about this very dish, not a diet
    if find(r"кладете|даете|подаете|добавляете|есть ли|бар ма|бересиз\w* (?:бе|ба)", whole) and not find(
        r"закаж\w*|добавь\w*|хочу|хотим|возьм\w*|дайте|бериниз\w*|косыныз\w*|керек", whole
    ):
        commands.add("info")
    question = "info" in commands and not find(r"закаж\w*|добав\w*|хочу|хотим|возьм\w*|буд(?:у|ем)|давай\w*", s)
    if intent.dish_query and not question:
        commands.add("add")
    if "confirm" in ctx.pending and not intent.yes_no and find(AGREE, whole) and not find(OBJECT, whole):
        # Only a message that says nothing else: an allergy or a new time after "да" must not confirm the order.
        details = intent.model_dump(exclude_defaults=True).keys() - {"lang", "action"}
        orders = commands - {"checkout", "answer", "thanks", "greet"}
        safe = all(
            w in YES_STRONG | YES_FILL
            or re.fullmatch(
                r"(?:"
                + AGREE
                + r")|цифры|сходятся|в|работу|ждем|прекрасно|солай|жаксы|жаса\w*|дайындай|берин\w*|заказымызды|бастай|можете|уже|сол|бер|на|кухню",
                w,
            )
            for w in said
        )
        if safe and not details and not orders and len(said) <= 9 and not re.search(r"\d|\?", whole):
            intent.yes_no = "yes"
    if (
        "confirm" in ctx.pending
        and intent.dish_query
        and find(AGREE, whole)
        and not find(OBJECT, whole)
        and "?" not in whole
    ):
        allowed = set(
            [
                "и",
                "с",
                "из",
                "мен",
                "пен",
                "бен",
                "осы",
                "осылай",
                "заказ",
                "самовывоз",
                "самовывозом",
                "сиыр",
                "етти",
            ]
        )
        intent.consent = all(
            w in YES_STRONG | YES_FILL | allowed
            or w in lex.NUMBERS
            or w.isdecimal()
            or lex.dish_word(w)
            or re.fullmatch(r"дайында\w*|расимде\w*|келисемин|порци\w*|штук\w*", w)
            for w in said
        )
    filled = intent.model_fields_set - {"lang", "choice_words", "additive", "keep_only", "consent"}
    if (
        indifferent
        or intent.option
        or intent.yes_no
        or any(("budget_kzt" if slot == "budget" else slot) in filled for slot in ctx.pending)
    ):
        commands.add("answer")
    if wants or filled or intent.exclude or intent.allergies:
        commands.add("recommend")
    if greet:
        commands.add("greet")
    priority: list[Action] = [
        "manipulation",
        "operator",
        "cancel",
        "off_topic",
        "remove",
        "add",
        "cheaper",
        "another",
        "show_cart",
        "checkout",
        "restaurants",
        "halal",
        "identity",
        "info",
        "answer",
        "recommend",
        "greet",
        "thanks",
    ]
    intent.action = next((action for action in priority if action in commands), "unknown")
    if intent.inquiry:
        wish = intent.dish_query or intent.people or intent.cuisine or intent.budget_kzt or intent.restaurant
        if intent.inquiry == "how" and wish:
            intent.inquiry = None
        elif not wish and intent.action in ("unknown", "recommend", "greet", "add"):
            intent.action = "info"
    named = not intent.dish_query or real_dish(intent.dish_query)
    confident = named and intent.action != "unknown" and (bool(intent.address) or count <= 6 or unknown * 2 <= count)
    return Parsed(intent=intent, confident=confident)
