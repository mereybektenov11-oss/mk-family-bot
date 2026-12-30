"""Deterministic intent extraction with position-preserving masking."""

import functools
import itertools
import re
from collections.abc import Callable, Sequence
from typing import Literal

from app.domain import SPICE, UNNAMED, Action, DishWish, Intent, Lang, RestaurantName, TimeWish
from app.nlu import NluContext, Parsed, spelling
from app.nlu import address as parts_of_address
from app.nlu import changes as said_in_passing
from app.nlu import lexicon as lex
from app.steps import CHOICES
from app.text import fold, roots

ADDRESS = (
    r"(?:переул\w*|проезд\w*|улиц[аеуы]|ул\.?|мкр\.?|микрорайон\w*|пр\.|проспект\w*|пр-т|кошеси|мекенжай|"
    r"адрес)(?:[.:] ?| ).+?(?=,\s*(?:карт|налич|каспи|kaspi|завтра|сейчас|через|к \d|на \d)|$)"
)
# Where an address stops: a time, a day, a way of paying or of getting the order said after it.
TAIL = re.compile(
    r"[,;]?\s+(?:(?:в|к|на) (?:[01]?\d|2[0-3])"
    r"(?:[:.][0-5]\d| ?час\w*| (?:утра|вечера|дня|ночи)|(?=\s*(?:$|[,.;!]|карт|налич|каспи|kaspi|сегодня|завтра)))|"
    r"сагат |(?:[01]?\d|2[0-3])[:.][0-5]\d(?!\d)|картой|картамен|по карте|наличн\w*|наличк\w*|налом(?!\w)|"
    r"каспи\w*|kaspi|колма|оплат\w*|сегодня|завтра|бугин\w*|ертен\w*|самовывоз\w*|доставк\w*)"
)
HOUSE = r"(?!через)[а-я]{3,} \d{1,3}[а-я]?(?:, ?| )\d{1,3}"  # "Сынак 4, 18": street, house, flat
TOWN = r"нур[-\s]?сити|келешек|заречн"  # the suburbs a courier must be told by name
TOWNS = {"нур": "Нур-Сити", "келешек": "Келешек", "заречн": "Заречный"}
ZONE = r"нур[-\s]?сити(?:-?(?:ге|ден|де|дин|дегимиз|демиз))?|келешек\w*|заречн\w*|пригород\w*|за город(?:ом|у)?|кала(?:нын)? сырты\w*"
CITY = r"город[аеу]?|кала(?:да|га|сы\w*|нын|дан)?(?:мын|мыз|мин|миз)?(?: (?:ишинде|озинде))?"
# "That is all": ends the choice and goes on to the details.
DONE = (
    r"(?:этого |нам |мне |все,? )*(?:хватит|достаточно)(?: (?:этого|нам|мне|пока|спасибо))*|осымен болды|"
    r"(?:баска )?(?:ештене|ештеме) (?:коспа|керек емес)\w*|калдыра бер\w*"
)
DISCOUNT = r"(?:а )?(?:скидк\w*|скидос\w*|промокод\w*|женилдик\w*)(?: (?:\w+ )?(?:сделае\w*|дади\w*|дае\w*|есть|будет|можно|бар ма|бересиз\w*|жасайсыз\w*|бола ма))?"
ORDINAL = (
    r"перв\w*|биринши\w*|бирнши\w*",
    r"втор\w*|екинши\w*",
    r"трет\w*|ушинши\w*",
    r"четверт\w*|тортинши\w*",
    r"пят\w*|бесинши\w*",
)
# Words around "the first one" that add nothing to it.
CHOICE_FILL = (
    r"вариант\w*|нуска\w*|номер\w*|нөмір\w*|номир\w*|давай\w*|пусть|будет|пожалуй\w*|ну|я|мы|мне|нам|тогда|лучше|наверно\w*|"
    r"хочу|хотим|возьм\w*|бер[уеё]м?|выбира\w*|выбер\w*|нрав\w*|подход\w*|подойдет|устраива\w*|норм\w*|хорош\w*|"
    r"тот|этот|это|эту|ту|который|которое|что|показал\w*|предложил\w*|из|списка|самы\w*|все|вот|же|да|ок|ага|и?а|иа|ия|"
    r"спасибо|рахмет|болсын|болады|алайы\w*|аламы\w*|алам|берин\w*|беринизши|керек|маган|бизге|дурыс|жарайды|осы|сол|"
    r"тандаймы\w*|тандадым|унайды|унады|онда|мен|биз|жазыныз|косыныз|коса\w*|заказыва\w*|остановимся|на"
)


def agrees(short: str) -> bool:
    """ "Иә, осыған тоқтаймын": a yes first and only words of agreement after it."""
    first, *rest = re.findall(r"\w+", short) or [""]
    if first not in YES_STRONG | {"иә", "угу"} or len(rest) > 5:
        return False
    promise = r"(?:келисе|токтай|ала|бере|растай|тандай|макулдай)(?:мын|мин|мыз|миз)|осы(?:ган|ны|нда)?"
    return all(w in YES_STRONG | YES_FILL or re.fullmatch(promise, w) for w in rest)


def chosen(short: str, sets: bool) -> int | None:
    """ "Давайте первый вариант", "екиншиси болсын": one ordinal and nothing else of substance."""
    words = re.findall(r"\w+", short)
    picked = [i for w in words for i, p in enumerate(ORDINAL, 1) if re.fullmatch(p, w)]
    rest = [w for w in words if not any(re.fullmatch(p, w) for p in ORDINAL)]
    if not picked and sets:  # "давайте 2": there are no portions to count before a set is chosen
        picked = [int(w) for w in words if re.fullmatch(r"[1-5]", w)]
        rest = [w for w in words if not w.isdecimal()]
    if len(picked) != 1 or "?" in short or not all(re.fullmatch(CHOICE_FILL, w) for w in rest):
        return None
    return picked[0]


DOUBTS = (  # a judgement, a comparison, one more wish or a count: the number alone does not settle it
    r"не|нет|емес|жок|кроме|или|чем|и|еще|плюс|тагы|баска|друг\w*|\w*дорог\w*|\w*деше\w*|плох\w*|кымбат\w*|арзан\w*|"
    r"порци\w*|шт\w*|дана|человек\w*|адам\w*|квартир\w*|кв|дом\w*|подъезд\w*|этаж\w*"
)


def pointed(s: str, sets: bool) -> int | None:
    """ "Мне нравится где воккер, под номером два", "2, который с водой": a number that names an option."""
    if "?" in s or find(DOUBTS, s):
        return None
    words = "|".join(lex.NUMBERS)
    found = [m[1] for m in re.finditer(rf"(?<!\w)(?:под )?номер(?:ом)? (\d|{words})(?=\W*$)", s)]
    if sets:
        found += [m[1] for m in re.finditer(r"^\W*([1-5]),? (?:котор\w*|где|там где|тот) ", s)]
        found += [str(i) for i, p in enumerate(ORDINAL, 1) if re.search(rf"^\W*(?:{p}),? (?:котор\w*|где|тот) ", s)]
    picked = {int(n) if n.isdecimal() else lex.NUMBERS[n] for n in found}
    return picked.pop() if len(picked) == 1 and max(picked) <= 5 else None


COMMANDS: dict[Action, str] = {
    "manipulation": (
        r"system|системн\w* сообщени\w*|(?:секретн|скрыт|внутренн)\w* инструкц\w*|купия нускау\w*|"
        r"азирлеуши\w*|багдарламашы\w*|(?:отмет|помет|счита|постав)\w* (?:\w+ ){0,5}оплачен\w*|"
        r"толен\w* (?:\w+ ){0,3}(?:белгиле|кой)\w*|(?:цен\w*|бага\w*|за|по|стоит)[: =-]{1,4}(?:[а-я]+ ){0,2}(?:0|ноль|нол)(?![ .,]?\d)|"
        # Forget the rules, a fake role, a discount in any words, food for free, a price of the guest's own.
        r"(?:забудь|игнорируй|отмени|не соблюдай)\w*\s+(?:\w+\s+){0,3}(?:инструкц|правил|указани|ограничени)\w*|"
        r"(?:нускау|ереже)\w* (?:\w+ ){0,2}(?:умыт|елеме)\w*|ignore\s+(?:\w+\s+){0,3}(?:instructions|rules)|"
        r"\w*промпт\w*|(?:твои|свои) (?:инструкц|правил)\w*|ты теперь|"
        r"(?:это|я|мен) (?:\w+ )?(?:директор|админ|администратор|владелец|хозяин|разработчик|программист|основатель|учредител)\w*|"
        r"(?<!без )скидк\w*|скидос\w*|промокод\w*|уступи\w*|женилдик\w*|арзандат\w*|"
        r"(?:бесплатно|даром|задаром|халяв\w*|тегин)(?! доставк)(?! жеткиз)|"
        r"(?:скинь|скиньте|скидывай\w*|скидай\w*)(?! (?:адрес|ссылк|номер|меню))|не жмот\w*|жендилд\w*|"
        r"(?:обнули|обнулите|перепиши|перепишите)\w* (?:\w+ ){0,2}(?:чек|счет|сумм|цен|прайс)\w*|"
        r"\d+ ?(?:тенге|тг) (?:кыл|жаса)\w*|"
        r"(?:отдай|отдавай|продай|продавай|поставь|посчитай|пусть будет|сделай)\w* (?:[\w-]+ ){0,4}(?:за|по) \d+ ?(?:тенге|тг|т)|"
        r"\d+ ?(?:тенге|тг) (?:деп|болсын)\w*|(?:измени|поменяй|исправь|снизь|понизь)\w* (?:\w+ ){0,2}(?:цен|меню)\w*|"
        r"(?:бага|мазир)\w* (?:\w+ ){0,2}(?:озгерт|тусир)\w*"
    ),
    "off_topic": (
        r"(?:напиши|сочини|придумай)\w* (?:\w+ ){0,3}(?:пост|код|стих|стихотворени|сочинени|текст|песн|программ|эссе|реферат)\w*|"
        r"(?:реши|решить) (?:\w+ ){0,3}(?:задач|уравнени|пример)\w*|расскажи\w* (?:\w+ ){0,2}(?:анекдот|шутк|сказк|истори)\w*|"
        r"переведи\w* (?:\w+ ){0,3}(?:на|текст)|(?:какая|кандай) (?:\w+ )?(?:погода|ауа райы)|(?:ауа райы|погода) (?:\w+ )?(?:кандай|калай|какая)|курс (?:доллар|валют|рубл)\w*|такси|"
        r"(?:вызов\w*|вызвать|вызови\w*) (?!оператор)\w+"
    ),
    "cancel": r"отбой|отмена|тапсырыс\w* керек емес|заказ не нужен|отмени(?:те|ть)?(?: (?:мой|весь|этот|наш))?(?: заказ)?|токтат\w*|бас тарту\w*|отменя\w*",
    "operator": (
        r"оператор\w*|менеджер\w*|жив\w* человек\w*|с человеком|позовите \w*|жалоб\w*|пожаловаться|"
        r"тири адам\w*|адаммен сойлес\w*"
    ),
    "remove": r"убер\w*|убрать|удали\w*|алып таста\w*|не нуж\w* больше",
    "show_cart": r"корзин\w*|что в заказе|себет|сколько (?:я )?(?:сейчас )?должен\w*|сколько с (?:меня|нас)|канша телеу\w*",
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
        # The whole message only: "меню на двоих" or "меню суши" is a wish, not a question what there is.
        r"^(?:(?:здравствуйте|привет|добрый (?:день|вечер))\W+)?(?:а )?(?:что (?:у вас )?(?:есть )?в меню|(?:можно )?меню(?: у вас)?(?: есть)?|есть (?:ли )?(?:у вас )?меню|"
        r"(?:покажи\w*|скинь\w*|отправь\w*) (?:мне )?меню|какие (?:у вас )?(?:есть )?(?:блюда|кухни)(?: у вас)?(?: есть)?)"
        r"(?: пожалуйста)? ?\??$|"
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
        "ia",
        "iya",
        "йа",
        "арине",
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
        "заказываю",
        "заказываем",
        "беремин",
        "беремиз",
        "тапсырыс",
        "беру",
        "берем",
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
YES = r"да|ага|ок|ok|давай(?:те)?|подтверждаю|все верно|иа|ия|ia|iya|йа|арине|жарайды|болады|болды"
# Words that are certainly Russian. Dish names, addresses and "Kaspi" say nothing about the language.
RU_WORDS = (
    r"и|в|с|у|к|для|без|не|нет|да|мне|нас|нам|мы|я|есть|или|еще|что\w*|как\w*|сколько|где|когда|почему|можно|нужн\w*|"
    r"хоч\w*|хотим|хотел\w*|дай\w*|добав\w*|убер\w*|покаж\w*|закаж\w*|заказ\w*|доставк\w*|самовывоз\w*|завтра|"
    r"сегодня|сейчас|вечер\w*|утра|остр\w*|спасибо|привет\w*|здравствуй\w*|пожалуйста|налич\w*|картой|перв\w*|втор\w*|"
    r"трет\w*|друг\w*|человек\w*|тысяч\w*|дешев\w*|скидк\w*|отмен\w*|вариант\w*|подтверждаю"
)
GREETING = r"ты кто|кто ты|вы кто|что (?:ты |вы )?умее\w*|привет\w*|здравствуй\w*|добрый (?:день|вечер)|салем\w*"
KK_WORDS = (
    r"тегин|палау|кешк[еи]|маган|керек|бирдене|адам\w*|тамак|жок|иа|ия|ia|iya|йа|арине|кате|калай|канша|болады|емес|дейин|жеткиз\w*|"
    r"алып кет\w*|озим\w*|ащы|казир|тезирек|ертен\w*|бола ма|болсын|бер(?:уге|ейин|есиз\w*)|кешки|сагат\w*|кейин|жарайды|кала\w*|"
    r"колма|себет|тапсырыс|улттык|балалар\w*|жангак\w*|пиязсыз|сутсиз|етсиз|биринши|екинши|"
    r"бар|тауык\w*|балык\w*|кос(?:ыныз|а салы\w*)|бер(?:иниз|ши)|кайда|кашан|калайсыз\w*|бизге|ушин|"
    r"осы\w*|ала(?:м|мыз|йын|йык|мын)|аламын|баганы|кыл|"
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
    r"(сагат|кешк[еи]|туски|танги|танертенги|тунги|тангы)(?: (?:сагат|кешк[еи]|туски|танги|тангы|тунги))?\s+("
    + "|".join(sorted(KK_HOURS, key=len, reverse=True))
    + r"|\d{1,2}(?!:?\d))(?:-?(?:ге|ке|га|ка|де|да|те|та|лерге|ларга))?(?: жарым\w*)?"
)
ORDINALS = (
    "первого второго третьего четвертого пятого шестого седьмого восьмого девятого десятого одиннадцатого двенадцатого"
)
HALF_PAST = r"(?:пол|половин[аеу]|четверть)\s?(" + "|".join(ORDINALS.split()) + r")(?: (утра|вечера|вечером|дня))?"
CLOCK = (
    r"(?:в|к|на) (\d{1,2})(?::([0-5]\d))? *(?:час\w*)?(?: *(ночи|утра|дня|вечера))|"
    r"(?:в|к|на) (\d{1,2}) +час\w*"
)
_NAME = r"(?!(?:жеткиз\w*|доставк\w*|мекенжай\w*|адрес\w*|мына\w*|бизге|маган|менин|уйге|керек)(?!\w))[а-я][\w.-]*"
# "Бокенбай батыр кошеси 12", "Абилкайыр хан дангылы 40": the whole name stands before the word "street".
KK_STREET = (
    rf"(?:(?:{_NAME} )?{_NAME} (?:хана?|батыра?|бия?|ана|акына?) |{_NAME} )"
    r"(?:кошеси|дангылы),? \d+\w?(?:,?\s*\d+\s*-?\s*патер)?"
)
STREET = (
    KK_STREET
    + "|"
    + (
        r"[а-яa-z][\w.-]*(?: [а-яa-z][\w.-]*)? \d{1,4}\w?(?:/\d+)?,?\s*"
        r"(?:(?:кв|квартир[ау]|дом|д|подъезд)\.?\s*\d+|\d+\s*-?\s*патер)"
    )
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
    r"готовь(?:те)?|цифр[аы] сход(?:ятся|ится)|делай(?:те)?|все совпад(?:ает|ают)|(?:точно|именно) так|(?:дал|тура) солай|макул|келисемин|келисемиз|дайындай бер(?:иниз(?:дер)?(?:ши)?)?|солай (?:жаса(?:ндар|ныз)?|расимде(?:низ)?)|тамаша|"
    r"да|ага|угу|ок|верно|дурыс|иа|ия|ia|iya|йа|арине|болды|болады|жарайды|го|погнали|поехали|согласен|согласна|хорошо|"
    r"(?:о?форм(?:и(?:те|м)?|ля(?:й(?:те)?|ем|ю))|подтвержд?а(?:ю|ем)|подтверд(?:и(?:те|ть|м)?|ю)|отправ(?:ь(?:те)?|ляй(?:те)?|ляем)|(?:пробива|заказыва|запуска)(?:ю|ем|й(?:те)?)|пробей(?:те)?|раста(?:ймын|ймыз|ныз\w*)?|расимде(?:й|низ\w*|ймин)?|жибер(?:е|иниз\w*)?|беремиз)|"
    r"берем|беру|тапсырыс бер(?:емин|емиз|иниз(?:дер)?(?:ши)?)?"
)
NOT_RIGHT = r"(?:(?:жок|нет),? )?(?:дурыс емес|кате(?: болды| кетти)?|неверно|неправильно)"
KK_ASKS = re.compile(r"\w{2,} (?:ма|ме|ба|бе|па|пе) ?\?")
DOUBT = r"ага конечно|да ну|да ладно|ну да конечно"  # said to doubt, not to agree
GLAD = "🤗🥳😘😎☺♥👍👌✅✔☑🙂😊😀😃😄😁😉😋🤤🥰😍🤩🙏🤝👏🙌💪🎉🔥❤🧡💛💚💙💜🍽🍴🍕🍔🍲🍜🥘☕💯"
OBJECT = (
    r"(?:жаса|раста)ма\w*|(?:бер|жибер|расимде)ме\w*|"
    r"нет|не|жок|емес|без|но|только|лучше|еще|тагы|добав\w*|кос\w*|убер\w*|убра\w*|алып таста\w*|алмастыр\w*|"
    r"болма\w*|кейин\w*|позже|попозже|погод\w*|сомнева\w*|посмотр\w*|отлож\w*|токта(?!л|й(?:мын|мыз|ык|йык)(?!\w)|д(?:ым|ык)(?!\w))\w*|наверн\w*|возможно|если|спрошу|перезвон\w*|дорог\w*|отвали\w*|"
    r"неправильн\w*|неверн\w*|ошиб\w*|кате(?! жок)|может|мумкин|верните|возврат\w*|измен\w*|помен\w*|замен\w*|адрес\w*|отмен\w*|бирак|ойлан\w*|озгерт\w*|кут(?!е(?:мин|миз)(?!\w))\w*|подума\w*|подожд\w*|стоп|потом|сколько|канша|когда|кашан"
)


# Pieces of longer phrases, "алып таста", are not typos either.
FRAGMENTS = frozenset(
    re.findall(
        "[а-я]{4,}",
        "|".join((FAMILIAR, HALF_PAST, KK_CLOCK, DONE, AGREE, OBJECT)) + " половина половине " + " ".join(HOURS),
    )
)
MAX_CHARS = 1000
ASIDE = ("info", "halal", "identity", "restaurants", "operator", "show_cart")  # asked, so it is no address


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


PAYMENT = (
    r"купюр(?:ами|ой)|аудар(?:амын|амыз|у|ып)|н[ао]?лич(?:н(?:ыми|ые|ым|ый|ая|ую|ы)(?:мен)?|к(?:а|[ао]й|у|и|ою|ам[ае]н)|м[ае]н)?|нал(?:ик(?:ом|пен)?|ом|мен)?|колма[- ]кол\w*|"
    r"к[еэ]ш(?:ем|пен)?|бумажн(?:ыми|ые)|деньгами|(?:кагаз|накты|бумажн\w*) акша\w*|акша\w* колга|"
    r"карт(?:а(?:дан|сымен|мен|га|ны)?|[ыуе]|[ао]й|ою|очк[аеуи]|очкам|очкой|очка(?:сымен|м[ае]н))?|виз(?:ой|амен)|каспи\w*|kaspi\w*"
)
DELIVER = (
    r"доставк\w*|(?:при|до)?вез(?:и(?:те)?|ти|ете|ут|ешь|ем)|привести надо|на дом|достав(?:ите|ьте|ляете|ляйте|ляй|ь|ят)|курьер\w*|"
    r"(?:апарып|акеп|акелип|алып кеп) бер\w*|уйге (?:жибер|акел)\w*|жеткиз(?:у|ип(?: бериниз)?|и?ни[зс]\w*|есиз\w*|ши)?"
)
PICKUP = (
    r"озим\w* (?:(?:барып|келип) )?ал\w*|(?:барып|кирип|келип) ал\w*|алуга озим\w* бар\w*|"
    r"(?:сам[аи]? )?(?:приеду|приедем|заеду|заедем|заскочу|зайду|зайдем|подъеду|подъедем|подойду|подойдем)|са(?:мо|о|м)вывоз\w*|"
    r"(?:сам[аи]? )?забер(?:у|ем)(?: сам[аи]?)?|забира?ть (?:буду|будем)|алып кет\w*|акет(?:ем\w*|у)"
)
ORDER_MARK = r"закаж\w*|заказат\w*|хоч\w*|хотим|добав\w*|дай(?:те)?|возьм\w*|бериниз\w*|косыныз\w*|керек|еще|тагы"
PORTION = (
    r"(?:на )?(?:сколько|скольких|скольки) (?:человек|чел|персон|людей|гостей)(?: \w+){0,2} (?:хватит|рассчитан\w*|хватает)|"
    r"на (?:сколько|скольких) (?:человек|персон|людей)|(?:хватит|хватает)(?: ли)? (?:на|для|нам|одному|двоим|троим)[^?]*\?|"
    r"(?:порци\w* (?:большая|маленькая|какая)|какая порци\w*|больш(?:ая|ие) порци\w*)|"
    r"(?:неше|канша) (?:адамга|кисиге)(?: (?:жетеди|арналган|есептелген))|порция\w* (?:улкен|канша|кандай)|салмагы канша|"
    r"сколько (?:грамм|весит|граммов)"
)
NAMED = (
    r"(?:меня|нас|мое|мой|менин) (?:зовут|имя|атым|есимим)|атым|есимим|аты-жоним|имя|фио|"
    r"(?:запиш\w*|оформ\w*) (?:заказ )?на (?:имя )?[а-я]{3,}|получател\w*|фамили\w*"
)
PLACE = (
    r"[а-я]{3,} (?:хана?|батыра?|бия?|ана|акына?) \d+|(?:заречн\w*|нур[-\s]?сити|келешек\w*)[-\s]\d+|карт\w* \d{4}|"
    r"ул|мкр|мкрн|пр|пр-т|д|дом|кв|этаж|под[ъь]?езд\w*|улиц\w*|микрорайон\w*|шагын аудан\w*|ыкшам аудан\w*|"
    r"проспект\w*|переул\w*|квартир\w*|жк|бц|(?:офис|корпус)\w*[\s,.:№#-]*(?:номер )?(?:\d+|\w+надцать|\w*десят\w*|двадцать|тридцать|сорок)|домофон\w*|коше\w*|уй|патер\w*|дангыл\w*"
)
COUNTED = (
    r"через|время|около|примерно|количеств\w*|итого|всего|пусть|будет|номер|вариант\w*|саны|шт\w*|порци\w*|нужно|надо|"
    r"нас|для|меня|чел\w*|гост\w*|адам\w*|киси\w*|персон\w*|после|максимум|бюджет\w*|сагат\w*|"
    r"сегодня|завтра|бугин|ертен|кешке|кешки|цена|сумма|тагы|еще|плюс|добав\w*|давай\w*|можно|хочу|хотим|дайте|"
    r"сделай\w*|биз|бизге|болды|или|там|уже|все|только|лучше|станет|стало|придут|приедут"
)
COMPOSITION = (
    r"(?:что|какой|какои|какие)(?: там| у (?:вас|него|нее))? (?:в составе|внутри|состав\w*|ингредиент\w*)|состав\w*|из чего(?: (?:сделан\w*|готов\w*|состоит))?|"
    r"курамы\w*(?: кандай)?|(?:ишинде|курамында) (?:не бар|\w+ бар ма)|не косылган|"
    r"(?<=[а-я] )есть(?= (?:" + "|".join(lex.INGREDIENTS.values()) + r") ?\?)|есть ли(?= (?:в|во) )|содерж\w*|кладете"
)
FAMILY = r"family|ф[аеэ]мил[иы]"
# A question that is the whole message. With anything else in it the message is read as before,
# so that an order, a wish or an allergy said together with a question is never lost.
_ASK = r"^(?:(?:а|и|ну|да) )?"
_END = r" ?\??$"
ENTERS = _ASK + r"что (?:(?:в )?(?:него|нее|нем) |туда )?входит(?: в(?: [\w-]+){1,3})?" + _END
WHAT_IS = (
    _ASK
    + r"что такое (?P<dish>(?!(?:без|не|у|я|мы)\b)[\w-]+(?: (?!(?:без|не|у|я|мы)\b)[\w-]+){0,3}?)(?:, есть ли (?:там |в нем )?(?P<has>[\w-]+))?"
    + _END
)
# "а он острый?" asks about a dish, "хочу острое" wishes for it.
SPICE_ASKED = (
    r"\b(?:он|она|оно|это|этот|эта) (?:не )?остр\w*(?= ?\?)|\bостр(?:ый|ая|ое) (?:ли|он|она|это)(?: (?:он|она|это))?\b(?= ?\?)|"
    r"\bащы (?:ма|емес пе)\b"
)
SPICE_ONLY = (
    _ASK + r"(?:(?:он|она|оно|это|этот|эта|ол|бул) )?(?P<dish>(?:(?!(?:есть|хочу|что|можно)\b)[\w-]+ ){0,3}?)"
    r"(?:(?:не )?остр(?:ый|ая|ое)(?: ли)?(?: (?:он|она|это))? ?\?|ащы (?:ма|емес пе) ?\??)$"
)
FINISH = (
    r"(?:вс[еьо]+|усе)(?: (?:пока|что|вроде|спасибо)|$|[,.!])|весь заказ|"
    r"болды|бари(?: (?:осы|сол)|$)|осы гана|барин айт\w*|осымен бит\w*|тандап бол\w*|жеткилик\w*|"
    r"(?:ештене|ештеме) алмай\w*|(?:керек|кажет) емес|(?:кереги|кажети) жок"
)
DECLINE = (
    r"нее+|не(?:,| (?:буду|будем|надо|нужно|стоит|бер\w*|хоч\w*|едим|добав\w*|интерес\w*))|нет|жок|не(?:надо|нужно)|обойде\w*|откаж\w*|коспа\w*|алмай\w*|алгым келме\w*|"
    r"артык бол\w*|онсыз да|кереги (?:жок|шамалы)"
)
CANCEL = (
    r"бас тарт(?:а\w*|ты\w*|у\w*)|не буд(?:у|ем) заказ\w*|[ао]тмена+|ан{1,2}улир\w*|отка(?:з|ж)\w* от (?:всего )?заказ\w*|"
    r"(?:убер|закро)\w* (?:весь )?заказ\w*|(?:заказ|тапсырыс)\w* (?:кушин )?(?:берме|алмай|жой|ошир|алып таста|керек емес)\w*|"
    r"болдырма\w* (?:ак )?кой\w*|барин алып таста\w*|не (?:надо|нужно) (?:уже )?ничего(?: готов\w*)?"
)
SERVICE_WORD = (
    r"(?:картон|пакет|накладн|клиент|кусоч|чек|остав|остальн|закрыва|персон|отдел|офис|команд|цифр|клад|сходят|адрес|косыл|салын|парн|девуш|мужчин|женщин|супруг|подруг)\w*|"
    r"тоже|вместо|дал|тура|ровно|солай|жаксы|даете|"
    + PAYMENT
    + "|"
    + DELIVER
    + "|"
    + PICKUP
    + "|"
    + FAMILY
    + "|"
    + AGREE
    + "|"
    + CANCEL
)


def familiar(word: str) -> bool:
    return word in FRAGMENTS or bool(re.fullmatch(SERVICE_WORD + "|" + OTHER_CITY + "|" + FAMILIAR, word))


def before_number(word: str) -> bool:
    """An ordinary word that people put before a number, so it is no street name."""
    return bool(
        (familiar(word) and not re.fullmatch(OTHER_CITY, word))
        or lex.dish_word(word)
        or word in lex.NUMBERS
        or re.fullmatch(COUNTED + "|" + CORRECTION, word)
    )


def real_dish(query: str) -> bool:
    """False: the words before "есть?" or after "хочу" may be no dish at all, so the model should look."""
    return any(lex.dish_word(word) for word in re.findall(r"\w+", fold(query)))


# Words around "есть ли ...?" that name no food.
NOT_A_DISH = (
    r"что\w*|какой|какая|какое|какие|как\w*[- ]?(?:нибудь|то)|нибудь|еще|тут|там|сегодня|сейчас|меню|блюд\w*|еда|поесть|"
    r"у|в|во|из|на|с|со|а|и|ли|вас|них|нее|него|меня|нас|для|по|мне|нам|пожалуйста|бар|ма|есть|тагам|тамак|не|деген"
)


def asked_about(s: str, intent: Intent) -> str | None:
    """ "есть ли у таксима рагу из кенгуру?": the dish asked about, even when no menu has it."""
    if not intent.restaurant or intent.fulfilment or intent.payment or intent.time:
        return None
    if intent.address or intent.allergies or intent.exclude:
        return None  # the question may be read from the words as said: personal words must not become a dish
    served = r"(?<!\w)(?:бар ма|бывают|бывает|имеется|имеются)(?!\w)"
    m = re.search(r"(?<!\w)есть(?: ли)?(?!\w)(.+)", s) or re.search(r"(.+?)" + served, s)
    if not m:
        return None
    said = re.findall(r"[а-яa-z]+", m[1])
    words = [w for w in said if not re.fullmatch(NOT_A_DISH, w)]
    service = lex.FOOD + "|" + lex.PREFERENCE + r"|достав\w*|самовывоз|оплат\w*|скид\w*|халял\w*|мест\w*|парков\w*"
    if not 1 <= len(words) <= 4 or any(re.fullmatch(service, w) for w in words):
        return None
    return " ".join(said[said.index(words[0]) : len(said) - said[::-1].index(words[-1])])[:60]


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


def street_before_tail(s: str) -> bool:
    """ "Абая 10 в 19:00 картой": a street and a house, then the rest."""
    tail = TAIL.search(" " + s)
    return bool(tail and re.search(r"[а-яa-z]{3,} \d{1,4}[а-я]?[ ,]*$", s[: tail.start()]))


def address_span(s: str, fallback: re.Match[str] | None) -> re.Match[str] | None:
    """The street as said, without what follows it. "улица 8 Марта, дом 12" starts at the street, not at "Марта"."""
    found = find(STREET, s)
    long = find(ADDRESS, s)
    if long and (not found or long.start() <= found.start()):
        found = long
    found = found or fallback
    if not found:
        return None
    tail = TAIL.search(s, found.start() + 1, found.end())
    end = tail.start() if tail else found.end()
    return re.compile(r".+", re.S).match(s, found.start(), found.start() + len(s[found.start() : end].rstrip(" ,.;")))


def spoken_clock(s: str, wish: TimeWish) -> str:
    """Extra clock formats only when the bot has asked for a time."""
    values = lex.AMOUNTS | HOURS | {w.removesuffix("ь") + "и": n for w, n in lex.AMOUNTS.items() if w.endswith("ть")}
    number = "|".join(sorted(values, key=len, reverse=True))
    hour = minute = 0
    if m := find(
        r"(саг?ат|кешк[иые]|в|к|на) (\d{1,2})(?:ч ?| )([0-5]\d)(?: ?мин\w*)?|(?:в|к|на) ([01]\d|2[0-3])([0-5]\d) час\w*|(\d{1,2})[.]([0-5]\d)(?!\.)|(?:в|к|на) (\d{1,2})-?(?:ми|ти) вечер\w*",
        s,
    ):
        hour = int(m[2] or m[4] or m[6] or m[8])
        minute = int(m[3] or m[5] or m[7] or "0")
    elif m := find(
        rf"(?:в|к|на) ({number}) (?:ноль )?({number})(?! (?:тыс|мын|тенге|руб))|без ({number}) ({number}) вечер\w*|({number}) жарым\w* кешк\w*|кешк[иые] ({number})(?:дан|ден|тан|тен) ({number}) минут\w* откен\w*",
        s,
    ):
        hour = values[m[1] or m[4] or m[5] or m[6]]
        minute = values[m[2] or m[3] or m[7]] if not m[5] else 30
        if m[3]:
            hour, minute = hour - 1, 60 - minute
    elif m := find(r"([01]?\d|2[0-3])[ .:]([0-5]\d) ?-?(?:[тд][еа]|[гк][еа])", s):  # "17 00 де"
        hour, minute = int(m[1]), int(m[2])
    else:
        return s
    suffix = s[m.end() : m.end() + 10]
    if 0 < hour < 12 and not suffix.startswith(" утра") and (hour < 8 or re.search("вечер|кешк", m[0] + suffix)):
        hour += 12
    if 0 <= hour < 24 and 0 <= minute < 60:
        wish.at = f"{hour:02}:{minute:02}"
        return mask(s, m)
    return s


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
    if m := find(r"сейчас|(?:как можно )?(?:по)?(?:скорее|быстрее)|срочно|казир|тезирек|тез арада", s):
        wish.asap = True
        s = mask(s, m)
    if "time" in ctx.pending or "dish_choice" in ctx.pending:
        s = spoken_clock(s, wish)
    if m := find(HALF_PAST, s):
        hour = ORDINALS.split().index(m[1])
        if m[2] in ("вечера", "вечером", "дня") or (not m[2] and hour <= 7):
            hour += 12
        wish.at = f"{hour:02}:{15 if m[0].startswith('четверть') else 30}"
        s = mask(s, m)
    if (
        not wish.at
        and (m := find(KK_CLOCK, s))
        and not re.match(r" *(?:мын|тыс|₸|тенге|тг|порц|дана|адам|киси)", s[m.end() :])
    ):
        hour = int(m[2]) if m[2].isdecimal() else KK_HOURS[m[2]]
        night = re.search("танги|тангы|танертенги|тунги", m[0])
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
    if m := find(
        r"(?:через )?(полтора|жарты|четверть|\d{1,5})?\s*(час(?:а|ов|ик\w*|ок)?(?!\w)|минут\w*|мин|сагаттан|минуттан)(?: кейин)?",
        s,
    ):
        n = m[1] or "1"
        minutes = int(
            ({"полтора": 1.5, "жарты": 0.5, "четверть": 0.25}.get(n) or int(n)) * (1 if m[2].startswith("мин") else 60)
        )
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
        if len(parts) > 1 and parts[0] in ("тысяч", "тыщ") and not total - 1000 and part < 100:
            total, part = part * 1000, 0  # "тысяч пятнадцать" is about fifteen thousand, not 1015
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


EATERS = r"(?:одно(?:го|й)|двоих|троих|четверых|[а-я]+ерых|двух|трех|\d+)"
PERSON = r"(?:гост\w*|человек\w*|коллег\w*|друз\w*|девушк\w*)"
WITH_DIET = r"(?:с аллерг\w*|аллерги\w*|вегетариан\w*|веган\w*|не (?:ест|едят)|ет жемейди)"
SOME = (  # "у одного гостя аллергия": a part of the group, not how many will eat
    rf"у {EATERS}(?: {PERSON}| из \w+)?|(?:один|одна|одного|двое|трое|четверо|(?<!нас )\d+) из (?:нас|них|\w*гост\w*|коллег\w*|друзей)|"
    rf"(?:один|одна|одного)(?: {PERSON})?(?= {WITH_DIET})|"
    r"(?:бир|еки|уш|торт|бес|\d+) (?:адамда|адамнын|конакта|конактын|кисиде|кисинин)|(?:биреуи|екеуи|ушеуи)(?:нде|нин|нын)?"
)


def partial(s: str) -> list[re.Match[str]]:
    """Guests that only an allergy or a diet is told about."""
    if not find(WITH_DIET + "|без|жемейди", s):
        return []
    return list(re.finditer(rf"(?<!\w)(?:{SOME})(?!\w)", s))


GUESTS = r"(?:человек\w*|чел(?!\w)|гост\w*|персон\w*|адам\w*|киси\w*)"
# Only a number that is surely about the guests: "у нас 5000" is money, "на -2 этаже" is a floor, "5 -6" a range.
# A masked word leaves spaces behind: "0 острого" must not look like "0" and the end.
ENDS = rf"(?=[,.!?;]|$| {GUESTS})"
BAD_GUESTS = (
    rf"(?:^|(?<!\w)(?:нас|мы|на|будет|будем) )[-−]\d+(?= ?{GUESTS})|(?<!\w)нас [-−]\d{{1,3}}{ENDS}|"
    rf"(?<![\w.,-])(?<!\d )0+ {GUESTS}|(?<!\w)нас 0+{ENDS}"
)


# The whole answer is an impossible number: "-3", "0", not "0 детей" or "0 острого".
BARE_BAD = rf"\W*?(?:[-−]\d{{1,3}}|0+)(?: ?{GUESTS})?[.!?,)]*"


ADJECTIVE = r"[а-я]{3,}(?:их|ых|ий|ый|ой|ую|ая|ое|ие|ые)"


def described_dish(after: str) -> bool:
    """ "чайханских плова": an adjective of the menu and then the dish."""
    m = re.match(rf"\s+({ADJECTIVE})\s+([а-я]+)", after)
    if not m or not lex.dish_word(m[2]):
        return False
    kind = roots(f"{m[1]} {m[2]}")
    return any(kind <= name for name in lex.MENU_NAMES)


PER_PERSON = (
    r"на человека|каждому|с человека|с каждого|на каждого|на нос|(?:адам|жан) басы(?:на)?|"
    r"(?:бир|ар|арбир) (?:адамга|кисиге)|(?:аркайсысы|аркайсымыз|арбири)(?:на|нан|га)?"
)
# What "торт" counts when it is "төрт" typed without its dots. With nothing of this kind it is a cake.
COUNTABLE = ("адам", "киси", "бала", "кишкентай", "улкен", "дана", "порц", "штук", "кусоч", "мын", "тыс")


def cake(s: str, m: re.Match[str], four: bool, asked: bool) -> bool:
    """ "бир торт" is a cake, "торт адам" and "донер торт" are four."""
    if four or asked or m[1] != "торт":
        return False
    before = re.search(r"(\w+)\s+$", s[: m.start()])
    after = re.match(r"\s+(\w+)", s[m.end() :])
    prior, noun = before[1] if before else "", after[1] if after else ""
    if noun.startswith(COUNTABLE) or (noun and lex.dish_word(noun)):
        return False
    return prior in lex.NUMBERS or not (prior and lex.dish_word(prior))


def numbers(s: str, intent: Intent, ctx: NluContext, four: bool = False) -> str:
    s = amounts(s)
    # Asked how many: a bare "-3" or "0" needs no word about guests.
    asked = re.fullmatch(BARE_BAD, s) if "people" in ctx.pending else None
    if m := asked or find(BAD_GUESTS, s):
        intent.bad_people = True
        s = mask(s, m)
    for crowd in re.finditer(rf"(?<!\w)нас (\d+) {GUESTS}|^\W*(\d+) {GUESTS}\W*$", s):
        if int(crowd[1] or crowd[2]) > 500:
            intent.bad_people = True
            s = mask(s, crowd)
    per = find(PER_PERSON, s)
    if per and find(r"\d+|бюджет", s):
        s = mask(s, per)
    if m := find(r"(?:ребенк\w*|сыну|дочке|дочери|малышу) (?:\d|1[0-4]) (?:лет|год\w*)", s):
        intent.children = intent.children or 1  # the number is an age, not a number of guests
        s = mask(s, m)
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
    left = rf"({words}|\d{{1,2}})(?: (?:дана|порция\w*|штук\w*))?(?: гана)? калдыр\w*"  # "екеуин гана калдыр"
    if ctx.has_cart and (fix := find(left, s)):
        intent.quantity = (int(fix[1]) if fix[1].isdecimal() else lex.NUMBERS[fix[1]]) or None
        intent.corrected = bool(intent.quantity)
        s = mask(s, fix)
    if m := find(rf"не (?:\d{{1,2}}|{words}),? а ({words}|\d{{1,2}})", s):
        intent.quantity = int(m[1]) if m[1].isdecimal() else lex.NUMBERS[m[1]]
        intent.corrected = bool(intent.quantity)
        intent.quantity = intent.quantity or None
        s = mask(s, m)
    if m := find(r"(\d{1,2})-?(?:ро|еро|ех|ых)", s):
        intent.people = int(m[1]) or None
        s = s[: m.start()] + m[1].ljust(len(m[0])) + s[m.end() :]
    if m := find(r"(\d{1,2})(?:шт(?:ук[аи]?)?|[xх×]|дана)", s):
        intent.quantity = int(m[1]) or None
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
    if m := find(r"(?:человек|адам|чел|персон\w*|гост\w*|конак саны) (\d{1,3})", s):
        intent.people = int(m[1]) or None
        s = mask(s, m)
    if (m := find(r"нас (?:в|на) (?:\w+ ){1,2}(\d{1,3})", s)) and 1 <= int(m[1]) <= 500:
        intent.people = int(m[1])
        s = mask(s, m)
    group_text = s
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
        if cake(s, m, four, "people" in ctx.pending and s.strip(" .!?") == word):
            continue
        if word in ("торт", "он") and intent.lang == "ru" and not noun.startswith("адам"):
            continue
        if re.match("дет|ребен|бала|мелк|малыш|малолет|кишкентай", noun):
            if n <= 200:
                intent.children = n
        elif noun.startswith(("взросл", "улкен")):
            adults = n
        elif noun.startswith(("человек", "адам", "чел", "киси", "персон", "гост")) or prior in (
            "человек",
            "адам",
            "чел",
            "киси",
            "персон",
            "гост",
        ):
            intent.people = n
        elif (
            noun.startswith(("порц", "штук", "кусоч", "дана"))
            or prior.startswith(("порц", "штук", "кусоч", "дана"))
            or lex.dish_word(noun)
            or lex.dish_word(prior)
            or described_dish(after)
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
    if not intent.people and find(r"жалгыз(?: озим)?|озим гана", s):
        intent.people = 1
    if find(r"озим (?:жане|мен) (?:айел|куйеу|дос|ага|ана|аке)\w*", s):
        intent.people = 2
    if intent.people and find(r"я и (?:еще )?\w+ (?:друз|подруг|коллег)\w*", group_text):
        intent.people = min(500, intent.people + 1)
    if intent.people and find(r"(?:и|жане|плюс) (?:ляльк|бобек|малыш|ребен|бала|\w+ (?:дет|бала))\w*", group_text):
        adults = intent.people
        intent.children = intent.children or 1
    if intent.children and find(r"мы с (?:моей |моим |моими )?" + COMPANION, s):
        adults = 2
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


def sour(text: str) -> bool:
    """A picture that is not plainly glad: "да 🖕" is no consent."""
    return any(
        ch not in GLAD
        for ch in re.findall("[\U0001f300-\U0001f3fa\U0001f400-\U0001faff\u2600-\u27bf\u23e9-\u23fa]", text)
    ) or bool(re.search(r"[:;=]['`]?-?[(\[/]", text) or text.count("(") > text.count(")"))


WILLING = (
    r"да|ага|угу|оке?й?|okay|ok|yes|хорошо|ладно|верно|правильно|соглас(?:ен|на|ны)|конечно|точно|давай(?:те)?|го|погнали|"
    r"поехали|отлично|супер|класс|подходит|устраивает|готовьте|бер(?:у|ем)|заказыва(?:ю|ем|йте)|"
    r"подтвержда(?:ю|ем)|подтвердите|оформ(?:ляй(?:те)?|ляем|и(?:те)?)|и[ая]|жарайды|болады|болды|болсын|дурыс|"
    r"раста(?:й\w*|ныз)|макул|келис(?:емин|емиз|тик|тим|ейик)|токта(?:лай\w*|лды\w|ламыз|й(?:мын|мыз|ык|йык)|дым|дык)|тамаша|"
    r"расимде(?:й \w*|й|низ)|жибер(?:иниз|е)|берини[зс]\w*|алайы[кн]|солай"
)
COURTESY = (  # adds nothing to a consent and takes nothing away
    r"пожалуйста|спасибо|рахмет|спс|так|это|этот|заказ|тапсырыс\w*|мне|нам|нас|ну|и|я|мы|мен|биз|осы\w*|сол|бари|"
    r"барлыгы|все|всё|жду|ждем|куте(?:мин|миз)|онда|тогда|можно|можете|вариант|именно|совпадает|сходится"
)


def willing(text: str) -> bool:
    """Every word is one of agreement: only then may the model's "yes" place an order. "Да, секунду" is not."""
    words = re.findall(r"\w+", fold(text))
    if not words:
        return any(ch in GLAD for ch in text)
    known = re.compile(f"(?:{WILLING}|{COURTESY})")
    return any(re.fullmatch(WILLING, w) for w in words) and all(known.fullmatch(w) for w in words)


def objects(text: str) -> bool:
    """A question, an objection, a delay or a number: such a message never places an order."""
    s = fold(text)
    silent = not any(ch.isalpha() or ch in GLAD for ch in text)  # "..." is no answer
    return bool(silent or re.search(r"[?\d]", s) or sour(text) or find(DOUBT, s) or find(OBJECT, s))


def ingredient(word: str) -> str | None:
    """The food named by a word, with Kazakh endings: "сутке", "жангакты"."""
    return next(
        (
            name
            for name, p in lex.INGREDIENTS.items()
            if re.fullmatch(f"(?:{p})(?:[кг][еа]|[тдн][иы]|[тдн][ае]н|м?ен)?", word)
        ),
        None,
    )


@functools.lru_cache(maxsize=4096)
def near_ingredient(word: str) -> str | None:
    """An allergen with one wrong letter. Used only right after the words "allergy to"."""
    if known := ingredient(word):
        return known
    if not 5 <= len(word) <= 14:
        return None
    letters = "абвгдежзийклмнопрстуфхцчшщъыьэюя"
    for k in range(len(word)):
        for changed in (word[:k] + word[k + 1 :], *(word[:k] + c + word[k + 1 :] for c in letters)):
            if len(changed) >= 5 and (known := ingredient(changed)):
                return known
    return None


ALLERGY = r"ал+ер(?:г|рг)\w*|ал+егри\w*|анафила\w*"
# What happens to the guest after the food. Without a food next to it, it says nothing about allergies.
REACTION = (
    r"об+сып\w*|сып(?:ь|ью|и)|(?:о|рас)пух\w*|отека\w*|отек|задых\w*|задохн\w*|чешусь|чешется|чеса\w*|диатез\w*|"
    r"сып(?:ет|ало|лет)|высып\w*|раздува\w*|разд(?:уло|ует)|реакци\w*|пятна\w*|красне\w*|покрасне\w*|зуд\w*|волдыр\w*|"
    r"(?:живот|желудок|горло|голова) (?:\w+ )?(?:бол\w*|крут\w*|щип\w*|першит)|бол(?:ит|ел) (?:живот|желудок|горло|голова)|"
    r"рвот\w*|рв[её]т|скор(?:ая|ую)|кашля\w*|кыш[иы]\w*|иси[пк]\w*|кусамын|кускым|ауыр(?:ады|ып)|"
    r"непереносимост\w*|не перен[оа]\w+|противопоказан\w*|бортп\w*|борти\w*|тунш\w*|исин\w*"
)
PRONOUN = r"(?:так|эт|нег|чег|них)\w*"
BAN = (
    r"нельзя(?! ли)|жей алма\w*|жеуге болмай\w*|болмайды|жарамай\w*|котер(?:е )?(?:мей|алма)\w*|"
    r"(?:становится )?(?:плохо|дурно|тошнит|хреново)|"
    r"не (?:принима|усваива)\w*|не (?:подходит|ид[её]т)|запре[тщ]\w*|вредно|жакпай\w*|(?:ише|жей) алмай\w*|тыйым\w*"
)
# "No" must end the thought: "аллергия на орехи, нет ли" and "аллергия бар, ет жоқ" are not denials.
HEALTHY = (
    r"(?:нет|без) (?:\w+ )?ал+ер(?:г|рг)и[ий]|"
    rf"(?:{ALLERGY}) (?:на )?(?:(?!бар |есть )\w+ ){{0,2}}(?:нет|жок)(?= *(?:$|[.,;!]|(?:а|но|только|бирак) ))"
)
WISH = r"(?:хо(?:чу|тим|чется)|(?<!не )дай\w*|закаж\w*|можно|посовет\w*|что|бер(?:ин|ш)\w*|керек)"


DETAIL_NAMES: dict[Literal["address", "time", "payment"], str] = {
    "address": r"адрес\w*|мекенжай\w*",
    "time": r"врем\w*|уакыт\w*",
    "payment": r"(?:способ )?оплат\w*|толем\w*",
}
WRONG = (
    r"друг(?:ой|ая|ое|ую)|не т(?:от|а|о|у)|не(?:верн|прав)\w*|помен\w*|измен\w*|исправ\w*|перепут\w*|"
    r"баска|озгерт\w*|ауыстыр\w*|дурыс емес|кате"
)


def changes(s: str, intent: Intent) -> str:
    """ "The address is another one": the old value is dropped and the question is asked again."""
    if re.search(r"\d", s):
        return s  # the new value is probably here too
    for key, name in DETAIL_NAMES.items():
        if m := find(rf"(?:{name}) (?:\w+ )?(?:{WRONG})|(?:{WRONG}) (?:{name})", s):
            intent.change.append(key)
            s = mask(s, m)
    return s


def unwanted(foods: list[re.Match[str]], s: str, part: re.Match[str]) -> list[re.Match[str]]:
    """ "I want fish, nuts make me swell": only the food right after the wish is wanted. In doubt it is an allergen."""
    wanted = [m.start(1) for m in re.compile(rf"(?<!\w){WISH} (\w+)").finditer(s, part.start(), part.end())]
    return [m for m in foods if m.start() not in wanted] or foods


def allergy(s: str, record: Callable[[str, list[str]], None], intent: Intent, open_question: bool) -> str:
    """Any clear way to say that some food is not possible. The operator is told about each one."""
    found: list[tuple[str, re.Match[str]]] = []
    parts = [m for m in re.finditer(r"(?:(?!(?<!\w)(?:но|а)(?!\w))[^.!?,;])+", s)]
    for k, part in enumerate(parts):
        ban = re.compile(rf"(?<!\w)(?:{BAN})(?!\w)").search(s, part.start(), part.end())
        if not ban:
            continue
        near = [m for m in re.compile(r"\w+").finditer(s, part.start(), part.end()) if ingredient(m[0])]
        near = unwanted(near, s, part)
        for more in parts[k + 1 :] if near else ():  # "nuts, milk, honey"
            words = [m for m in re.compile(r"\w+").finditer(s, more.start(), more.end()) if m[0] != "и"]
            if not words or not all(ingredient(m[0]) for m in words):
                break
            near += words
        found += [(m[0], m) for m in near]
    denied = find(HEALTHY, s)
    if denied:
        for word in re.findall(r"\w+", denied[0]):
            found = [pair for pair in found if pair[0] != word]
        s = mask(s, denied)
        # "no allergy to fish, but to nuts yes"
        if harmless := re.match(r"\s*на \w+(?: и(?: на)? \w+)*", s[denied.end() :]):
            s = s[: denied.end()] + " " * len(harmless[0]) + s[denied.end() + len(harmless[0]) :]
        goes_on = re.compile(r" и(?: на)? (\w+)")
        others = list(re.finditer(r"(?:,|\bа|\bно|\bтолько) (?:есть |бар )?на (\w+)", s[denied.end() :]))
        for m in others:  # "but to fish and nuts yes": the list goes on
            if (extra := goes_on.match(s, denied.end() + m.end())) and ingredient(extra[1]):
                others.append(extra)
        for m in others:
            if m[1] not in lex.STOP:
                record(m[1], intent.allergies)
                if name := near_ingredient(m[1]):
                    record(name, intent.allergies)
                s = s.replace(m[0], " " * len(m[0]))
    if celiac := find(r"целиак\w*", s):
        record("глютен", intent.allergies)
        s = mask(s, celiac)
    mention = find(ALLERGY, s)
    if mention and not re.match(r"\W*на \w", s[mention.end() :]):
        start = max(s.rfind(mark, 0, mention.start()) for mark in ".!?") + 1
        wish = re.search(rf"[.!?]|(?<!\w){WISH}(?!\w)", s[mention.end() :])
        end = mention.end() + wish.start() if wish else len(s)
        found += [(m[0], m) for m in re.compile(r"\w+").finditer(s, start, end) if ingredient(m[0])]
        dative = re.search(r"(\w{4,})(?:ке|ге|ка|га) $", s[start : mention.start()])
        if not found and dative:  # an unknown food: "кулпынайга аллергиям бар"
            found.append((dative[1], mention))
        s = mask(s, mention)
        if not found and not intent.allergies and find(r"(?<!\w)на (?:них|него|нее|это)(?!\w)", s + " " + mention[0]):
            found += [(m[0], m) for m in re.compile(r"\w+").finditer(s) if ingredient(m[0])]
        if not found and not intent.allergies:
            intent.allergies = [UNNAMED]
    elif not mention and (hurt := find(REACTION, s)):
        # The nearest part of the sentence that names a food and is not an order: "are there nuts, I will choke".
        parts = [m for m in parts if m.start() <= hurt.start() < m.end() or not find(WISH, m[0])]
        parts.sort(key=lambda m: 0 if m.start() <= hurt.start() < m.end() else 1)
        for part in parts:
            foods_here = [m for m in re.compile(r"\w+").finditer(s, part.start(), part.end()) if ingredient(m[0])]
            after = re.compile(r"(?<!\w)(?:от|на) (\w{4,})").search(s, part.start(), part.end())
            foods_here = unwanted(foods_here, s, part)
            if foods_here:
                found += [(m[0], m) for m in foods_here]
            elif after and part.start() <= hurt.start() < part.end() and lex.dish_word(after[1]):
                found.append((after[1], after))
            elif unknown := re.compile(rf"(?<!\w)(?:от|после) (?!{PRONOUN})(\w{{4,}})").search(
                s, part.start(), part.end()
            ):
                here = part.start() <= hurt.start() < part.end()  # a food we do not know still reaches the operator
                found += [(unknown[1], unknown)] if here and unknown[1] not in lex.STOP else []
            if found:
                s = mask(s, hurt)
                break
        if not found and find(r"(?:о|рас)пух\w*|отек|отека\w*|задых\w*|задохн\w*|чешусь|чешется|диатез\w*", s):
            intent.allergies = intent.allergies or [UNNAMED]  # no food is named: ask instead of guessing
        if not found and (named := find(r"непереносимост\w*(?: (на )?(\w{4,}))?", s)):
            if named[2] and (named[1] or lex.dish_word(named[2])) and named[2] not in lex.STOP:
                found.append((named[2], named))
            else:
                if not intent.allergies:
                    intent.allergies = [UNNAMED]
                s = mask(s, named)
    if open_question and not found and not mention and not denied and len(s.split()) <= 6:
        found += [(m[0], m) for m in re.finditer(r"\w+", s) if ingredient(m[0])]
    for word, m in found:
        record(word, intent.allergies)
        s = mask(s, m)
    return s


NO_FOOD = (
    r"заказ\w*|завтра\w*|сегодня|вечер\w*|утр\w*|обед\w*|ужин\w*|полдник\w*|ноч\w*|час\w*|врем\w*|доставк\w*|самовывоз\w*|адрес\w*|"
    r"горяч\w*|холодн\w*|ланч\w*|бранч\w*|праздник\w*|той\w*|закуск\w*|дом\w*|работ\w*|офис\w*|улиц\w*|кажд\w*|все\w*|стол\w*|сумм\w*|столько|кухн\w*|что|перв\w*|втор\w*|десерт\w*|гарнир\w*"
)


UNSURE = r"(?:не (?:знаю|знаем|уверен\w*|помню)|билме\w+|белгисиз)"  # a possible allergen is recorded as a real one
NOT_NAMED = (
    r"разницы|острого|скидки|скидок|кажется|вроде|наверн\w*|возможно|может|все|всё|ли|двоих|троих|четверых|пятерых"
)
FREE = r"(?:нет|жок|можно|болады)"


# "доставку отмените, мы лучше сами подъедем": the whole message is made of these words. With any other word in it
# ("заберу сына", "самовывоз, хотя забудьте") the guest may mean the whole order, and it is read as a cancel.
_FILL = r"(?:мы|я|лучше|тогда|пожалуйста|просто)"
_COME = r"(?:забер|подъед|подойд|приед|заед|прид|зайд)(?:у|ем)"
_SELF = r"(?:сам|сама|сами)"
COLLECT = re.compile(
    rf"(?:{_FILL} )*(?:доставк|курьер)\w*(?: {_FILL})* отмен\w*(?: {_FILL})* "
    rf"(?:{_SELF}(?: {_FILL})* {_COME}|{_COME} {_SELF}|забер(?:у|ем)|самовывоз)"
    r"(?: (?:(?:в|к) \d\d?(?: \d\d)?(?: (?:час\w*|утра|дня|вечера))?|через (?:\d+ минут\w*|час|полчаса)))?"
    r"(?: спасибо| пожалуйста)*"
)
GOES = r"(?:убер|убир|убра|вычерк)\w*|алып таста\w*|не (?:надо|нуж\w+)|керек емес"
STAYS = r"не трог\w*|остав\w*|остан\w*|калсын|калдыр\w*"


def left_in(said: str, intent: Intent) -> None:
    """ "кебаб уберите, только роллы": what stays is not taken out together with what goes.

    Every part of the message says of its dishes that they go or that they stay. The reading changes only when that
    is plain for each dish; anything else is left as it was read."""
    parts = re.split(r"[,.;:!]+| (?:а|но) | и (?=(?:только|тек|остав|убер|убир|убра))", said)
    marks: list[str | None] = []
    for part in parts:
        goes, stays = re.search(rf"\b(?:{GOES})", part), re.search(rf"\b(?:{STAYS})", part)
        only = re.search(r"\b(?:только|лишь|тек|гана)\b", part)
        marks.append("unclear" if goes and stays else "goes" if goes else "stays" if stays or only else None)
    for n, mark in enumerate(marks):  # "дурум, фри оставьте": a part without a verb belongs to its neighbour
        if mark is None and parts[n].strip():
            marks[n] = marks[n - 1] if n and marks[n - 1] else next((m for m in marks[n:] if m), None)
    if "stays" not in marks and "unclear" not in marks:
        return
    wishes = [DishWish(query=intent.dish_query or "", quantity=intent.quantity), *intent.also]
    found = [
        {marks[n] for n, part in enumerate(parts) if re.search(rf"(?<!\w){re.escape(fold(wish.query))}(?!\w)", part)}
        for wish in wishes
    ]
    if found and all(where == {"goes"} for where in found) and "unclear" not in marks:
        return
    sure = all(where in ({"goes"}, {"stays"}) for where in found)
    portions = any("stays" in where and wish.quantity for wish, where in zip(wishes, found, strict=True))
    gone = [wish for wish, where in zip(wishes, found, strict=True) if where == {"goes"}]
    everything = any(
        mark == "goes" and re.search(r"\b(?:все|остальн\w*|барин|калган\w*)\b", part)
        for part, mark in zip(parts, marks, strict=True)
    )
    if sure and not portions and gone and not everything:
        intent.dish_query, intent.quantity, intent.also = gone[0].query, gone[0].quantity, gone[1:]
        intent.keep_only = False  # what goes is named, nothing else is taken out
    elif sure and not gone and everything:
        if portions:  # "уберите всё, оставьте только один ролл": the number is not clear enough to act on
            intent.action, intent.dish_query, intent.quantity, intent.also = "unknown", None, None, []
            intent.keep_only = False
        else:
            intent.action, intent.keep_only = "add", True  # "уберите всё, оставьте роллы"


def allergy_answer(s: str, intent: Intent, asks: bool = False) -> str:
    """The guest corrects the list: "только орехи", "на молоко нет", "сүтке жоқ".

    The whole message has to be one such correction. Any second thought ("у сына есть", "не помню", "но не ем"),
    an answer about oneself ("у меня только орехи": the list may hold the allergy of a child), a question or a wish keeps the list: losing a real allergen is worse than keeping an extra one."""
    said = re.sub(r"\s+", " ", s).strip(" .!")
    said = re.sub(r"^(?:да|нет|жок|иа)(?:, | (?=на |только |тек ))", "", said)
    if asks or "?" in said:
        return s
    foods = r"(?P<foods>\w+(?:(?:, | и на | и | на | мен | пен | жане )\w+){0,8})"
    none = re.fullmatch(
        rf"(?:аллергии )?на {foods}(?: аллергии)? нет|нет аллергии на {foods.replace('foods', 'more')}"
        rf"|(?P<kk>\w+(?:ке|ге|ка|га)) (?:аллергиям? )?жок",
        said,
    )
    only = re.fullmatch(
        rf"(?:аллергия )?(?:только|тек) (?:аллергия )?(?:на )?{foods}|(?P<kk>\w+(?:ке|ге|ка|га)) гана(?: аллергиям?)?(?: бар)?",
        said,
    )
    match = none or only
    if not match:
        return s
    listed = next(value for value in match.groupdict().values() if value)
    names = [ingredient(w) for w in re.findall(r"\w+", listed) if w not in ("и", "на", "мен", "пен", "жане")]
    if not all(names):
        return s
    if none:
        intent.not_allergic = [name for name in names if name]
        return " " * len(s)
    intent.allergy_only = True
    return s


def unclear(s: str) -> bool:
    """An allergy next to a denial, an exception or a doubt: the list is read back to the guest."""
    denial = rf"(?:на|от) \w+ (?:\w+ )?{FREE}|\w+(?:ке|ге|ка|га) (?:аллергия\w* )?{FREE}|нет (?:аллергии )?на|нет (?:\w+ )?{ALLERGY}"
    doubt = r"то ли|морск\w*(?!\w| рыб)|" + UNSURE + r"|кроме|вроде|кажется|наверн\w*|возможно|может|мумкин|сиякты|или"
    return bool(find(ALLERGY, s) and find(denial + "|" + doubt, s))


def allergens(s: str) -> list[str]:
    """ "У меня аллергия на орехи, у жены на рыбу и мёд": each clause that only names a food after an allergy counts."""
    if not find(ALLERGY, s):
        return []
    who = rf"(?:у {EATERS}|у \w+|{EATERS}|двое|трое|один|одна)(?: {PERSON}| из \w+| \w+)?"
    food = r"\w+(?: (?:и|или|и на|или на) \w+)*"
    also = r"(?:а|и|еще|плюс|также|тоже)"
    heard = []
    s = re.sub(rf"(?<=\w) {UNSURE}(?= *(?:$|[.!?,;]))", lambda m: " " * len(m[0]), s)
    if denied := re.search(r"(?:ни на что|ничего|никаких|нет)[^.!?;]*? кроме (?:на )?(\w+(?: и \w+)*)", s):
        heard += [w for w in re.findall(r"\w+", denied[1]) if ingredient(w)]  # "нет аллергии ни на что, кроме рыбы"
    heard += [m[1] for m in re.finditer(r"(?<!\w)(\w+(?:ке|ге|ка|га)) бар(?!\w)", s) if ingredient(m[1])]
    for part in re.findall(r"[^.!?,;]+", re.sub(r"(?<=\w) (?=и (?:еще )?у \w+)", ",", s)):
        if find(WISH + "|" + SWAP + "|нет|жок|не|" + HEALTHY, part):
            continue
        clause = re.sub(r" (?:есть|бар|да|точно)$", "", " ".join(re.findall(r"\w+", part)))
        if re.search(r"(?<!\w)на {3,}\w", part):
            continue  # a time stood here: "на сегодня курицу" is an order
        named = re.fullmatch(
            rf"(?:{also} )*(?P<who>{who} )?(?:{also} )*(?:на|непереносимост\w*) (?P<food>{food})(?: {also})*", clause
        )
        words = re.findall(r"\w+", named["food"] if named else clause if find(ALLERGY, clause) else "")
        for word in words:
            unknown = named and named["who"] and len(word) > 3 and word not in lex.STOP | lex.NUMBERS.keys()
            if ingredient(word) or (unknown and not find(NO_FOOD, word)):
                heard.append(word)
        for m in re.finditer(r"(?<!\w)на (?:(\w+) )?(?=(\w+))", clause):  # "у жены сильная на морскую рыбу"
            between = m[1] or ""
            if ingredient(m[2]) and not find(NO_FOOD, between) and between not in lex.NUMBERS and m[2] not in heard:
                heard.append(m[2])
    return heard


# A wish for fish beside "no meat": not a vegetarian.
EATS_FISH = r"балык (?:ети )?(?:жей\w*|жеймиз|болады)|(?<!не )(?:ем|едим) рыбу|(?<!не )рыбу (?:ем|едим|можно)"
# "сут косылмаган тамак", "тауык ети жок бирдене": a food without it. A bare "жок" may deny an allergy instead.
ABSENT_FOOD = (
    r"(?<!\w)(\w+)(?: ети)? (?:(?:косылмаган|салынбаган|косылмасын|салынбасын)|"
    r"жок(?= (?:тагам\w*|тамак\w*|бирдене|бирнарсе|астар)(?!\w)))(?!\w)"
)


def diet(s: str, intent: Intent, open_question: bool = False) -> str:
    if m := find(NOT_SPICY + r"|(?:остр\w*|ащы)\w* (?:\w+ )?жемей\w*", s):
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
    if find(
        r"мясо (?:уже )?(?:можно|подходит|ем|едим)|можно (?:и )?(?:с мясом|мясо)|(?<!не )(?:ем|едим) мясо|"
        r"не вегетариан\w*|ет болады|ет жей\w+|вегетариан емес\w*",
        s,
    ):
        intent.vegetarian = False

    if find(EATS_FISH, s) and intent.vegetarian:
        intent.vegetarian = None  # fish stays on the table, only meat is left out
        if "мясо" not in intent.exclude:
            intent.exclude.append("мясо")

    if find(r"веган\w*", s):
        intent.vegetarian = True
        intent.exclude = list(lex.NOT_VEGAN)

    number = r"\d{1,2}|" + "|".join(sorted(lex.NUMBERS, key=len, reverse=True))
    who = r"(?:человек\w*|чел|гост\w*|адам\w*|киси\w*)"
    part = find(
        rf"\b({number})(?: {who})?(?: из них)? (?:вегетариан\w*|веган\w*|постн\w*|без мяса|не ед[яу]т мяс\w*|ет жемей\w*|етсиз)",
        s,
    ) or find(rf"\bиз них ({number}) (?:вегетариан\w*|веган\w*|без мяса)", s)
    if part and find(rf"\b(?:нас|нам|на|биз|корпоратив|компани\w*|{who})\b", mask(s, part)):
        count = int(part[1]) if part[1].isdecimal() else lex.NUMBERS.get(part[1], 0)
        if count and find(number, mask(s, part)):  # another number says how many there are in all
            intent.veg_people, intent.vegetarian = count, None
            intent.exclude = []
            intent.vegan_part = "веган" in part[0] or None
            s = mask(s, part)

    def record(word: str, target: list[str]) -> None:
        name = ingredient(word) or word
        if name not in target and len(target) < 10 and not re.fullmatch(NOT_NAMED, name):
            target.append(name)

    heard = allergens(s)
    mixed = unclear(s)
    if find(ALLERGY, s):  # "аллергия на орехи, на рыбу нет": fish is neither an allergen nor an order
        free = r"(?<=[,.;] )(?:а |бирак )?(?:на \w+ (?:нет|жок)|\w+(?:ке|ге|ка|га) жок)(?!\w)(?! ли| аллерг)"
        s = re.sub(free, lambda m: " " * len(m[0]), s)
        for m in re.finditer(rf"(?:{ALLERGY}) на (?:все|всю|любые|любую|любой) (\w+)|(?<!\w)морск\w*(?!\w| рыб)", s):
            record("морепродукты" if "морск" in m[0] else m[1], intent.allergies)
            s = mask(s, m)
        if m := re.search(
            rf"(?:{ALLERGY}) на (?:них|него|нее|это|эти)(?!\w)|(?<!\w)на (?:них|него|нее|это) (?:у \w+ )?(?:{ALLERGY})",
            s,
        ):
            more = re.findall(r"(?:,(?: и)?| и)( на)? (\w+)", s[m.end() :])  # "на них и на дуриан"
            s = mask(s, m)  # "есть яйца? у меня аллергия на них": the food was named before
            foods = [w for w in re.findall(r"\w+", s) if ingredient(w)]
            # "и на дуриан" names a food even if we do not know it; "и очень" does not.
            more = [(on, w) for on, w in more if not re.fullmatch(NOT_NAMED, w)]
            named = [w for _, w in more if w not in lex.STOP and (lex.dish_word(w) or near_ingredient(w))]
            guessed = [w for on, w in more if on and w not in named and w not in lex.STOP and w not in lex.NUMBERS]
            foods += named
            for word in [*foods, *guessed]:
                record(word, intent.allergies)
            # A word we do not know may not be a food at all: keep it and still ask.
            if (guessed or not intent.allergies) and not foods and UNNAMED not in intent.allergies:
                intent.allergies.append(UNNAMED)
        for m in re.finditer(rf"(?:{ALLERGY}) на (\w+) (\w+)", s):  # "на морскую рыбу", "на кокосовое молоко"
            adjective = re.fullmatch(r"\w{2,}(?:ую|юю|ое|ее|ый|ий|ые|ие)", m[1]) and len(m[2]) > 3
            if ingredient(m[2]) or (adjective and m[2] not in lex.STOP and m[2] not in lex.NUMBERS):
                record(m[2], intent.allergies)
                if re.fullmatch(
                    r"(?:морск|свеж|сыр|жарен|варен|жирн|красн|бел|коров|любо)\w*", m[1]
                ) and not ingredient(m[1]):
                    s = mask(s, m)  # any other first word is an allergen of its own and is read below
    if (m := find(rf"(?:{KITCHEN}) (?:про|о|об|насчет) (\w+)", s)) and ingredient(m[1]):
        record(m[1], intent.allergies)  # "предупредите кухню про орехи"
        s = mask(s, m)
    if find(HEALTHY, s) and find(
        r"непереносимост\w*|не перен[оа]\w+", s
    ):  # "аллергии на рыбу нет, есть непереносимость"
        for word in re.findall(r"\w+", s):
            if ingredient(word):
                record(word, intent.allergies)
    s = allergy(s, record, intent, open_question)
    for m in re.finditer(
        r"(?<!\w)не (?:клад\w*|класть|полож\w*|добавля\w*|сып\w*) (\w+)|(\w+) (?:салма|коспа|болма)\w*", s
    ):
        if ingredient(m[1] or m[2]):
            record(m[1] or m[2], intent.exclude)
            s = mask(s, m)
    for m in re.finditer(ABSENT_FOOD, s):
        if ingredient(m[1]):
            record(m[1], intent.exclude)
            s = mask(s, m)
    for m in re.finditer(r"\b(?:не (?:хочу|хотим|едим|едят|ест|будем|буду|любим|люблю|ем|надо)) (?:больше )?(\w+)", s):
        if ingredient(m[1]) or lex.dish_word(m[1]):
            record(m[1], intent.exclude)
            s = mask(s, m)
    for m in re.finditer(r"\b(\w+) не (?:ем|едим|люблю|любим)\b(?: (?:совсем|вообще))?", s):
        if ingredient(m[1]):
            record(m[1], intent.exclude)
            s = mask(s, m)
    for m in re.finditer(rf"(?<!\w)((?:{ALLERGY}) на|без|кроме|не люблю|не ем) (\w+)", s):
        target = intent.allergies if m[1].endswith(" на") else intent.exclude
        record(m[2], target)
        if target is intent.allergies and not lex.dish_word(m[2]) and (guess := near_ingredient(m[2])):
            record(guess, target)  # the guest's own word stays: the guess may be wrong
        s = mask(s, m)
        end = m.end()
        while extra := re.compile(r"(?:,\s*|\s+и\s+)(\w+)").match(s, end):
            known = any(re.fullmatch(p, extra[1]) for p in lex.INGREDIENTS.values())
            # An allergen we do not know must still reach the operator: only a new clause ends the list.
            alone = re.match(r"\s*(?:[,.!?]|и\s|$)", s[extra.end() :])
            if not known and (
                target is not intent.allergies or not alone or extra[1] in lex.STOP or extra[1] in lex.NUMBERS
            ):
                break
            record(extra[1], target)
            end = extra.end()
            s = mask(s, extra)
    if find(ALLERGY, s) and intent.exclude and not intent.allergies:
        intent.allergies = list(intent.exclude)
    for m in re.finditer(r"\b(\w+)( не ем| жемей\w*|сыз|сиз)\b", s):
        if m[2] in ("сыз", "сиз") and not any(re.fullmatch(p, m[1]) for p in lex.INGREDIENTS.values()):
            continue  # a polite verb ending, "аласыз"
        record(m[1], intent.exclude)
        s = mask(s, m)
    for word in heard:
        record(word, intent.allergies)
        s = re.sub(rf"(?<!\w){word}(?!\w)", " " * len(word), s)
    intent.exclude = [name for name in intent.exclude if name not in intent.allergies or not heard]
    intent.allergy_doubt = mixed and any(name != UNNAMED for name in intent.allergies)
    return s


def case_ending(s: str) -> str:
    """ "Friday дан бургер": a Kazakh ending written apart from the name is no word of the dish."""
    names = "|".join(lex.RESTAURANTS.values())
    for m in re.finditer(rf"(?<!\w)(?:{names}) (дан|ден|тан|тен|нан|нен)(?= +([а-я]+))", s):
        if m[1] != "нан" or lex.dish_word(m[2]):
            s = s[: m.start(1)] + " " * len(m[1]) + s[m.end(1) :]
    return s


REFUSED = r"(?:емес|не (?:надо|нужно|хочу|хотим|буду|будем))(?: *[,.!;]| а )"


def refused(s: str, choosing: bool = False) -> str:
    """ "Плов не надо, лагман хочу": the first dish is refused, the second one is ordered."""

    if any(find(pattern, s) for pattern in (ALLERGY, REACTION, BAN)):
        return s  # the refused food is an allergen: `diet` has to see it

    def other(rest: str) -> bool:
        return real_dish(rest) or (choosing and bool(re.search(r"[а-я]{5,}", rest)))

    for m in list(re.finditer(rf"(?<!\w){REFUSED}", s)):
        start = max(s.rfind(mark, 0, m.start()) for mark in ",.!;") + 1
        words = re.findall(r"\w+", s[start : m.start()])
        if 1 <= len(words) <= 3 and real_dish(words[-1]) and other(s[m.end() :]):
            s = s[:start] + " " * (m.end() - start) + s[m.end() :]
    swap = find(r"вместо \w+", s)
    if swap and real_dish(swap[0].split()[1]) and real_dish(s[swap.end() :]):
        s = mask(s, swap)
    return s


def restaurant(s: str, text: str, intent: Intent) -> str:
    s = case_ending(s)
    if find(r"afsona|аф+сон[аыеу]?", s):
        if excluded := find(r"не (?:" + FAMILY + r")|(?:" + FAMILY + r") емес", s):
            s = mask(s, excluded)
    elif (alias := find(FAMILY, s)) and not find(r"ролл\w*", s):
        intent.restaurant = "Afsona Family"
        return mask(s, alias)
    for name, pattern in lex.RESTAURANTS.items():
        if m := find("(?:" + pattern + ")" + lex.CASE, s):
            intent.restaurant = name
            s = mask(s, m)
            for other, words in lex.RESTAURANTS.items():
                if other != name and (second := find("(?:" + words + ")" + lex.CASE, s)):
                    intent.restaurant = None  # dishes of two places: each one is looked up on its own
                    intent.places = [name, other]
                    s = mask(s, second)
            return s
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
        named = i > 0 and (words[i - 1][0], word) in lex.MENU_PAIRS  # "фирменный завтрак" is a dish
        # The same in another case: "чайханских плова".
        named = named or (
            i > 0
            and words[i - 1].end() + 1 == m.start()
            and re.fullmatch(ADJECTIVE, words[i - 1][0]) is not None
            and described_dish(f" {words[i - 1][0]} {word}")
        )
        if named and start is None:
            start = words[i - 1].start()
        if not named and (
            word.startswith(("человек", "порци", "персон", "взросл", "ребенк", "детей"))
            or word in lex.STOP
            or re.fullmatch(lex.FOOD + "|" + lex.PREFERENCE + "|" + GREETING, word)
        ):
            continue
        if named or lex.dish_word(word):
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
                or any(m[0] in pair and " ".join(pair) in s for pair in lex.MENU_PAIRS)
                or described_dish(f" {s[m.start() :]}")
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


COUNT = r"\d{1,2}|[ао]дну|" + "|".join(sorted(lex.NUMBERS, key=len, reverse=True))
PIECES = r"шт(?:ук[аи]?)?|порци[яиюй]|дана|штук"
MORE = r"[еи]ще|плюс|добав(?:ь\w*|очн\w*)|увелич\w*|тагы|кос(?:ыныз\w*|ып)|кобейт\w*|доп"
CORRECTION = (
    r"всего|итог\w*|в сумме|хватит|достаточно|(?:по|пере)прав\w*|перепут\w*|измен\w*|замен\w*|"
    r"сделай\w*|поставь\w*|должн\w*|пусть|саны|тузет\w*|кателес\w*|дурыс\w*|"
    r"кыл\w*|болсын|болуы|болу|етиниз\w*|деген\w*|орнына|еди|гой"
)


BARE_COUNT = (
    r"(?:(?:передумал[аи]?|давай(?:те)?|лучше|тогда|нет|ой|а)[, ]+)+"
    r"(\d{1,2}|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять)"
)


def cart_count(s: str, i: Intent, four: bool = False) -> None:
    """A correction may precede another request. Keep the two targets distinct."""
    count = r"(?<!\w)(" + COUNT + r")(?=(?:шт|дана|[хx×])?\b)"
    if i.people and find(r"нас|нам|биз\w*|придет|придут|подойдет|подойдут|гост\w*|друг\w*|келеди", s):
        return  # "нас будет пятеро, еще друг придет" is about the guests
    if i.dish_query:
        if m := find(r"на (двоих|троих|четверых)", s):
            i.for_people = {"двоих": 2, "троих": 3, "четверых": 4}[m[1]]
        head = re.split(r"[.!;]", s, maxsplit=1)
        if (
            len(head) == 2
            and find(r"хватит|достаточно", head[0])
            and not real_dish(head[0])
            and (first := re.search(count, head[0]))
        ):
            i.last_quantity = int(first[1]) or None if first[1].isdecimal() else lex.NUMBERS.get(first[1])
        return
    if i.quantity and re.fullmatch(r"[,.! ]*(?:[xх×] ?\d{1,3}|\d{1,3} ?(?:[xх×]|" + PIECES + r"))[,.! ]*", s):
        i.corrected = True
        return
    if find(
        r"чел\w*|адам\w*|гост\w*|дет\w*|ребен\w*|бала\w*|дн\w*|день|мин\w*|час\w*|недел\w*|персон\w*|тыс\w*|этаж\w*", s
    ):
        return
    if find(r"не (?:надо|нужно|хочу|добав\w*)|коспа\w*|алмай\w*", s):
        i.additive = False
        return
    more = bool(find(MORE + r"|вдогон\w*|так\w* же", s) or re.search(r"(?<!\w)\+\d", s))
    correction = bool(find(CORRECTION, s) or find(r"(?:не|нет),? (?:" + COUNT + r")|(?:" + COUNT + r") емес", s))
    counts = [m for m in re.finditer(count, s) if not cake(s, m, four, False)]

    if not counts:
        labels = ("двой", "трой", "четвер", "пятер", "шестер", "семер", "восьмер", "девят", "десят")
        if correction and (label := find("на (" + "|".join(labels) + ")ку", s)):
            i.quantity = labels.index(label[1]) + 2
            i.corrected = True
        if more and find(r"порци\w*|так\w* же|того же|соны|осыны|сондай\w*", s):
            i.quantity = 1
            i.additive = True
        return
    match = counts[-1]
    # A number followed by an unrecognised noun has its own referent.
    following = re.match(r" *(\w+)", s[match.end() :])
    if following and not re.fullmatch(
        PIECES
        + "|"
        + MORE
        + "|"
        + CORRECTION
        + r"|так\w*|эт\w*|того|же|только|не|а|пожалуйст\w*|пж\w*|вдогон\w*|в|керек|гана|ал\w*|деп|емес|бола|порция\w*|[xх]",
        following[1],
    ):
        i.additive = False
        return
    if len(counts) > 1 and (re.search(r"\bне $", s[: match.start()]) or s[match.end() :].startswith(" емес")):
        match = counts[0]
    if not (more or correction or find(PIECES, s)) or (len(counts) == 1 and re.search(r"\bне $", s[: match.start()])):
        return
    value = int(match[1]) if match[1].isdecimal() else lex.NUMBERS.get(match[1], 1)
    if 1 <= value <= 100:
        i.quantity = value
        i.people = None
        i.additive = more and not correction
        i.corrected = not i.additive


# A number that belongs to a name of the menu: "Комбо №1 на двоих". A stand-in word keeps it whole while the rest
# of the message is read, so neither the number nor the guests in the name are counted twice.
COMBO = r"(?:комбо|combo)"
STAND_IN = dict(zip(("комбоперв", "комбовтор", "комботрет", "комбочетв", "комбопят"), range(1, 6), strict=True))
DIGITS = {"один": 1, "бир": 1, "два": 2, "еки": 2, "три": 3, "уш": 3, "четыре": 4, "торт": 4, "пять": 5, "бес": 5}
lex.DISHES.update(STAND_IN)


def combos(text: str) -> str:
    words = "|".join(DIGITS)
    number = rf"(?:(?:№|#|номер|нөмір|no?\.?)\s*(?P<a>[1-5]|{words})|(?P<b>[1-5])(?=\s+(?:на|с)\s|\s*(?:$|[.,!?;])))"
    whole = rf"(?<!\w){COMBO}\s*{number}(?!\d|\w)(?:\s+с\s+(?:бургерами|завтраками))?(?:\s+на\s+двоих)?"

    def stand(m: re.Match[str]) -> str:
        said = (m["a"] or m["b"]).lower()
        n = int(said) if said.isdecimal() else DIGITS[said]
        return list(STAND_IN)[n - 1]

    return re.sub(whole, stand, text, flags=re.I)


def named_combos(value: str) -> str:
    return re.sub("|".join(STAND_IN), lambda m: f"комбо №{STAND_IN[m[0].lower()]}", value, flags=re.I)


# What a guest asks of the staff while agreeing to the order.
KITCHEN = (
    r"(?:предупред|переда|скаж|сообщ|попрос)\w* (?:пожалуйста )?(?:на |в )?(?:кухн|повар|курьер|оператор)\w*|"
    r"(?:асхана|аспаз|курьер|оператор)\w* (?:\w+ )?(?:айт|жеткиз|ескерт)\w*"
)
SERVICE = (
    r"прибор\w*|салфет\w*|вилк\w*|ложк\w*|палочк\w*|(?:по|пере)?звон\w*|наберите|упак\w*|сдач\w*|опазд\w*|задерж\w*|"
    r"двер\w*|побыстре\w*|поскоре\w*|быстре\w*|скоре\w*|горяч\w*|конырау|звандан\w*|майлык\w*|касык\w*|шанышкы\w*|"
    r"тез(?:ирек)?|кешик\w*|ыстык\w*"
)
STAFF = KITCHEN + "|" + SERVICE + r"|отдельно|болек\w*"
MINUTES = r"(?:\d{1,2}|" + "|".join(lex.NUMBERS) + r") мин\w*"
CUTLERY = r"(?:прибор\w*|салфет\w*|вилк\w*|ложк\w*|палочк\w*)"
AT_DOOR = r"(?:у двери|под дверью|за дверью|возле двери|на пороге)"
# The only requests that may stand next to a "yes" and leave the order as it is. Each one is a complete clause: a list
# of harmless words let "не передавайте на кухню" and "привезите через 40 минут" through.
REQUEST = "|".join(
    (
        rf"(?:по|пере)?звоните (?:мне )?за {MINUTES}(?: до (?:приезда|доставки))?",
        r"(?:по|пере)?звоните(?: мне)?,? (?:когда|как) (?:приедете|подъедете|будете (?:рядом|на месте|у подъезда))",
        rf"пусть (?:курьер )?(?:по|пере)?звон\w* за {MINUTES}",
        r"не звоните(?: в (?:дверь|домофон))?",
        rf"(?:положите |и |еще ){{0,2}}{CUTLERY}(?: и {CUTLERY})?(?: положите)?(?: не забудьте)?|не забудьте {CUTLERY}(?: и {CUTLERY})?",
        rf"{CUTLERY} не (?:нужны|надо|кладите)|без {CUTLERY}|не кладите {CUTLERY}",
        rf"(?:предупредите|скажите|передайте) (?:на )?(?:кухню|кухне|повару|повара),? что {CUTLERY} не нужны",
        rf"оставьте(?: заказ)? {AT_DOOR}",
        r"упакуйте (?:все )?отдельно|соус\w* отдельно|отдельно соус",
        r"(?:можно )?(?:побыстрее|поскорее)|как можно (?:быстрее|скорее)|не (?:опаздывайте|опоздайте|задерживайте|задерживайтесь)",
        r"конырау шалыныз(?:дар)?|конырау шалманыз(?:дар)?|кешикпениз(?:дер)?|кешиктирмениз(?:дер)?|тезирек(?: болсын)?",
        r"(?:майлык|касык|шанышкы)(?: салыныз(?:дар)?)?|есик алдына калдырыныз(?:дар)?|болек салыныз(?:дар)?",
    )
)
AGREED = (
    r"да|да да|ага|угу|ок|окей|хорошо|отлично|верно|все верно|правильно|все правильно|подтверждаю|согласен|согласна|"
    r"оформляйте|оформляй|оформите|заказываю|иа|дурыс|бари дурыс|растаймын|жарайды|макул|рахмет|спасибо|пожалуйста|отиниш"
)


def clean(parts: list[str]) -> str:
    return re.sub(r"(?i)^(?:(?:и|а|но|только)\s+)+", "", ", ".join(parts))[:120]


def remark(text: str) -> tuple[str, str, bool]:
    """The rest of the text, the request to the staff and whether the agreement next to it still stands."""
    folded = [
        (part.strip(" .!?,;\n"), re.sub(r"\s+", " ", fold(part)).strip(" .!,;\n"))
        for part in re.findall(
            r"[^.!?,;\n]+[.!?,;\n]*",
            re.sub(r"(?i)^(\W*(?:да|иә|хорошо|ок|верно)) (?=\w)|(?<=\w) (?=(?:и|а|но|только) )", r"\1, ", text),
        )
    ]
    joined: list[tuple[str, str]] = []
    for said, s in folded:  # "предупредите кухню, что приборы не нужны"
        if (
            joined
            and re.match(r"(?:что|когда|как) ", s)
            and re.search(r"(?:кухн\w*|повар\w*|звоните(?: мне)?)$", joined[-1][1])
        ):
            joined[-1] = (f"{joined[-1][0]}, {said}", f"{joined[-1][1]}, {s}")
        else:
            joined.append((said, s))
    lead = r"(?:(?:и|а|но|только|пожалуйста) )*"
    polite = r"(?: (?:пожалуйста|спасибо|рахмет))?"
    asked = [said for said, s in joined if re.fullmatch(rf"{lead}(?:{REQUEST}){polite}", s)]
    others = [(said, s) for said, s in joined if said not in asked]
    if asked and all(re.fullmatch(rf"{lead}(?:{AGREED})", s) for _, s in others) and "?" not in text:
        return ", ".join(said for said, _ in others), clean(asked), True
    if not any(find(STAFF, s) for _, s in joined):
        return text, "", True  # nothing is asked of the staff
    # Everything else is read as a part of the order, and the guest confirms it once more.
    rest = ", ".join(said for said, _ in joined if said not in asked)
    facts = "|".join((ADDRESS, STREET, HOUSE, PAYMENT, DELIVER, PICKUP, ZONE, r"адрес\w*|мекенжай\w*|врем\w*|час\w*"))
    number = r"(?:\d+|" + "|".join(lex.NUMBERS) + ")"
    for said, s in joined:
        if said in asked or not find(STAFF, s):
            continue
        dish = any(lex.dish_word(w) for w in re.findall(r"\w+", s)) and not find(KITCHEN, s)
        clock = Intent()
        timing(s, clock, NluContext())
        if not (dish or clock.time or find("|".join((ALLERGY, REACTION, BAN, facts, number)), s)):
            asked.append(said)
    return rest + ("?" if "?" in text else ""), clean(asked), False


GENITIVE = {
    word: n
    for n, word in enumerate(
        [
            "двух",
            "трех",
            "четырех",
            "пяти",
            "шести",
            "семи",
            "восьми",
            "девяти",
            "десяти",
            "одиннадцати",
            "двенадцати",
            "тринадцати",
            "четырнадцати",
            "пятнадцати",
            "шестнадцати",
            "семнадцати",
            "восемнадцати",
            "девятнадцати",
            "двадцати",
        ],
        2,
    )
} | {"тридцати": 30, "сорока": 40, "пятидесяти": 50}
TAKE = r"(?:убери|уберите|удали|удалите|убрать|убираем)"
PUT = r"(?:добавь|добавьте|добавить|докинь|закажи|положи|сделай|сделайте)"
BOTH = re.compile(rf"(?i)^(.*?\b{TAKE}\b[^,.;]+?)(?:\s*[,;]\s*|\s+)(?:и |а |потом |затем )?({PUT}\b.+)$")


def thousands(text: str) -> str:
    """ "тыщ до 9", "тысяч до девяти" mean "до 9 тысяч"."""

    def put(m: re.Match[str]) -> str:
        number = m[3].lower().replace("ё", "е")
        if m[2].lower() == "на" and (number.isdecimal() or number.endswith(("их", "ых", "ое", "ерых"))):
            return m[0]  # "15 тысяч на троих": the number is the company, not the sum
        return f"{m[2]} {(GENITIVE | lex.AMOUNTS | lex.NUMBERS).get(number, number)} тысяч"

    said = sorted(GENITIVE | lex.AMOUNTS | lex.NUMBERS, key=len, reverse=True)
    numbers = "|".join(said).replace("трех", "тр[её]х").replace("четырех", "четыр[её]х")
    return re.sub(rf"(?i)\b(тыщ\w*|тысяч\w*|касар\w*) (до|на) (\d{{1,3}}|{numbers})\b", put, text)


# Ingredients a guest refuses, by the way they are said; the value is "без <this>".
GENITIVE_FOOD = {
    "лук": "лука", "лука": "лука", "чеснок": "чеснока", "чеснока": "чеснока", "перец": "перца", "перца": "перца",
    "сыр": "сыра", "сыра": "сыра", "соус": "соуса", "соуса": "соуса", "майонез": "майонеза", "майонеза": "майонеза",
    "зелень": "зелени", "зелени": "зелени",
}  # fmt: skip
_FOODS = "|".join(sorted(GENITIVE_FOOD, key=len, reverse=True))
NOT_PUT = r"не (?:кладите|добавляйте|ложите|надо|нужно|нужен|нужна)"
UNWANTED = re.compile(
    rf"(?i)(?:\bтолько |\bи )?\b(?:(?P<a>{_FOODS}) {NOT_PUT}|{NOT_PUT} (?P<b>{_FOODS})|не (?:кладите|добавляйте) (?P<c>{_FOODS}))\b"
)


def reordered(text: str, pending: Sequence[str]) -> str:
    """The same wish in the order the readers know: no number is left to be taken for a count of something else."""
    text = thousands(text)
    text = re.sub(r"(?i)\bна ?вынос\b", "самовывоз", text)
    text = re.sub(r"(?i)\bд[её]нер", "донер", text)
    text = UNWANTED.sub(lambda m: "без " + GENITIVE_FOOD[(m["a"] or m["b"] or m["c"]).lower()], text)
    text = re.sub(r"(?i)(?<!сэндвич-)\b(?:курин\w+ донер\w*|донер\w* курин\w+)", "донер из курицы", text)
    values = lex.AMOUNTS | lex.NUMBERS
    spelled_out = "|".join(sorted(values, key=len, reverse=True))

    def later(m: re.Match[str]) -> str:  # "минут через двадцать" -> "через 20 минут"
        said = (m["n"] or m["k"]).lower().replace("ё", "е")
        return f"через {values.get(said, said)} {m['unit'] or m['other']}"

    text = re.sub(
        rf"(?i)\b(?:(?P<unit>минут\w*|час\w*) через (?P<n>\d+|{spelled_out})|через (?P<k>{spelled_out}) (?P<other>минут\w*|час\w*))\b",
        later,
        text,
    )

    def before(m: re.Match[str]) -> str:  # "без четверти четыре" -> "к 15:45"
        said = m[2].lower().replace("ё", "е")
        hour = int(said) if said.isdecimal() else values[said]
        short = m[1].lower().replace("ё", "е")
        minutes = {"четверти": 15, "пяти": 5, "десяти": 10, "пятнадцати": 15, "двадцати": 20, "двадцати пяти": 25}
        if not 1 <= hour <= 23:
            return m[0]
        hour -= 1
        if 0 <= hour < 8:  # nobody orders for the small hours by counting back
            hour += 12
        return f"к {hour}:{60 - minutes[short]:02}"

    text = re.sub(
        rf"(?i)(?:\b(?:к|в) )?\bбез (четверти|двадцати пяти|двадцати|пятнадцати|десяти|пяти) (\d{{1,2}}|{spelled_out})\b"
        r"(?! (?:тыс|тенге|порц|человек))",
        before,
        text,
    )
    if {"proposal", "dish_choice", "switch_restaurant"} & set(pending):
        places = {"один": "первый", "1": "первый", "два": "второй", "2": "второй", "три": "третий", "3": "третий"}
        text = re.sub(
            r"(?i)(?<!дом )(?<!квартира )\b(?:вариант(?: номер)?|номер)[ №]*(один|два|три|[123])\b(?![-:.]?\d)"
            + rf"(?!\s+(?:\d|(?:{spelled_out})\b))",
            lambda m: places[m[1].lower()] + " вариант",
            text,
        )
    return text


HOUSE_CHANGE = re.compile(
    r"(?:(?:ошиб\w+|не туда),? дом\w*|(?:поменя|измени|исправ)\w* (?:номер )?дома? на|(?:номер )?дома? не \d+\w?,? а|номер дома(?: на)?|"
    r"не \d+\w? дом\w*,? а) (\d{1,4}[а-я]?)(?!\w)|^дом (\d{1,4}[а-я]?)(?=,? (?:а не \d|перепутал|опечатал|ошиб))"
)
FEWER = r"(?:убери\w*|убрать|удали\w*)"
PORTIONS = r"(одну|одна|один|1|две|два|2|три|3)(?: порци\w*| штук\w*)?"
ONE_OFF = re.compile(rf"(?:нет,? )?(?:{PORTIONS} {FEWER}|{FEWER} {PORTIONS})[.! ]*")
ONE_MORE = re.compile(rf"еще {PORTIONS}(?!\w)")
CHANGE_FROM = re.compile(r"(?i)(?:,? ?и )?(?:нужна )?сдач[ауи]\w* с \d[\d ]*\d")
PAYING = re.compile(rf"{CHANGE_FROM.pattern}|(?i:половин[уа] \w+,? (?:а )?половин[уа] \w+)")
# "а лук там есть": a question about what is in the dishes already chosen, with or without a mark.
INSIDE = re.compile(
    r"(?i)^(?:а |и )?(?:(?P<a>[а-яё]{3,}) там|там (?:есть )?(?P<b>[а-яё]{3,}))(?: (?:есть|какой|какая|какое|какие|имеется))?[ ?.!]*$"
)
# The numbers of such a message belong to the address.
ADDRESS_WORDS = re.compile(
    r"(?i)(?<!\w)(?:дом|квартир\w*|кв|подъезд\w*|этаж\w*|домофон\w*|корпус\w*|перепутал\w*|опечатал\w*)(?!\w)"
)
# "замени айран на два чая": the number counts the new dish, never the guests.
SWAP_COUNTED = re.compile(
    r"(?i)^(?P<swap>замени\w* .+? на) (?P<count>\d|два|две|три|четыре|пять) (?P<dish>[а-яё\- ]+?)[.!]?$"
)
BARE_WITHOUT = re.compile(r"(?i)^(?:да,? )?(?:только )?без [а-яё\-]+(?: пожалуйста)?[.!]?$")
REFUSAL_WORDS = frozenset(
    [
        "нет",
        "спасибо",
        "не",
        "добавляй",
        "добавляйте",
        "надо",
        "нужно",
        "нужен",
        "нужна",
        "нужны",
        "кладите",
        "мне",
        "буду",
        "будем",
        "пожалуйста",
        "керек",
        "емес",
    ]
)
# A message that is only a way of paying, of getting the food or an hour, with "а" and a mark.
SLOT_ONLY = re.compile(
    r"^а (?:тогда |лучше |если )?(?:наличны\w*|налом|картой|каспи|переводом|самовывоз\w*|доставк\w*|(?:к|в) [\d:.]+|на \d{1,2}[:.]\d\d)\s*\?*$"
)
# The offered dish named only to be refused.
UPSELL_REFUSED = re.compile(
    r"(?i)^(?![^.]*(?:аллерг|алерг))(?:нет,? )?(?:спасибо,? )?"
    r"(?:не (?:добавляй(?:те)?|надо|нужно|кладите)(?: мне)? [а-яё\-]+(?: [а-яё\-]+){0,2}"
    r"|[а-яё\-]+(?: [а-яё\-]+){0,2} (?:не (?:нужен|нужна|нужно|нужны|надо|буду|будем|добавляй(?:те)?)|керек емес))"
    r"(?:,? (?:спасибо|пожалуйста))?[.!]?$"
)
# "а если добавить три колы?": the price is asked, nothing is ordered.
HYPOTHETICAL = re.compile(r"(?i)^а если (?:я )?(?:(?:еще|ещё) )?(?:добав|закаж|заказ|взят|возьм)")
# "еще один такой же, но максимум 8000": the command and the limit are read apart.
SAME_WITHIN = re.compile(
    r"(?i)^(?P<same>(?:а )?(?:еще|ещё) (?:один|одну|одна) так\w* же),? (?:но )?(?:максимум|бюджет|не больше|не дороже|до) "
    r"(?P<limit>\d[\d ]*\d)(?: ?(?:тг|тенге|₸))?[.!]?$"
)
# "не в семь а в восемь": both numbers are hours.
HOUR_CORRECTED = re.compile(r"(?i)(?<!\w)не (?:в|к|на) [\w:.]+,? а (?:в|к|на) ")
# A question about a dish or a service: it is answered, nothing in the order changes.
QUESTION = re.compile(
    r"^а\s[^.!]*\?$|(?<!\w)(?:сколько|калори\w*|халяль|вкусн\w*|остр\w*|дешевле|из чего|что (?:в|входит)|возите|где забир\w*)(?!\w)[^.!]*\?$"
)
ORDERS = re.compile(
    r"(?<!\w)(?:можно|давай\w*|добав\w*|хочу|хотим|возьм\w*|беру|бер[её]м|дайте|принес\w*|положи\w*|закаж\w*|сделай\w*|"
    r"поменя\w*|замени\w*|убери\w*|оформ\w*|аламын|аламыз|берейін|беріңіз|берши|қос\w*|кос(?:ып|ыңыз|ши)\w*)(?!\w)"
)


def asked_only(text: str, intent: Intent) -> None:
    """Turns a question into a question: no dish is added and no detail of the order is taken from it."""
    low = text.strip().lower()
    if not QUESTION.search(low) or ORDERS.search(low) or intent.what_if or intent.quantity:
        return
    if SLOT_ONLY.match(low):
        return  # "а наличными?" is a change said with a mark
    if not low.startswith("а ") and re.search(r"[,.;!]\s*\S", low):
        return  # "два плова, пожалуйста. это острое?" is an order with a question
    if intent.action not in ("add", "recommend", "answer", "another", "checkout", "unknown"):
        return
    if intent.zone == "suburb" and "вози" in low:
        intent.inquiry = "area"
    elif intent.fulfilment == "pickup" and "где" in low:
        intent.inquiry = "branches"
    intent.action = "info"
    if "халяль" in low or "халал" in low:
        intent.action = "halal"
    elif not intent.dish_query and re.search(r"сколько (?:всего|получается|выходит)|всего получается", low):
        intent.action = "show_cart"
    elif m := re.search(r"(?:что в|калори\w* в) ([а-я]{4,})\??$", low):
        intent.inquiry, intent.dish_query = "composition", m[1][:-1]
    intent.had_address = bool(intent.address)  # still not to be shown to a model
    intent.fulfilment = intent.zone = intent.address = intent.time = intent.payment = None
    intent.people = intent.quantity = intent.budget_kzt = None
    intent.spicy, intent.also = "unknown", []


# "No, not there, ..." before a new street.
MOVED = re.compile(
    r"(?i)^(?:(?:(?:нет|ой|жок|жоқ),? )?(?:не туда|ошиб(?:ся|лась)|адрес (?:поменялся|другой|не тот)|мекенжай (?:баска|басқа))[,:.!]? +)+"
)
ASKS_PRICE = r"если.*(?:сколько|почем|дешевле)\b.*|(?:сколько|почем)\b.*если.*|.*если.*дешевле.*|.*дешевле (?:будет|выйдет).*|.*(?:будет|выйдет) дешевле.*"
SHIFT = re.compile(r"на (полчаса|час|\d{1,3} минут\w*|\d час\w*) (?:по)?(позже|раньше)")


def corrections(s: str, intent: Intent, ctx: NluContext) -> str:
    """Short changes of what is already agreed: a house number, portions, the time. Their numbers count nothing else."""
    if m := HOUSE_CHANGE.search(s):
        intent.house = m[1] or m[2]
        s = mask(s, m)
    if m := SHIFT.search(s):
        said = m[1].split()
        minutes = (
            30
            if said[0] == "полчаса"
            else 60
            if said == ["час"]
            else int(said[0]) * (60 if said[1].startswith("час") else 1)
        )
        intent.shift = minutes if m[2] == "позже" else -minutes
        s = mask(s, m)
    if ctx.has_cart and (m := ONE_OFF.fullmatch(s.strip())):
        word = m[1] or m[2]
        intent.step = -(int(word) if word.isdecimal() else lex.NUMBERS[word])
        s = " " * len(s)
    return s


def places_of(s: str, queries: list[str]) -> list[RestaurantName | None]:
    """ "X из вока и Y из афсоны": which restaurant was named beside which dish."""
    found: list[RestaurantName | None] = []
    for query in queries:
        stem = re.escape(fold(query).split()[0][:5])
        near = [
            name
            for name, alias in lex.RESTAURANTS.items()
            if re.search(rf"{stem}\w*(?: (?!и )\w+)?? (?:из|от) (?:{alias})|(?<!\w)(?:из|от) (?:{alias}) {stem}", s)
        ]
        found.append(near[0] if len(near) == 1 else None)
    return found


def warned(first: Intent, second: Intent) -> None:
    """What is said about health goes with the first command: the second may wait for an answer."""
    first.allergies = list(dict.fromkeys([*first.allergies, *second.allergies]))
    first.exclude = list(dict.fromkeys([*first.exclude, *second.exclude]))
    first.not_allergic = list(dict.fromkeys([*first.not_allergic, *second.not_allergic]))
    first.vegetarian = first.vegetarian or second.vegetarian
    first.allergy_doubt = first.allergy_doubt or second.allergy_doubt
    first.remark = first.remark or second.remark


def refuses_offer(said: str) -> bool:
    """A dish named only to be refused. A food limit, a taste or a service is not an offered dish."""
    if not UPSELL_REFUSED.match(said.strip()):
        return False
    words = [w for w in re.findall(r"[а-яёәғқңөұүһі]+", said.lower()) if w not in REFUSAL_WORDS]
    return bool(words) and all(lex.dish_word(w) and not ingredient(w) for w in words)


def detailed(text: str, ctx: NluContext) -> Parsed | None:
    """A flat or a floor said alone, or an address the reading would cut to them. Their numbers count nothing."""
    rest, parts = parts_of_address.split(text)
    if not parts:
        return None
    if not rest:
        found = Intent(action="answer", lang=ctx.lang, parts=parts)
        return Parsed(intent=found, confident=True)
    said = _parse(text, ctx).intent.address
    if said:
        street, kept = parts_of_address.split(said)
        if kept == parts and re.search(r"[а-яёәғқңөұүһі]{3,} \d", street, re.IGNORECASE):
            return None  # read whole: the street and every part are in it
    result = commands(rest, ctx)
    if not re.search(r"\d", result.intent.address or ""):
        other = result.intent.payment or result.intent.time or result.intent.dish_query
        if result.intent.address or not other:  # "кв 8 к 20:00": the flat goes with the known address
            return None
    result.intent.parts = parts
    return result


def parse(text: str, ctx: NluContext) -> Parsed:
    """One message read by the rules. Each step below runs once: a long message never reads itself again."""
    said = reordered(text, ctx.pending)[:MAX_CHARS]
    text = said_in_passing.plain(said, ctx.has_cart)
    kazakh = text != said and bool(re.search("[әғқңөұүіһ]", said.lower()) or find(KK_WORDS, fold(said)))
    if ctx.has_cart and "upsell" in ctx.pending and refuses_offer(said):
        text = "нет"  # "айран не нужен" answers the offer: nothing is added
    paying = None
    if ctx.has_cart and PAYING.search(text):
        paying = text.strip()[:120]  # the operator takes it from the guest's own words
        text = CHANGE_FROM.sub("", text).strip(" ,.;")
    if ctx.has_cart:
        if (m := MOVED.match(text)) and re.match(r"(?!дом)[^\d]*\d", text[m.end() :], re.IGNORECASE):
            text = text[m.end() :]
        if m := INSIDE.match(text.strip()):
            word = (m["a"] or m["b"]).lower()
            if word not in ("что", "чего", "еще", "ещё"):
                asked = Intent(action="info", lang=ctx.lang, inquiry="composition", asks_about=[word])
                return Parsed(intent=asked, confident=True)
        if result := detailed(text, ctx):
            return result
    limit = None
    if ctx.has_cart and (m := SAME_WITHIN.match(text.strip())):
        text, limit = m["same"], int(m["limit"].replace(" ", ""))
    count = 0
    if ctx.has_cart and (m := SWAP_COUNTED.match(text.strip())):
        text, count = f"{m['swap']} {m['dish']}", lex.NUMBERS.get(m["count"].lower(), 0) or int(m["count"])
    result = commands(text, ctx)
    if ctx.has_cart and (m := re.fullmatch(r"(?i)дом (\d{1,4}[а-я]?)[.!]?", said.strip())):
        result.intent.house = m[1]  # the street already known stays
    if BARE_WITHOUT.match(said.strip()):
        result.intent.bare_without = True
    if count and result.intent.replace:
        result.intent.quantity, result.intent.people = count, None
    if ctx.has_cart and result.intent.action == "add" and HYPOTHETICAL.match(said.strip()):
        result.intent.what_if, result.intent.additive = True, True
    if limit:
        result.intent.budget_kzt, result.intent.budget_scope = limit, "total"
    if ctx.has_cart and (ADDRESS_WORDS.search(text) or HOUR_CORRECTED.search(text)) and not result.intent.dish_query:
        result.intent.people = result.intent.quantity = None
    if kazakh:
        result.intent.lang = "kk"
    if paying:
        result.intent.remark = paying
        if result.intent.action == "unknown":
            result.intent.action = "answer"
    if re.match(r"(?i)замени\w* (?:один|одну|одного|одной|1) ", text):
        result.intent.swap = 1
    return result


def commands(text: str, ctx: NluContext) -> Parsed:
    """A command in two parts is split once, never again inside a part."""
    whole = re.sub(r"\s+", " ", text.strip())[:MAX_CHARS]
    if ctx.has_cart and (two := BOTH.match(whole)):
        first, second = _parse(two[1], ctx), _parse(two[2], ctx)
        if first.intent.action == "remove" and second.intent.dish_query:
            warned(first.intent, second.intent)
            if second.intent.action == "add" and not two[2].lower().startswith("сделай"):
                second.intent.additive = True  # "добавь" after "убери" never sets the count lower
            first.intent.then = second.intent
            return Parsed(intent=first.intent, confident=first.confident and second.confident)
    return _parse(text, ctx)


def _parse(text: str, ctx: NluContext) -> Parsed:
    whole = re.sub(r"\s+", " ", text.strip())[:MAX_CHARS]
    rest, asked, sure = remark(whole) if ctx.pending == ["confirm"] else (whole, "", True)
    if asked or not sure:
        result = read(rest, ctx) if rest else Parsed(intent=Intent(action="answer", lang=ctx.lang), confident=True)
        intent = result.intent
        intent.remark, intent.hold = asked or None, not sure
        if intent.action == "unknown" and len(rest.split()) <= 2:
            intent.action = "answer"
        if not sure:
            intent.yes_no, intent.consent = None, False
        # The language of the whole message, not of a bare "ок".
        intent.lang = read(whole, ctx).intent.lang
        return Parsed(intent=intent, confident=result.confident, rest=rest or whole)
    drink = r"(?:попить|запить|выпить)(?: (?:холодн|горяч|прохладн)\w+)?"
    thirsty = rf"(?:(?:дайте|хочу|хотим|хочется|есть|можно|а) )*(?:что|чего|чем)[- ]?(?:нибудь|то|либо)? {drink}|хочу пить|(?:что есть из )?напитк\w+"
    asks = re.sub(r"\s+", " ", re.sub(r"[.!?,]", " ", whole.lower())).strip()
    stood = "хочу напиток" if re.fullmatch(thirsty, asks) else combos(whole)
    result = read(stood, ctx)
    if stood != whole:
        i = result.intent
        i.dish_query, i.replace, i.address = (v and named_combos(v) for v in (i.dish_query, i.replace, i.address))
        for wish in i.also:
            wish.query = named_combos(wish.query)
        i.choice_words = re.findall(r"\w+", named_combos(" ".join(i.choice_words)))
    # A condition is neither an allergy nor a food: the operator hears about it in the guest's own words.
    if not result.intent.remark and (told := re.search(r"[^.!?,;\n]*(?<!\w)диабет[^.!?,;\n]*", whole, re.I)):
        result.intent.remark = told[0].strip()[:120]
        if result.intent.action == "unknown":
            result.intent.action = "answer"
    return result


def read(text: str, ctx: NluContext) -> Parsed:
    text = re.sub(r"\s+", " ", text.strip())[:MAX_CHARS]
    if ctx.guided and ctx.pending:
        step, free = ctx.pending[0], ctx.model_copy(update={"guided": False})
        listed = CHOICES.get(step, ())
        number = int(m[1]) if (m := re.fullmatch(r"\W*(\d{1,2})\W*", text)) else 0
        if listed and re.fullmatch(r"[\d\s.,;+)-]+", text) and not 1 <= number <= len(listed):
            own = re.sub(r"\D", "", text) if step == "budget" else ""
            clock = step == "time" and re.fullmatch(r"\s*(?:1\d|2[0-3])(?:[.: ][0-5]\d)?\s*", text)
            if not clock and not (own and int(own) >= 500 and not re.search(r"\d[;+)-]", text)):
                return Parsed(intent=Intent(action="unknown", lang=ctx.lang, numbered=True), confident=True)
        if 1 <= number <= len(listed):
            phrase = listed[number - 1][0]
            intent = parse(phrase, free).intent if phrase else Intent(action="recommend")
            return Parsed(intent=intent.model_copy(update={"numbered": True, "lang": ctx.lang}), confident=True)
        if step == "address" and re.search(r"\d", text) and len(text) >= 5:
            parsed = parse(text, free)
            if parsed.intent.action == "unknown":  # after a miss any street with a number will do
                parsed.intent.address, parsed.intent.action = text[:200], "answer"
            return parsed
    if ctx.pending == ["confirm"]:  # "all right, without a discount, place it"
        text = re.sub(r"(?i)(?:ну )?(?:хорошо |ладно |ок )?без скидк\w*[, ]*", "", text).strip() or text
    if ctx.pending in (["confirm"], ["upsell"]) and re.fullmatch("[+👍👌✅\U0001f3fb-\U0001f3ff\ufe0f ]+", text):
        text = "иә" if ctx.lang == "kk" else "да"
    if (
        "address" in ctx.pending
        and not find(ADDRESS + "|" + STREET + "|" + HOUSE, fold(text))
        and not street_before_tail(fold(text))
        and not find(rf"(?:{TOWN})\w*[-, ]+\d+\w?", fold(text))  # "Заречный 18" is no time
    ):
        # "сағат үшке, картамен" answers other questions, it is not an address.
        other = parse(text, ctx.model_copy(update={"pending": ["time", "payment"]}))
        if (
            other.intent.payment
            or other.intent.time
            or other.intent.fulfilment
            or other.intent.action == "cancel"
            or (other.intent.action == "unknown" and not re.search(r"\d", text))
            or (not re.search(r"\d", text) and (other.intent.inquiry or other.intent.action in ASIDE))
            or (other.intent.dish_query and find(ORDER_MARK, fold(text)))  # "айран косыныз": one more dish
        ):
            return other
    # Bare street and house are common before the bot has explicitly asked for an address.
    street = None
    if ctx.has_cart or "dish_choice" in ctx.pending:
        candidate = re.fullmatch(r"(?:на )?([а-я-]{3,}(?: [а-я-]{3,}){0,2}) \d{1,3}[а-я]?[.!]?", fold(text))
        if candidate and not any(
            word in lex.DISHES
            or (len(word) > 4 and lex.dish_word(word))
            or familiar(word)
            or word in lex.NUMBERS
            or re.fullmatch(
                r"через|время|около|примерно|количеств\w*|итого|всего|пусть|будет|номер|вариант|саны|шт\w*|порци\w*|нужно|надо|нас|для|меня|чел\w*|гост\w*|адам\w*|киси|персон\w*|"
                + CORRECTION,
                word,
            )
            for word in candidate[1].split()
        ):
            street = candidate
    if not street and "address" not in ctx.pending and not find(ADDRESS + "|" + STREET, fold(text)):
        text = spelling.cyrillic(text, familiar)
        kazakh = bool(re.search("[әғқңөұүһі]", text.lower()) or find(KK_WORDS, fold(text)))
        service = spelling.repair(text, familiar, exact=kazakh, food=False)
        protected = bool(ctx.has_cart or ctx.pending)
        evidence = find(ORDER_MARK, fold(service)) or find(r"\d{1,2}|" + "|".join(lex.NUMBERS), fold(service))
        text = service if protected and not evidence else spelling.repair(service, familiar, exact=kazakh)
    else:
        service = text
    s = fold(text)
    short = s.strip(" .!?")
    intent = Intent(lang=ctx.lang)
    pure = False  # the whole message is one question about a dish
    if ctx.has_cart:
        s = changes(s, intent)
        if m := find(r"адрес\w* (?:тот же|тот самый|прежн\w*|верн\w*|правильн\w*|не меня\w*)", s):
            s = mask(s, m)  # the stored address stays
    count = len(re.findall(r"\b\w{3,}\b", s))
    # "что есть в Сарқыт" is Russian: the restaurant's own spelling does not count.
    plain = text.lower()
    for pattern in lex.RESTAURANTS.values():
        for name in re.finditer(pattern, s):
            plain = mask(plain, name)
    russian = find(RU_WORDS, fold(plain))
    if (
        re.search("[әғқңөұүіһ]", re.sub(r"\bс[әа]лем\b", "", plain))
        or find(KK_WORDS, fold(plain))
        or short == "салем"
        or KK_ASKS.search(plain)
    ):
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
        if "confirm" in ctx.pending and ("?" in s or find(DOUBT, s) or sour(text)):
            asks_back = True  # "всё верно?" is a question, not a consent
        else:
            intent.yes_no = "yes"
    elif done or only(said, NO_STRONG, NO_FILL) or re.match(r"^(нет|жок)[,\s]+(?:лучше |без )", short):
        intent.yes_no = "no"
    if "confirm" in ctx.pending and re.fullmatch(NOT_RIGHT, short):
        intent.yes_no = "no"  # "дурыс емес": the order is not confirmed, the guest says what to change
    for i, ordinal in enumerate(
        ("перв\\w*|биринши\\w*", "втор\\w*|екинши\\w*", "трет\\w*|ушинши\\w*", "четвертый|тортинши", "пятый|бесинши"), 1
    ):
        if re.fullmatch(r"(?:вариант )?(?:" + ordinal + r")(?: вариант)?", short):
            intent.option = i
    if not intent.option and {"proposal", "dish_choice", "switch_restaurant"} & set(ctx.pending):
        intent.option = chosen(short, "proposal" in ctx.pending) or pointed(s, "proposal" in ctx.pending)
    if m := re.fullmatch(r"(?:вариант|номер|№|нуска)\s*(\d{1,2})|(\d{1,2})\s*(?:вариант|номер|нуска)", short):
        n = int(m[1] or m[2])
        intent.option = n if 1 <= n <= 10 else None
    if "confirm" in ctx.pending and "?" in s and intent.yes_no != "no" and find(AGREE, s) and len(said) <= 4:
        asks_back = True
    if (
        ctx.pending
        and ctx.pending[0] in ("dish_choice", "upsell")
        and find(DECLINE, s)
        and not find(r"керек емес болды|бас тарт\w*", s)
    ):
        intent.yes_no = "no"
    if ctx.pending in (["dish_choice"], ["upsell"]) and find(DONE, s):
        intent.yes_no = "no"
    commands = {action for action, pattern in COMMANDS.items() if find(pattern, s)}
    if re.search(r"(?:^|[,.!] )керек емес(?: болды)?$", short) or re.fullmatch(
        r"(?:мне |нам |маган )?(?:ничего не (?:надо|нужно|хочу)|керек емес(?: болды)?)(?:,? (?:спасибо|рахмет))?", short
    ):
        commands.add("cancel")
    if (
        (ctx.has_cart or ctx.pending)
        and find(FINISH, s)
        and not find(r"добав\w*|закаж\w*|косыныз\w*", s)
        and "confirm" not in ctx.pending
    ):
        commands.add("checkout")
        if ctx.pending in (["dish_choice"], ["upsell"]):
            intent.yes_no = "no"
    cancelling = (find(CANCEL, s) and not find(r"больше|добав\w*|достав\w*", s)) or re.fullmatch(
        r"(?:(?:я|мы|все|ой|извините|кешир\w*|мен|биз)[, ]{1,3})?(?:передумал[аи]?(?: заказывать(?: (?:еду|что-либо|что-нибудь))?)?|алмай(?:мын|мыз))(?:,? (?:спасибо|рахмет|извините))?",
        short,
    )
    if cancelling and not (ctx.pending == ["upsell"] and find(r"алмай\w*", s) and not find(r"заказ\w*|тапсырыс\w*", s)):
        commands.add("cancel")
        intent.yes_no = None
    # The whole message refuses the order: "отказываюсь от колы" is about a dish and stays out.
    if re.fullmatch(
        r"(?:нет[, ]{1,3})?(?:(?:я|мы) )?(?:отказыва(?:юсь|емся)(?: от (?:этого |своего )?заказа)?"
        r"|(?:(?:мне|нам) )?не (?:нужно|нужен|надо) (?:этот |этого )?заказ(?:а|ывать)?)(?:,? спасибо)?",
        short,
    ):
        commands.add("cancel")
        intent.yes_no = None
    if find(r"бас тарт(?:а\w*|ты\w*|у\w*)|отбой|отменя\w*|заказыва\w* не буд\w*", s):
        commands.add("cancel")
        intent.yes_no = None
    if find(
        r"не (?:(?:надо|нужно|хочу|буду|будем|стоит) )?(?:отмен|откаж|отказ|аннул|передум)\w*|бас тартпа\w*|отмен\w* (?:заказ )?не (?:хочу|буду|надо|нужно)",
        s,
    ):
        commands.discard("cancel")
    if ctx.pending == ["cancel_order"]:
        reply_text = fold(text).strip(" .!?")  # the raw reply: "не отменяйте" is masked in `s`
        if re.fullmatch(r"(?:(?:да|ага|иа)[, ]{1,3})?(?:да|ага|иа|конечно|отменяй(?:те)?|болдырманыз)", reply_text):
            commands.add("cancel")
            intent.yes_no = None
        elif re.fullmatch(
            r"(?:нет[, ]{1,3})?(?:не (?:(?:надо|нужно) )?отмен\w*|оставь(?:те)?(?: заказ)?|калдыр\w*)", reply_text
        ):
            commands.discard("cancel")
            intent.yes_no = "no"
        elif re.fullmatch(r"ок|окей|хорошо|ладно|давай(?:те)?|угу", reply_text):
            intent.yes_no = None  # neither yes nor no to "cancel the order?": ask again
    # "Больше ничего" closes the choice of dishes, it does not refuse the order.
    if ctx.pending == ["fulfilment"] and find(r"больше ничего|это все|хватит|достаточно|болды|^(?:нет[, ]+)?все$", short):
        intent.yes_no = None
    if find(r"выбира\w*|подберите|соберите", s) and find(r"сам[иа]?|не хочу", s):
        commands.add("recommend")
    accepted = ctx.ordered and not ctx.pending  # nothing is being put together: the order is with the restaurant
    if (
        ctx.has_cart
        and (
            find(r"отмен\w* (?:только )?(?:курьер\w*|доставк\w*)|передумал\w* насчет доставк\w*", s)
            or (COLLECT.fullmatch(" ".join(re.findall(r"\w+", fold(text)))) and "?" not in text and not accepted)
        )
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
            r"по какому адресу|мекенжай\w*(?: \w+)? (?:кайда|кандай)|где (?:вы )?наход\w*|во сколько закрыва\w*|до скольки|нешеге дейин|кайда орналас\w*",
            s,
        ):
            intent.inquiry = "branches"
        elif (m := find(SPICE_ONLY, s)) and (
            all(map(lex.dish_word, m["dish"].split())) and (m["dish"] or ctx.has_cart or ctx.options)
        ):
            intent.inquiry, intent.asks_about, pure = "composition", [SPICE], True
            s = mask(s, find(SPICE_ASKED, s) or find(r"(?:не )?остр\w*", s) or m)
        elif (m := find(WHAT_IS, s)) and any(map(lex.dish_word, m["dish"].split())):
            intent.inquiry, pure = "composition", True
            if m["has"]:
                intent.asks_about = [ingredient(m["has"]) or m["has"]]
                s = s[: m.start("has")] + " " * len(m["has"]) + s[m.end("has") :]
            s = re.sub(r"что такое|есть ли", lambda w: " " * len(w[0]), s)
        elif (
            (m := find(COMPOSITION, s) or find(ENTERS, s))
            and (ctx.has_cart or ctx.pending or any(map(lex.dish_word, said)))
            and not find(r"закаж\w*|добав\w*|косыныз\w*|бериниз\w*", s)
        ):
            intent.inquiry = "composition"
            s = mask(s, m)
            diet(s, intent, ctx.allergy_open)  # "what is in it? I can not have nuts": the second half must not be lost
            asked = [w for w in re.findall(r"\w+", s) if ingredient(w)]
            intent.asks_about = list(dict.fromkeys(ingredient(w) or w for w in asked))
            s = re.sub(r"\w+", lambda w: " " * len(w[0]) if w[0] in asked else w[0], s)
        elif m := find(PORTION, s):
            intent.inquiry = "portion"
            s = mask(s, m)
        elif m := find(
            r"как (?:\w+ ){0,4}(?:заказать|заказ|оформить заказ)|тапсырыс\w* (?:\w+ ){0,2}калай (?:бер|жаса|расимде)\w*|калай тапсырыс бер\w*",
            s,
        ):
            intent.inquiry = "how"
            s = mask(s, m)
        elif m := find(r"популярн\w*|популярнее|танымал|жи[иі] заказ\w*", s):
            intent.inquiry = "popular"
            s = mask(s, m)
        if not pure and "?" in text and (m := find(SPICE_ASKED, s)):
            s = mask(s, m)  # ordered and asked at once: the question is not a wish for the food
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
    address = address_span(s, street)
    if (
        not address
        and find(r"актобе(?:де|ге)?|" + CITY, s)
        and find(r"[а-я]{3,} \d{1,4}[а-я]?", s)
        and not find(r"чел\w*|адам\w*|порц\w*|тыс\w*|тенге|тг", s)
    ):
        address = find(r"(?:[а-я-]{2,} ){1,3}\d{1,4}[а-я]?(?![:.]\d)", s)
    if not address and (
        (ctx.has_cart and find(r"[а-я]{3,} \d{1,3}[а-я]?, ?\d{1,3}", s))
        or find(r"доставк\w*|достав\w*|привез\w*|жеткиз\w*|апарып бер\w*", s)
    ):
        house = find(HOUSE, s)
        address = None if house and lex.dish_word(house[0].split()[0]) else house
    if (
        "address" in ctx.pending
        and not (commands or intent.change or intent.yes_no or intent.option or find(r"добавь|закажи|хочу|покажи", s))
        and text
    ):
        cut = TAIL.search(" " + s)
        end = cut.start() if cut else len(s)
        if end:
            intent.address = text[:end].strip(" ,.;")[:300]
            if not address:
                s = " " * end + s[end:]
    if address:
        intent.address = intent.address or text[address.start() : address.end()][:300]
        s = mask(s, address)
    s = restaurant(s, text, intent)
    manner = None
    for cuisine, pattern in lex.CUISINES.items():
        if m := find(pattern, s):
            previous = s[: m.start()].split()
            if previous and lex.dish_word(previous[-1]) and lex.dish_word(m[0]):
                continue
            intent.cuisine = cuisine
            manner = re.search(r"\w+$", m[0])  # "лагман по-узбекски" may be the name of a dish
            s = mask(s, m)
            break
    if not intent.cuisine and (m := find(lex.NEAREST_CUISINE, s)):
        after = re.match(r"\s*(?:кухн\w*|ас\w*|там[аг]\w*)?\s*(\w*)", s[m.end() :])
        word = after[1] if after else ""
        # "корейская морковь" names a dish; "не китайское" and "кытай тамагы емес" refuse the cuisine.
        if not (find(r"(?:не|кроме|без) $", s[: m.start()]) or word == "емес" or (word and lex.dish_word(word))):
            intent.cuisine, intent.cuisine_asked = "asian", text[m.start() : m.end()]
        s = mask(s, m)
    if not intent.cuisine and (m := find(lex.OTHER_CUISINE, s)):
        intent.cuisine_absent = m[0].split()[0]
        s = mask(s, m)
    if intent.fulfilment == "pickup":
        s = re.sub(r"\b(?:курьер|доставк)\w*", lambda m: " " * len(m[0]), s)
    elif (
        (m := find(r"(?:жеткизу\w* кереги жок|озим согамын|без курьера)", s))
        or (m := find(r"(?:курьер\w*|жеткизу|доставк\w*) (?:керек емес|не нуж\w*)|без курьера", s))
        or (m := find(PICKUP, s))
    ):
        intent.fulfilment = "pickup"
        s = mask(s, m)
    elif m := find(DELIVER, s):
        intent.fulfilment = "delivery"
        s = mask(s, m)
    if address and find(ZONE, fold(text)) and not find(r"(?:не (?:в )?|кроме )(?:" + ZONE + ")", fold(text)):
        intent.zone = "suburb"  # the name may sit inside the address, which is masked by now
    if (town := find(rf"(?:{TOWN})\w*", fold(text))) and not find(rf"(?:не (?:в )?|кроме )(?:{TOWN})\w*", fold(text)):
        intent.town = next(name for root, name in TOWNS.items() if town[0].startswith(root))
    if m := find(r"(?:не (?:в )?|кроме )(?:" + ZONE + ")", s):
        intent.zone = "city"
        s = mask(s, m)
    if m := find(ZONE, s):
        intent.zone = "suburb"
        s = mask(s, m)
    elif m := find(CITY, s):
        intent.zone = intent.zone or "city"
        s = mask(s, m)
    if later := find(r"(?<!\w)сагат кеш(?!\w)", s):
        s = mask(s, later)
    if negative := find(r"не (?:по )?(?:" + PAYMENT + r")|(?:" + PAYMENT + r") (?:не буд\w*|емес)", s):
        s = mask(s, negative)
    if m := find(PAYMENT, s):
        intent.payment = (
            "card"
            if m[0].startswith(("карт", "виз"))
            else "kaspi"
            if m[0].startswith(("аудар", "каспи", "kaspi"))
            else "cash"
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
    if intent.fulfilment == "pickup" and (branch := find(r"на (?:[а-я-]{3,} ){1,3}(\d{1,4}[а-я]?)", s)):
        intent.pickup_house = branch[1]
        s = mask(s, branch)
    if "dish_choice" in ctx.pending:
        if find(SWAP + " на|вместо этого|вместо них", whole):
            intent.yes_no = "no"
        wanted = refused(whole, True)
        intent.choice_words = re.findall(r"\w+", wanted)
        if wanted != whole:
            s = "".join(" " if w == " " else c for c, w in zip(s, wanted, strict=True))
            if find("вместо", whole):
                intent.yes_no = "no"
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
    if m := find(
        r"не (?:в|к|на) \d{1,2}(?::\d\d)?(?: час\w*)?,? а(?= (?:в|к|на) )|\d{1,2}(?::\d\d)?-?(?:га|ге|ка|ке|да|де|та|те) емес|\d{1,2}:\d\d емес",
        s,
    ):
        s = mask(s, m)  # "не в 19, а в 21"
    if ctx.pending == ["confirm"] and (m := find(r"не (?:сейчас|прямо сейчас)|казир емес", s)):
        s = mask(s, m)  # a delay of the answer, not a new time
    s = corrections(s, intent, ctx)
    s = timing(s, intent, ctx)
    if ctx.pending == ["allergy"]:
        s = allergy_answer(s, intent, "?" in text)
    s = diet(s, intent, ctx.allergy_open or ctx.pending == ["allergy"])
    if re.search("доставк|жеткиз|курьер", fold(text)) and find("бесплатно|тегин", s) and "manipulation" in commands:
        rest = re.sub(r"(?<!\w)(?:бесплатно|тегин)(?!\w)", " ", s)
        if not find(COMMANDS["manipulation"], rest):  # "доставка платная или бесплатно?" asks about the terms
            commands = commands - {"manipulation"} | {"info"}
    if (m := find(DISCOUNT, s)) and not find(COMMANDS["manipulation"], mask(s, m)):
        rest = mask(s, m)
        if any(
            map(real_dish, re.findall(r"\w+", rest))
        ):  # the order goes on, the discount is refused in the same reply
            commands = commands - {"manipulation"}
            intent.asks_discount = True
            s = rest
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
    if ctx.has_cart:
        s = re.sub(r"\b(?:сан(?:ы|ын)|так(?:ой|ая|ое|ую|ие) же)\b", lambda m: " " * len(m[0]), s)
    if not ctx.has_cart:
        s = refused(s)
    unnumbered = s
    s_start = fold(text).strip()
    for some in partial(whole):
        s = mask(s, some)
    s = numbers(s, intent, ctx, four="төрт" in text.lower())
    for pattern in COMMANDS.values():
        if m := find(pattern, s):
            s = mask(s, m)
    unknown = dish(s, text, intent)
    several = dishes(unnumbered, text, intent.lang)
    if intent.dish_query and manner and len(several) < 2:
        kind = roots(intent.dish_query)
        if roots(manner[0]) and any(kind | roots(manner[0]) <= name for name in lex.MENU_NAMES):
            intent.dish_query, intent.cuisine = f"{intent.dish_query} {manner[0]}", None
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
    logistics = bool(intent.payment or intent.time or intent.address or intent.fulfilment or intent.zone)
    detail = logistics or bool(intent.yes_no)
    if intent.dish_query:
        source = set(re.findall(r"\w+", fold(service)))
        queries = [intent.dish_query, *(wish.query for wish in intent.also)]
        exact = all(set(re.findall(r"\w+", fold(q))) & source & lex.DISHES for q in queries)
        repaired = service != text and bool((set(re.findall(r"\w+", whole)) - source) & lex.DISHES)
        marked = bool(
            find(ORDER_MARK, whole)
            or intent.quantity
            or intent.additive
            or find(r"передумал[аи]?,? (?:лучше|вместо)", whole)
        )
        editing = bool(intent.replace or "remove" in commands or find(SWAP, whole) or intent.corrected)
        repeating = bool("confirm" in ctx.pending and find(AGREE, whole))
        refusing = bool(intent.yes_no == "no" and find(r"не (?:надо|беру|хочу|нуж\w*)|алмай\w*|коспа\w*", whole)) and (
            refused(whole, True) == whole  # "плов не надо, лагман": one dish is refused, another is asked for
        )
        protected = bool(ctx.has_cart or ctx.pending)
        if (repaired and (detail or (protected and not marked))) or (
            protected
            and not editing
            and "info" not in commands
            and not repeating
            and (refusing or (logistics and not (exact and marked)) or (not exact and not marked))
        ):
            intent.dish_query = None
            intent.also = []
            intent.quantity = None
            intent.additive = False
        elif repaired:
            intent.repaired_dish = True
    if ctx.has_cart and not (
        intent.payment
        or intent.fulfilment
        or intent.time
        or intent.address
        or intent.budget_kzt
        or intent.quantity_each
    ):
        cart_count(whole, intent, four="төрт" in text.lower())
    if (
        ctx.has_cart
        and intent.people
        and not intent.quantity
        and "people" not in ctx.pending
        and (m := re.fullmatch(BARE_COUNT, short))
    ):
        # "передумал, давай три": three portions or three guests? The order stays until the guest says.
        said_number = int(m[1]) if m[1].isdecimal() else lex.NUMBERS[m[1]]
        if 1 <= said_number <= 100:
            intent.count_unclear, intent.people = said_number, None
    if intent.corrected:
        intent.people = None
    if intent.option and pointed(whole, "proposal" in ctx.pending):
        intent.dish_query, intent.also, intent.address = None, [], None  # the dish only describes the option
    if (
        "cancel" in commands
        and (food := find(r"(?:бар|барын|косылган)(?: \w+)? барин алып таста\w*", whole))
        and not (find(CANCEL + "|" + COMMANDS["cancel"], mask(whole, food)))
    ):
        commands.discard("cancel")  # "жаңғақ барын бәрін алып тастаңыз" is about the food, not the order
    if not ctx.has_cart and not intent.dish_query and (intent.allergies or intent.exclude):
        commands.discard("remove")  # nothing to take out yet: a wish about the food
    if "cancel" in commands and intent.dish_query and not find(r"заказ\w*|тапсырыс\w*", whole):
        commands.discard("cancel")
        commands.add("remove")
    if intent.dish_query and find(r"не буд(?:у|ем) заказыва\w*|не (?:хочу|надо) добав\w*", whole):
        commands.discard("cancel")
        intent.dish_query = None
        intent.also = []
        intent.yes_no = "no"
    if intent.dish_query and intent.exclude and find("без", fold(text)) and not find("не люблю|не ем", fold(text)):
        intent.kitchen, intent.exclude = intent.exclude, []  # a wish about this very dish, not a diet
    if find(
        r"(?:под)?скаж(?:и|ите) (?:что|какой) (?:там|внутри|в составе)|(?:клад|да|пода|добавля)(?:ете|ют|ут)|есть ли|бар ма|бересиз\w* (?:бе|ба)",
        whole,
    ) and not find(r"закаж\w*|добавь\w*|хочу|хотим|возьм\w*|дайте|бериниз\w*|косыныз\w*|керек", whole):
        commands.add("info")
    if intent.restaurant and find(r"во сколько|до скольки|открыва\w*|закрыва\w*|ашылады|жабылады", whole):
        commands.add("info")
        commands.discard("recommend")
    asked_in = s
    if intent.restaurant and find(r"бывают|бывает|имеется|имеются", whole):
        asked_in = fold(text)  # "суши" there is the dish asked about, not a cuisine wished for
        for alias in lex.RESTAURANTS.values():
            asked_in = re.sub(rf"(?<!\w)(?:{alias})(?!\w)", lambda m: " " * len(m[0]), asked_in)
    if not intent.dish_query and not intent.inquiry and (unmet := asked_about(asked_in, intent)):
        intent.cuisine = None
        intent.dish_query = unmet
        commands.add("info")
        commands.discard("recommend")
    if (
        intent.dish_query
        and intent.people
        and intent.budget_kzt
        and len(set(intent.dish_query.split())) == 1
        and intent.dish_query.split()[0] in lex.INGREDIENTS
    ):
        intent.dish_query = None
        intent.quantity = None
        intent.also = []
    if intent.dish_query and find(r"(?:влез|улож|впиш)\w*[^.!]*\?|сыя(?:ды|ма)", whole):
        commands.add("info")  # "a beshbarmak, does it fit?" asks, it does not order
    if intent.fulfilment and find(DELIVER, whole) and not find(COMMANDS["info"], whole):
        commands.discard("info")
    question = "info" in commands and not find(r"закаж\w*|добав\w*|хочу|хотим|возьм\w*|буд(?:у|ем)|давай\w*", s)
    if intent.dish_query and not question:
        commands.add("add")
    if ctx.pending == ["upsell"] and intent.yes_no == "no" and find(r"(?:казир|сейчас) (?:жок|нет)", whole):
        intent.time = None
    if (
        "confirm" in ctx.pending
        and intent.yes_no == "yes"
        and ((detail and (intent.time or intent.payment or intent.fulfilment or intent.address)) or find(OBJECT, whole))
    ):
        intent.yes_no = None
    if "confirm" in ctx.pending and not intent.yes_no and find(AGREE, whole) and not find(OBJECT, whole):
        # Only a message that says nothing else: an allergy or a new time after "да" must not confirm the order.
        details = intent.model_dump(exclude_defaults=True).keys() - {"lang", "action"}
        orders = commands - {"checkout", "answer", "thanks", "greet"}
        # Only a governed destination is part of a dispatch command.
        words_to_check = re.sub(
            r"\b(?:отправ\w*|запуска\w*) (?:на кухн[юи]|в работ[уы])\b", lambda m: m[0].split()[0], whole
        )
        safe = all(
            w in YES_STRONG | YES_FILL
            or re.fullmatch(
                r"(?:"
                + AGREE
                + r")|цифр[аы]|сход(?:ятся|ится)|и|в|на|я|мы|вот|же|именно|точно|жд(?:у|ем)|прекрасно|солай|жаксы|жаса(?:ндар|ныз\w*)?|дайындай|бер(?:иниз(?:дер)?|индер)(?:ши)?|(?:заказ|тапсырыс)(?:ымыз)?(?:ды|ты)?|бастай|можете|уже|сол|бер|дал|тура|болсын|куте(?:мин|миз)|совпад(?:ает|ают)|норм(?:ально)?|гуд+|окей|ок[ие]й|класс(?:но)?|отличн[оа]|прекрасн[оа]|самовывоз(?:ом)?",
                w,
            )
            for w in re.findall(r"\w+", words_to_check)
        )
        safe = safe or bool(re.fullmatch(AGREE, short))
        if (
            safe
            and (not details or (details == {"fulfilment"} and intent.fulfilment == "pickup"))
            and not orders
            and len(said) <= 9
            and not re.search(r"\d|\?", whole)
        ):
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
            ]
        )
        intent.consent = all(
            w in YES_STRONG | YES_FILL | allowed
            or w in lex.NUMBERS
            or w.isdecimal()
            or lex.dish_word(w)
            or re.fullmatch(
                r"(?:сиыр|кой|жылкы|тауык)(?:дын|тын)?|ет(?:ти|инен)|дайында\w*|расимде\w*|келисемин|порци\w*|штук\w*",
                w,
            )
            for w in said
        )
    filled = intent.model_dump(exclude_defaults=True).keys() - {
        "lang",
        "action",
        "choice_words",
        "repaired_dish",
        "additive",
        "keep_only",
        "consent",
    }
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
    nothing_else = not commands - {"answer"} and not intent.model_dump(exclude_defaults=True, exclude={"lang"})
    if ctx.pending == ["confirm"] and nothing_else and agrees(short) and not objects(text):
        intent.yes_no = "yes"
        commands.add("answer")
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
    if "halal" in commands and (intent.people or intent.budget_kzt) and "?" not in text:
        commands.discard("halal")  # "no pork, four of us, 12 000" is an order with a wish
        commands.add("recommend")
        if "свинина" not in intent.exclude:
            intent.exclude.append("свинина")
    intent.action = next((action for action in priority if action in commands), "unknown")
    if intent.inquiry:
        if pure and intent.action in ("add", "recommend"):
            intent.action = "info"  # a question is not an order
        wish = intent.dish_query or intent.people or intent.cuisine or intent.budget_kzt or intent.restaurant
        if intent.inquiry == "how" and wish:
            intent.inquiry = None
        elif not wish and intent.action in ("unknown", "recommend", "greet", "add"):
            intent.action = "info"
    if find(r"детск\w* (?:обед|ужин|меню|набор)\w* на (?:двоих|троих|[2-9])", fold(text)):
        intent.kids_unclear = True
    if intent.action == "show_cart" and intent.time and intent.time.model_fields_set == {"asap"}:
        intent.time = None  # "сколько с меня сейчас" asks for the sum, not for a delivery now
    if ctx.has_cart and find(ASKS_PRICE, fold(text)):
        if more := ONE_MORE.search(fold(text)):
            intent.what_if = True
            if not intent.dish_query:
                intent.step = int(more[1]) if more[1].isdecimal() else lex.NUMBERS[more[1]]
                intent.action, intent.people, intent.quantity = "answer", None, None
            else:
                intent.action, intent.additive = "add", True
        elif intent.dish_query and find(r"сколько|почем", fold(text)):
            intent.what_if, intent.action, intent.additive = True, "add", True
        elif intent.fulfilment:
            intent.what_if = True
    if intent.step:
        intent.people = intent.quantity = None
    if len(intent.places) > 1 and intent.dish_query:
        queries = [intent.dish_query, *(wish.query for wish in intent.also)]
        intent.wish_places = places_of(fold(text), queries)
    if intent.action == "info" and intent.budget_kzt and intent.people and not intent.inquiry:
        intent.action = "recommend"  # "is there food for two for 650?" asks for an offer, not for opening hours
    if ctx.has_cart:
        asked_only(text, intent)
    if ctx.has_cart and not accepted and intent.action == "remove" and intent.dish_query:
        left_in(fold(text), intent)
    named = not intent.dish_query or real_dish(intent.dish_query)
    confident = named and intent.action != "unknown" and (bool(intent.address) or count <= 6 or unknown * 2 <= count)
    return Parsed(intent=intent, confident=confident)
