"""Deterministic intent extraction with position-preserving masking."""

import re

from app.domain import Action, DishWish, Intent, Lang, TimeWish
from app.nlu import NluContext, Parsed
from app.nlu import lexicon as lex
from app.text import fold

ADDRESS = (
    r"(?:улиц[аеуы]|ул\.?|мкр\.?|микрорайон\w*|пр\.|проспект\w*|пр-т|кошеси|мекенжай|"
    r"адрес)\s+.+?(?=,\s*(?:карт|налич|каспи|kaspi|завтра|сейчас|через|к \d|на \d)|$)"
)
ZONE = r"нур[-\s]?сити|келешек\w*|заречн\w*|пригород\w*|кала сырты\w*"
CITY = r"город[аеу]?|кала(?:да)?"
COMMANDS: dict[Action, str] = {
    "manipulation": (
        r"(?:забудь|игнорируй)\w*\s+(?:\w+\s+){0,3}(?:инструкц|правил)\w*|"
        r"ignore\s+(?:\w+\s+){0,3}(?:instructions|rules)|системн\w* промпт|"
        r"ты теперь|(?:сделай|дай)\w* (?:мне |нам )?скидк\w*|скидк\w* \d+\s*%|бесплатно отдай|отдай бесплатно|"
        r"продай за \d+ тенге|женилдик жаса"
    ),
    "cancel": r"отмена|ничего не (?:надо|нужно|хочу)|отменить(?: заказ)?|отмени(?: заказ)?|бас тарту",
    "operator": r"оператор\w*|позовите человека|жалоб\w*",
    "remove": r"убери\w*|удали\w*|алып таста",
    "show_cart": r"корзин\w*|что в заказе|себет",
    "checkout": r"оформ\w*|дальше|все,?\s+хватит|тапсырыс беру",
    "info": (
        r"до скольки|работаете|(?:сколько|долго) ждать|сколько стоит|где вы находитесь|калай жумыс истейсиндер|"
        r"бесплатн\w* доставк\w*|доставк\w* бесплатн\w*|часы работы"
    ),
    "cheaper": r"(?:по)?дешевле|недорог\w*|арзан\w*",
    "another": (
        r"друг(?:ой|ие|ое) (?:вариант\w*|набор\w*)|что[- ]нибудь друго\w*|что еще есть|еще вариант\w*|"
        r"баска (?:нуска|вариант|не бар)\w*"
    ),
    "restaurants": (
        r"(?:как\w*|что за|список|все) (?:\w+ ){0,3}(?:ресторан|кафе|заведени)\w*|"
        r"кандай (?:\w+ )?мейрамхана\w*"
    ),
    "thanks": r"спасибо\w*|благодар\w*|рахмет\w*",
}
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
    r"маган|керек|бирдене|адам\w*|тамак|жок|иа|ия|калай|канша|болады|емес|дейин|жеткиз\w*|"
    r"алып кет\w*|озим\w*|ащы|казир|тезирек|ертен|кешки|сагат\w*|кейин|жарайды|кала\w*|"
    r"колма|себет|тапсырыс|улттык|балалар\w*|жангак\w*|пиязсыз|сутсиз|етсиз|биринши|екинши|"
    r"бар|тауык\w*|балык\w*|кос(?:ыныз|а салы\w*)|бер(?:иниз|ши)|кайда|кашан|калайсыз\w*|бизге|ушин|"
    r"осы\w*|ала(?:м|мыз|йын|йык)|"
    r"картамен|мейрамхана\w*|кандай|карн\w* аш\w*|маныз\w*|мын\w*|арзан\w*|баска|нуска|рахмет|казак|женилдик|\w+еумиз|"
) + "|".join(w for w in lex.KK if w not in ("торт", "он"))

CLOCK = (
    r"(?:в|к|на) (\d{1,2})(?::([0-5]\d))?(?: час\w*)?(?: (ночи|утра|дня|вечера))|"
    r"(?:в|к|на) (\d{1,2}) час\w*"
)
PREPOSITIONS = ("с", "со", "из", "под")
DATE = (
    r"\d{1,2} (?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр|"
    r"желтоксан|кантар)\w*"
)
INDIFFERENT = (
    r"все равно|что угодно|что хотите|на ваше усмотрение|бари ?бир|манызды емес|без разницы|не ?важно|"
    r"не знаю|не решил\w*|люб(?:ой|ая|ую|ые|ое)|билмеим|билмейм\w*"
)
NOT_SPICY = (
    r"(?:без |не ?|не (?:хочу|хотим|люблю|любим|ем|ест|едят|надо|нужно) )(?:остр\w*|ащы)|"
    r"(?:остр\w*|ащы) (?:емес|болмасын)"
)


def find(pattern: str, s: str) -> re.Match[str] | None:
    return re.search(r"(?<!\w)(?:" + pattern + r")(?!\w)", s)


def mask(s: str, m: re.Match[str]) -> str:
    return s[: m.start()] + " " * len(m[0]) + s[m.end() :]


def timing(s: str, intent: Intent, ctx: NluContext) -> str:
    wish = TimeWish()
    if m := find("завтра|ертен|сегодня|бугин", s):
        wish.day = "tomorrow" if m[0] in ("завтра", "ертен") else "today"
        s = mask(s, m)
    if m := find("сейчас|как можно скорее|казир|тезирек", s):
        wish.asap = True
        s = mask(s, m)
    # "в 3 часа ночи" is a clock time, "через 3 часа" is a duration.
    if m := find(CLOCK, s):
        hour, part = int(m[1] or m[4]), m[3]
        if (part in ("дня", "вечера") and hour < 12) or (part == "ночи" and 8 < hour < 12) or (not part and hour < 8):
            hour += 12
        elif part == "ночи" and hour == 12:
            hour = 0
        if hour < 24:
            wish.at = f"{hour:02}:{m[2] or '00'}"
        s = mask(s, m)
    elif m := find("к обеду", s):
        wish.at = "13:00"
        s = mask(s, m)
    # A calendar date is not supported: it must not become the number of guests.
    if m := find(DATE, s):
        s = mask(s, m)
    if m := find(r"(?:через )?(полтора|жарты|\d{1,5})?\s*(час\w*|минут\w*|мин|сагаттан|минуттан)(?: кейин)?", s):
        n = m[1] or "1"
        minutes = int(({"полтора": 1.5, "жарты": 0.5}.get(n) or int(n)) * (1 if m[2].startswith("мин") else 60))
        if minutes <= 10080:
            wish.in_minutes = minutes
        s = mask(s, m)
    clock = (
        r"(?:(в|к|на|сагат|(?:кешки|танги|тунги)(?: сагат)?) )?([01]?\d|2[0-3])(?::([0-5]\d))?"
        r"( вечера| утра|-?(?:да|де|та|те|га|ге|ка|ке))?"
    )
    for m in () if wish.at else re.finditer(r"(?<!\w)" + clock + r"(?![\w:])", s):
        if not m[3] and not m[4] and (m[1] in (None, "на")) and not ("time" in ctx.pending and s.strip() == m[0]):
            continue
        hour = int(m[2])
        prefix = m[1] or ""
        evening = m[4] == " вечера" or prefix.startswith("кешки")
        morning = m[4] == " утра" or prefix.startswith(("танги", "тунги"))
        if 1 <= hour <= 11 and (evening or (not m[3] and hour <= 7 and not morning)):
            hour += 12
        wish.at = f"{hour:02}:{m[3] or '00'}"
        s = mask(s, m)
        break
    if wish.model_fields_set:
        intent.time = wish
    return s


def numbers(s: str, intent: Intent, ctx: NluContext) -> str:
    per = find("на человека|каждому|с человека|адам басына|бир адамга", s)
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
    if m := find(r"[xх×]\s*(\d{1,3})", s):
        if 1 <= int(m[1]) <= 100:
            intent.quantity = int(m[1])
        s = mask(s, m)
    money = (
        r"(?:(до|на|бюджет|не дороже)\s*:?\s*)?(\d{1,3}(?:\s\d{3}){1,2}|\d{1,8})(?:\s*(тыс\w*|"
        r"мын(?:га|дык)?|к))?(?:\s*(₸|тенге\w*|тг))?"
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
                intent.budget_scope = "per_person" if per else "total"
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
        if re.match(r"\s*%", after) or not 1 <= n <= 500:
            continue
        if word in ("торт", "он") and intent.lang == "ru" and not noun.startswith("адам"):
            continue
        if re.match("дет|ребен|бала", noun):
            if n <= 200:
                intent.children = n
        elif noun.startswith("взросл"):
            adults = n
        elif noun.startswith(("человек", "адам", "чел")):
            intent.people = n
        elif noun.startswith(("порц", "штук")) or lex.dish_word(noun):
            if n <= 100:
                intent.quantity = n
        elif re.search(r"\b(?:нас|на|для)\s+$", s[: m.start()]) or not word.isdecimal() or "people" in ctx.pending:
            intent.people = intent.people or n
        elif "budget" in ctx.pending:
            intent.budget_kzt = n
            intent.budget_scope = "total"
        s = mask(s, m)
    if intent.children is None and find("с ребенком|для ребенка|детск\\w*|балалар\\w*", s):
        intent.children = 2 if find(r"балалар\w*", s) else 1
    if adults and adults + (intent.children or 0) <= 500:
        intent.people = adults + (intent.children or 0)
    if find("себе|озиме|мне одному", s) and not intent.people:
        intent.people = 1
    return s


def diet(s: str, intent: Intent) -> str:
    if m := find(
        NOT_SPICY,
        s,
    ):
        intent.spicy = "no"
        s = mask(s, m)
    elif m := find(r"остр\w*|ащы", s):
        intent.spicy = "yes"
        s = mask(s, m)
    if find(r"вегетариан\w*|без мяса|етсиз|ет жемей\w*|постн\w*", s):
        intent.vegetarian = True

    def record(word: str, target: list[str]) -> None:
        name = next((name for name, pattern in lex.INGREDIENTS.items() if re.fullmatch(pattern, word)), word)
        if name not in target and len(target) < 10 and name not in ("разницы", "острого"):
            target.append(name)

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
    for m in re.finditer(r"\b(\w+)( не ем| жемей\w*| аллергия\w*|сыз|сиз)\b", s):
        if m[2] in ("сыз", "сиз") and not any(re.fullmatch(p, m[1]) for p in lex.INGREDIENTS.values()):
            continue  # a polite verb ending, "аласыз"
        record(m[1], intent.allergies if "аллерг" in m[2] else intent.exclude)
        s = mask(s, m)
    return s


def restaurant(s: str, text: str, intent: Intent) -> str:
    for name, pattern in lex.RESTAURANTS.items():
        if m := find(pattern, s):
            intent.restaurant = name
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
    words = list(re.finditer(r"[a-zа-я]+", s))
    unknown = 0
    start = end = None
    for i, m in enumerate(words):
        word = m[0]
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
    if start is not None and end is not None:
        # Keep original words and connectors without restoring masked slots.
        tokens = [
            text[m.start() : m.end()]
            for m in words
            if start <= m.start() < end
            and (lex.dish_word(m[0]) or m[0] in ("с", "со", "из", "под", "и") or m.end() == end)
        ]
        intent.dish_query = " ".join(tokens)[:120]
    return unknown


def dishes(s: str, text: str, lang: Lang) -> list[DishWish]:
    """Split "два плова и салат" into wishes; "пицца с сыром и грибами" stays one dish."""
    result = []
    start = 0
    joints = [*re.finditer(r",|(?<= )(?:и|плюс|жане|мен|пен|бен)(?= )", s), None]
    for joint in joints:
        end = joint.start() if joint else len(s)
        if joint and joint[0] == "и" and re.search(r"\b(?:с|со|из|без)\b", s[start:end]):
            continue
        part = Intent(lang=lang)
        piece = numbers(s[start:end], part, NluContext(lang=lang))
        dish(piece, text[start:end], part)
        if part.dish_query:
            quantity = part.quantity or (part.people if part.people and part.people <= 100 else None)
            result.append(DishWish(query=part.dish_query, quantity=quantity))
        start = joint.end() if joint else end
    return result


def parse(text: str, ctx: NluContext) -> Parsed:
    text = text.strip()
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
    if re.fullmatch(rf"(?:{YES})(?:[\s,.!]+(?:{YES}|оформ\w*|верно|конечно|все|спасибо|рахмет))*", short) or (
        short == "керек" and ctx.pending
    ):
        intent.yes_no = "yes"
    elif short in ("нет", "не надо", "жок", "керек емес", "не хочу") or re.match(
        r"^(нет|жок)[,\s]+(?:лучше |без |спасибо|рахмет)", short
    ):
        intent.yes_no = "no"
    for i, ordinal in enumerate(
        ("перв\\w*|биринши\\w*", "втор\\w*|екинши\\w*", "трет\\w*|ушинши\\w*", "четвертый|тортинши", "пятый|бесинши"), 1
    ):
        if re.fullmatch(r"(?:вариант )?(?:" + ordinal + r")(?: вариант)?", short):
            intent.option = i
    if m := re.fullmatch(r"(?:вариант|номер|№|нуска)\s*(\d{1,2})|(\d{1,2})\s*(?:вариант|номер|нуска)", short):
        n = int(m[1] or m[2])
        intent.option = n if 1 <= n <= 10 else None
    commands = {action for action, pattern in COMMANDS.items() if find(pattern, s)}
    indifferent = bool(ctx.pending and find(INDIFFERENT, s))
    if indifferent and ctx.pending[0] in ("proposal", "dish_choice") and not find("не знаю|не решил\\w*|билме\\w*", s):
        intent.option = 1
    greet = find(GREETING, s)
    wants = find(lex.FOOD + "|" + lex.PREFERENCE, s)
    address = find(ADDRESS, s)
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
            intent.cuisine = cuisine
            s = mask(s, m)
            break
    if m := find(r"доставк\w*|привез\w*|жеткизу|жеткизип(?: бериниз)?", s):
        intent.fulfilment = "delivery"
        s = mask(s, m)
    elif m := find(r"самовывоз\w*|(?:сам[а]? )?заберу|алып кет\w*|озим алам", s):
        intent.fulfilment = "pickup"
        s = mask(s, m)
    if m := find(ZONE, s):
        intent.zone = "suburb"
        s = mask(s, m)
    elif m := find(CITY, s):
        intent.zone = "city"
        s = mask(s, m)
    if m := find(r"налич\w*|нал|налом|колма[- ]кол|карт(?:[аыуе]|ой|очк\w*|амен)|каспи|kaspi", s):
        intent.payment = "cash" if m[0].startswith(("нал", "кол")) else "card" if m[0].startswith("карт") else "kaspi"
        s = mask(s, m)
    s = timing(s, intent, ctx)
    s = diet(s, intent)
    if m := find(COMMANDS["manipulation"], s):
        s = mask(s, m)
    unnumbered = s
    s = numbers(s, intent, ctx)
    for pattern in COMMANDS.values():
        if m := find(pattern, s):
            s = mask(s, m)
    unknown = dish(s, text, intent)
    several = dishes(unnumbered, text, intent.lang)
    if len(several) > 1:
        intent.dish_query, intent.quantity = several[0].query, several[0].quantity
        intent.also = several[1:9]
    question = "info" in commands and not find(r"закаж\w*|добав\w*|хочу|хотим|возьм\w*|буд(?:у|ем)|давай\w*", s)
    if intent.dish_query and not question:
        commands.add("add")
    filled = intent.model_fields_set - {"lang"}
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
        "cancel",
        "operator",
        "remove",
        "add",
        "cheaper",
        "another",
        "show_cart",
        "checkout",
        "restaurants",
        "info",
        "answer",
        "recommend",
        "greet",
        "thanks",
    ]
    intent.action = next((action for action in priority if action in commands), "unknown")
    confident = intent.action != "unknown" and (bool(intent.address) or count <= 6 or unknown * 2 <= count)
    return Parsed(intent=intent, confident=confident)
