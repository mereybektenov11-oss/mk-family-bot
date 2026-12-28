"""A friendly opening that fits the guest's mood.

Plain words give the mood at once. For a vague message the model names it, one word from `MOODS`. The openings are
written here, so whatever the model answers, they cannot carry a price, a promise or a claim about allergens.
"""

from __future__ import annotations

import re
import zlib
from typing import Protocol

from app.domain import NoteCode, Reply, SessionState

EMOJI = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u23F0]")
KINDS = ("greeting", "question", "proposal", "fallback", "refusal")
# Notes that sit well next to a cheerful opening. Any other note is serious.
NEUTRAL: set[NoteCode] = {
    "spicy_dish",
    "spicy_warning",
    "serves_estimated",
    "budget_total",
    "same_text_operator",
}
# mood -> what it means for the model, Russian openings, Kazakh openings
MOODS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "hello": (
        "only greets",
        ("Привет-привет! 👋", "Здравствуйте! 👋 Как хорошо, что вы написали.", "Добро пожаловать! 🤗"),
        ("Сәлеметсіз бе! 👋", "Сәлем! 🤗 Жазғаныңызға қуаныштымын."),
    ),
    "how_are_you": (
        "asks how the bot is doing",
        ("Всё отлично, спасибо, что спросили! 😄", "Настроение аппетитное, спасибо! 😄"),
        ("Бәрі тамаша, сұрағаныңызға рахмет! 😄", "Көңіл күйім жақсы, рахмет! 😄"),
    ),
    "tired": (
        "is tired, had a hard day",
        ("Понимаю, день был непростой 🤗", "Выдыхайте, дальше я помогу 🤗", "После такого дня вкусный ужин кстати 🤗"),
        ("Түсінемін, күн ауыр болған екен 🤗", "Демалыңыз, қалғанына көмектесемін 🤗"),
    ),
    "hungry": (
        "is very hungry",
        ("Голод дело серьёзное, давайте выручать! 😋", "Спасаем от голода! 😋", "Понял, медлить нельзя! 😋"),
        ("Түсінемін, аштық оңай емес! 😋", "Қазір бірге таңдаймыз! 😋"),
    ),
    "celebration": (
        "birthday, holiday, another celebration",
        ("Поздравляю с праздником! 🎉", "Ого, есть что отметить! 🎉", "Праздник заслуживает вкусного стола! 🎉"),
        ("Мерекеңіз құтты болсын! 🎉", "Құттықтаймын! 🎉"),
    ),
    "date": (
        "a date or a romantic evening",
        ("Вечер вдвоём, звучит здорово! 🥰", "Как романтично! 🥰"),
        ("Екеуіңізге тамаша кеш тілеймін! 🥰",),
    ),
    "family": (
        "eats with family or children",
        ("Собраться семьёй всегда приятно! 🏡", "Семейный стол, люблю такое! 🏡"),
        ("Отбасымен бас қосу қандай жақсы! 🏡",),
    ),
    "friends": (
        "eats with friends, a match, a party",
        ("Отличная компания собирается! 🙌", "С друзьями всегда вкуснее! 🙌"),
        ("Достармен бірге тіпті дәмді! 🙌",),
    ),
    "work": (
        "food at work, office, colleagues",
        ("Команду нужно накормить как следует! 💪", "Обед с коллегами, хорошее дело! 💪"),
        ("Ұжыммен түскі ас, жақсы ой! 💪",),
    ),
    "sport": (
        "after a workout",
        ("После тренировки самое время подкрепиться! 💪", "Уважаю, спорт это сила! 💪"),
        ("Жаттығудан кейін күш жинау керек! 💪",),
    ),
    "cold": (
        "is cold, bad weather",
        ("В такую погоду хочется уюта ☕", "Давайте согреваться! ☕"),
        ("Мұндай ауа райында жылыну керек! ☕",),
    ),
    "sad": (
        "is sad, upset or unwell",
        ("Мне жаль, что день такой 🫂", "Обнимаю, пусть станет полегче 🫂"),
        ("Көңіліңіз көтерілсін 🫂",),
    ),
    "undecided": (
        "does not know what to choose",
        ("Не знаете, что выбрать? Разберёмся вместе 😉", "Сейчас вместе придумаем 😉"),
        ("Бірге таңдайық 😉",),
    ),
    "joke": (
        "jokes or plays around",
        ("Ха, хорошо сказано! 😂", "Шутку оценил! 😂"),
        ("Әзіліңіз жақсы екен! 😂",),
    ),
    "praise": (
        "praises or thanks",
        ("Спасибо, мне очень приятно! 🥹", "Как приятно это читать! 🥹"),
        ("Рахмет, өте қуаныштымын! 🥹",),
    ),
    "angry": (
        "is angry or irritated",
        ("Понимаю вас, давайте исправляться 🙏", "Простите за неудобства 🙏"),
        ("Түсінемін, кешіріңіз 🙏",),
    ),
}


# The first match wins, so feelings stand before occasions. Work without the model, its quota and its delay.
WORDS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (mood, re.compile(rf"\b(?:{words})", re.I))
    for mood, words in (
        (
            "how_are_you",
            r"как (?:твои |ваши |у (?:тебя|вас) )?дела\b|как (?:ты|вы|жизнь|настроение|поживае\w*)\s*(?:сегодня\s*)?"
            r"(?:[?!.,)]|$)|қалайсы[зң]\w*|қал\w* қалай",
        ),
        ("sad", r"грустн|тоскл|печальн|плохое настроение|плохой день|көңілсіз|мұңды"),
        ("tired", r"устал|замучил|вымотал|тяж[её]лый день|без сил|шарша"),
        ("cold", r"зам[её]рз|мёрзн|мерзн|(?:мне|нам|очень|улице|сегодня) холодно|тоңып|тоңды|күн суық"),
        (
            "hungry",
            r"голод|проголод|умираю.{0,12}есть|хочу есть|есть хочу|хочется есть|қарн\w* аш|қарным аш|ашықты|аштан",
        ),
        (
            "celebration",
            r"день рождени|дня рождени|юбиле|годовщин|праздн|отмечаем|отмечать|туған күн|мереке|тойла|тойға",
        ),
        ("date", r"свидани|романтик|романтич|с девушкой|с парнем|с любим(?:ым|ой)\s*(?:[,.!?]|$|человек)"),
        ("sport", r"тренировк|после зала|спортзал|жаттығу"),
        ("work", r"офис\w*\b(?!\s*№?\s*\d)|коллег|на работ|корпоратив|әріптес|жұмыста"),
        ("family", r"семь[её]й|семья|с детьми|с ребёнком|с ребенком|с родител|отбасы|балалар"),
        ("friends", r"друз|с подруг|компани\w*+(?! (?-i:[A-ZА-Я]))|под футбол|под матч|вечеринк|достар"),
        ("undecided", r"не знаю,? (?:что|чего)|не могу выбрать|посовету|білмеймін|кеңес"),
    )
)


# Grief, illness, quarrels and complaints: a cheerful opening would hurt, whatever else the guest says.
GRIM = re.compile(
    r"\b(?:смерт|умер(?!ен)|погиб|похорон|помин(?:к|ал)|траур|соболезн|больниц|болеет|заболел|болезн|отрав|тошн|авари|"
    r"поссор|расстал|развод|разв[её]л|уволил|испорти|испорч|ужас|отвратит|кошмар|жалоб|верните|обман|волос|таракан|"
    r"қайтыс|жерле|асы?на\b|ауруха|ауырып|уланып|уландым|ажырас|шағым|жаман)",
    re.I,
)
DENIED = re.compile(r"\bне (?:\w+ )?$", re.I)
DENIED_AFTER = re.compile(r"\w*(?: \w+)? (?:емес|жоқ)", re.I)


def spoken(text: str) -> str | None:
    """The mood that the guest names in plain words, unless the guest denies it."""
    for mood, words in WORDS:
        found = words.search(text)
        if found and not DENIED.search(text[: found.start()]) and not DENIED_AFTER.match(text, found.end()):
            return mood
    return None


class MoodReader(Protocol):
    async def mood(self, text: str) -> str:
        """A key of `MOODS` or anything else for "no particular mood". Raises on any failure."""
        ...


def suitable(reply: Reply, text: str, state: SessionState) -> bool:
    return (
        (reply.kind in KINDS or bool(reply.data.get("howareyou") or reply.data.get("praise")))
        and (reply.kind != "refusal" or bool(reply.data.get("off_topic")))
        and {note.code for note in reply.notes} <= NEUTRAL
        and not (state.slots.allergies or state.slots.exclude or state.slots.vegetarian)
        and not state.cart  # during an order a guest may name a street without a house number
        and any(ch.isalpha() for ch in text)
        and not GRIM.search(text)
    )


NUMBER = (
    r"(?:один|два|три|четыре|пять|шесть|семь|восемь|девять|десять|\w+надцать|двадцать|тридцать|сорок|\w+десят|сто|"
    r"бір|екі|үш|төрт|бес|алты|жеті|сегіз|тоғыз|он|жиырма|отыз|қырық|елу|жүз)"
)
PERSONAL = re.compile(
    rf"@|№|\+\d|[a-z]\w*[._]\w|\b(?:зовут|звать|имя|деген|ник|телеграм\w*|telegram|инстаграм\w*|instagram|угол|точка|фамилия|живу|живём|живем|тұрамын|тұрамыз|атым|есімім|адрес\w*|мекенжай\w*|номер\w*|телефон\w*"
    rf"|ул|улиц\w*|мкр|микрорайон\w*|проспект\w*|дом\w{{0,2}}|кв|квартир\w*|подъезд\w*|көше\w*|үй\w*|пәтер\w*)\b"
    rf"|\b[^\W\d_]\d|\b[^\W\d_]{{3,}}\s*[,-]?\s*\d|\b[^\W\d_]{{3,}}\s+{NUMBER}\b",
    re.I,
)
PROPER = re.compile(r"(?<![.!?])\s+[A-ZА-ЯЁӘҒҚҢӨҰҮҺІ]\w+")  # a capital inside a sentence: a name or a street
COUNTED = re.compile(r"\b(?:нас|будет|бюджет|максимум|примерно|около|біз)\s+\d[\d\s]*", re.I)


def personal(text: str) -> bool:
    """Looks like an address, a name or a contact. Stricter than `nlu.personal`: a mood is not worth a leak."""
    counted = COUNTED.sub(" ", text)
    return sum(ch.isdigit() for ch in text) >= 7 or bool(PERSONAL.search(counted) or PROPER.search(text))


def opening(mood: str, reply: Reply) -> str | None:
    if mood not in MOODS:
        return None
    _, ru, kk = MOODS[mood]
    options = kk if reply.lang == "kk" else ru
    return options[zlib.crc32(f"{reply.data.get('now')} {mood}".encode()) % len(options)]
