"""Bilingual chat copy, derived solely from a structured reply."""

from __future__ import annotations

import re
import zlib
from collections.abc import Iterable
from datetime import datetime

from app.domain import UNNAMED, Note, ProposedSet, Reply, ReplyLine, SlotInfo

MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября"]
MONTHS_RU += ["ноября", "декабря"]
MONTHS_KK = ["қаңтар", "ақпан", "наурыз", "сәуір", "мамыр", "маусым", "шілде", "тамыз", "қыркүйек", "қазан"]
MONTHS_KK += ["қараша", "желтоқсан"]
PEOPLE_RU = {1: "одного", 2: "двоих", 3: "троих", 4: "четверых", 5: "пятерых"}
CUISINES_KK = [
    "түрік фастфуды",
    "паназиялық тағамдар",
    "халал фастфуд",
    "түрік және еуропа тағамдары, наубайхана",
    "шығыс тағамдары",
    "шығыс және азия тағамдары",
    "қазақтың ұлттық тағамдары",
    "еуропа тағамдары мен кофе",
]
# Russian and Kazakh wordings of one question. Each says the same, so any of them may be asked.
QUESTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "people": (
        (
            "Сколько вас будет? 👥",
            "На сколько человек собираем? 👥",
            "На скольких накрываем? 👥",
            "Сколько человек будет за столом? 👥",
        ),
        ("Неше адам боласыздар? 👥", "Неше адамға дайындайық? 👥", "Дастарқан басында неше адам? 👥"),
    ),
    "spicy": (
        ("Острое подойдёт? 🌶️", "Острое вам можно? 🌶️", "Как относитесь к острому? 🌶️", "Можно что-то с перчинкой? 🌶️"),
        (
            "Ащы тағам жарай ма? 🌶️",
            "Ащыны жақсы көресіз бе? 🌶️",
        ),
    ),
    "budget": (
        (
            "На какую сумму рассчитываете? 💰",
            "В какую сумму хотите уложиться? 💰",
            "Какой бюджет берём? 💰",
            "До какой суммы смотрим? 💰",
        ),
        (
            "Қанша теңгеге дейін қарайық? 💰",
            "Бюджетіңіз қандай? 💰",
        ),
    ),
    "cuisine": (
        (
            "Какую кухню хочется? 🍽️",
            "Что по настроению: казахское, азиатское, турецкое? 🍽️",
            "К какой кухне тянет сегодня? 🍽️",
        ),
        (
            "Қандай тағам қалайсыз: қазақша, азиялық, түрікше? 🍽️",
            "Бүгін қай асханаға көңіліңіз ауады? 🍽️",
        ),
    ),
    "fulfilment": (
        ("Доставка или самовывоз? 🛵", "Как удобнее: доставка или самовывоз? 🛵", "Привезти вам или сами заберёте? 🛵"),
        (
            "Жеткізіп берейік пе, әлде өзіңіз алып кетесіз бе? 🛵",
            "Жеткізу ме, әлде өзіңіз келесіз бе? 🛵",
        ),
    ),
    "zone": (
        ("Доставка в город или в пригород (Нур-Сити, Келешек, Заречный)? 📍",),
        ("Қалаға жеткізейік пе, әлде қала сыртына ма (Нур-Сити, Келешек, Заречный)? 📍",),
    ),
    "address": (
        ("По какому адресу привезти? 📍", "Куда везём, какой адрес? 📍", "Подскажете адрес, куда привезти? 📍"),
        (
            "Қай мекенжайға жеткізейік? 📍",
            "Мекенжайыңызды жазып жібересіз бе? 📍",
        ),
    ),
    "time": (
        ("К какому времени приготовить? ⏰", "К которому часу готовим? ⏰", "Когда вам удобно получить заказ? ⏰"),
        (
            "Сағат нешеге дайындайық? ⏰",
            "Тапсырыс қай уақытқа керек? ⏰",
        ),
    ),
    "payment": (
        ("Как оплатите: наличными, картой или через Kaspi? 💳",),
        ("Қалай төлейсіз: қолма-қол, картамен әлде Kaspi арқылы ма? 💳",),
    ),
    "proposal": (
        (
            "Какой вариант вам больше нравится? 😊",
            "Какой вариант берём? 😊",
            "На каком варианте остановимся? 😊",
            "Что вам приглянулось? 😊",
        ),
        (
            "Қай нұсқаны таңдайсыз? 😊",
            "Қайсысы көңіліңізден шықты? 😊",
        ),
    ),
    "dish_choice": (
        ("Что из этого добавить? 😋", "Что выбираете? 😋", "Что кладём в заказ? 😋"),
        (
            "Қайсысын қосайын? 😋",
            "Қайсысын таңдайсыз? 😋",
        ),
    ),
    "confirm": (
        ("Всё верно, подтверждаете? ✅", "Всё так, подтверждаете заказ? ✅"),
        ("Бәрі дұрыс па, растайсыз ба? ✅",),
    ),
    "upsell": (("Добавить? 😋", "Добавим к заказу? 😋", "Возьмём ещё это? 😋"), ("Қосайын ба? 😋",)),
    "switch_restaurant": (
        ("Убрать прежние блюда и оставить это? 🔄",),
        ("Бұрынғы тағамдарды алып тастап, осыны қалдырайын ба? 🔄",),
    ),
}
EXAMPLES = {
    "people": ("Например: «нас трое».", "Мысалы: «үш адамға»."),
    "spicy": ("Например: «не острое».", "Мысалы: «ащы емес»."),
    "budget": ("Например: «до 10 тысяч».", "Мысалы: «10 мыңға дейін»."),
    "cuisine": ("Например: «азиатскую» или «всё равно».", "Мысалы: «қазақша» немесе «бәрібір»."),
    "address": ("Например: «Абая 10, кв. 5».", "Мысалы: «Абай 10, 5-пәтер»."),
    "time": ("Например: «к 19:00» или «как можно скорее».", "Мысалы: «19:00-ге» немесе «тезірек»."),
    "proposal": ("Напишите номер или что изменить.", "Нөмірін немесе нені өзгерту керегін жазыңыз."),
    "dish_choice": ("Напишите номер или название.", "Нөмірін немесе атауын жазыңыз."),
}
GROUPS = {
    "main": ("основные блюда", "негізгі тағам"),
    "set": ("наборы", "жиынтық"),
    "breakfast": ("завтраки", "таңғы ас"),
    "kids": ("детские блюда", "балалар тағамы"),
    "salad": ("салаты", "салат"),
    "side": ("гарниры", "гарнир"),
    "drink": ("напитки", "сусын"),
}


def _money(n: int) -> str:
    return f"{n:,} ₸".replace(",", "\u00a0").replace(" ", "\u00a0")


def _name(name: str) -> str:
    """Some menus shout: "САЛАТ СО СТРАЧАТЕЛЛОЙ" reads better as "Салат со страчателлой"."""
    return name.capitalize() if len(name) > 4 and name.isupper() else name


def _bold(text: str) -> str:
    """WhatsApp marks, the web chat understands the same ones."""
    return "*" + text.replace("*", "") + "*"


def _plain(text: str) -> str:
    """Guest words without our marks and without a fake price."""
    return text.replace("₸", "").replace("*", "").replace("_", " ")


def _quoted(names: Iterable[str]) -> str:
    return ", ".join(name if "«" in name else f"«{name}»" for name in dict.fromkeys(map(_name, names)))


def tidy_portion(portion: str) -> str:
    text = re.sub(r"(\d)\s*(?:грамм|гр|г)\b\.?", "\\1\u00a0г", portion)
    text = re.sub(r"(\d)\s*мл\b\.?", "\\1\u00a0мл", text)
    return re.sub(r"(\d)\s*(?:литр\w*|л)\b\.?", "\\1\u00a0л", text)


def _dish(line: ReplyLine, always_qty: bool = True) -> str:
    qty = f"{line.qty} × " if always_qty or line.qty > 1 else ""
    portion = f", {tidy_portion(line.portion)}" if line.portion else ""
    return f"{qty}{_bold(_name(line.name))}{portion}"


def _suffix(minute: int) -> str:
    """Kazakh locative after a clock time, as it is read aloud."""
    if not minute:
        return "де"  # 10:00 is read "он нөл-нөл"
    n = minute
    if n % 10 == 0:
        return {10: "да", 20: "да", 30: "да", 40: "та", 50: "де"}.get(n, "де")
    return {3: "те", 4: "те", 5: "те", 6: "да", 9: "да"}.get(n % 10, "де")


def _people(n: int | None) -> str:
    return PEOPLE_RU.get(n or 0) or f"{n} человек"


def _date(slot: SlotInfo, now: str | None, kk: bool) -> str:
    t = slot.at
    days = (t.date() - datetime.fromisoformat(now).date()).days if now else 0
    day = "бүгін" if kk else "сегодня"
    if days:
        prefix = ("ертең, " if kk else "завтра, ") if days == 1 else ""
        day = f"{prefix}{t.day} {(MONTHS_KK if kk else MONTHS_RU)[t.month - 1]},"
    return f"{day} сағат {t:%H:%M}-{_suffix(t.minute)}" if kk else f"{day} в {t:%H:%M}"


def _lines(lines: list[ReplyLine], total: int | None, kk: bool, group: bool) -> list[str]:
    out = [f"{_dish(line)}: {_bold(_money(line.amount))}" for line in lines]
    if group:
        counts = {k: sum(line.qty for line in lines if line.group == k) for k in GROUPS}
        if sum(1 for n in counts.values() if n) > 1:
            text = ", ".join(f"{GROUPS[k][kk]} {n}" for k, n in counts.items() if n)
            out.append(("Барлығы: " if kk else "Всего порций: ") + text)
    if total is not None and len(lines) != 1:
        out.append(("*Жалпы сома: " if kk else "*Итого: ") + _money(total) + "*")
    return out


class _Text:
    def __init__(self, reply: Reply) -> None:
        self.r = reply
        self.d = reply.data
        self.kk = reply.lang == "kk"
        self.blocks: list[str] = []
        dishes = [*reply.lines, *reply.upsell, *(line for o in reply.options for line in o.lines)]
        self.names = {line.item_id: line.name for line in dishes}
        self.cuisines: dict[str, str] = dict(self.d.get("cuisines", {}))
        if self.kk:
            self.cuisines = dict(zip(self.cuisines, CUISINES_KK, strict=False))
        self.codes = {n.code for n in reply.notes}
        self.lead: str = self.d.get("lead") or ""  # chosen in `voice` by the guest's mood

    def tr(self, ru: str, kk: str) -> str:
        return kk if self.kk else ru

    def pick(self, ru: tuple[str, ...], kk: tuple[str, ...]) -> str:
        """One of equal wordings. The same reply always gives the same text: it is rendered twice for an order."""
        options = kk if self.kk else ru
        return options[zlib.crc32(f"{self.d.get('now')} {self.r.kind} {ru[0]}".encode()) % len(options)]

    def block(self, *lines: str) -> None:
        text = "\n".join(line for line in lines if line)
        if text and text not in self.blocks:
            self.blocks.append(text)

    def notes(self, code: str) -> list[Note]:
        return [n for n in self.r.notes if n.code == code]

    def items(self, notes: list[Note]) -> str:
        return _quoted(self.names.get(n.item_id or "", self.tr("Блюдо", "Тағам")) for n in notes)

    # --- parts ---------------------------------------------------------------------------------

    def wish(self) -> str:
        """What the bot understood: "на двоих, не острое, до 7 000 ₸ на весь заказ"."""
        d, tr = self.d, self.tr
        parts = []
        if n := d.get("people"):
            who = PEOPLE_RU.get(n) or f"{n} человек"
            parts.append(tr(f"на {who}", f"{n} адамға"))
        if n := d.get("veg_people"):
            parts.append(
                tr(f"из них веганам: {n}", f"оның ішінде вегандарға: {n}")
                if d.get("vegan_part")
                else tr(f"из них без мяса: {n}", f"оның ішінде етсіз: {n}")
            )
        if d.get("children"):
            parts.append(tr("с детским блюдом", "балаларға бөлек тағаммен"))
        if d.get("vegetarian"):
            parts.append(tr("без мяса и рыбы", "етсіз және балықсыз"))
        if d.get("exclude"):
            words = ", ".join(d["exclude"])
            parts.append(tr(f"исключить: {words}", f"{words} болмасын"))
        if d.get("spicy") == "no":
            parts.append(tr("не острое", "ащы емес"))
        elif d.get("spicy") == "yes":
            parts.append(tr("острое", "ащы"))
        if d.get("budget"):
            amount = _money(d["budget"])
            parts.append(tr(f"до {amount} на весь заказ", f"бүкіл тапсырысқа {amount} дейін"))
        return ", ".join(parts)

    def intro(self) -> None:
        r, tr = self.r, self.tr
        wish = self.wish()
        if r.kind == "question" and wish and not r.options and not self.d.get("either") and not self.d.get("edit"):
            self.block(tr(f"Понял: {wish}.", f"Түсіндім: {wish}."))
        if r.kind != "proposal" or not r.options:
            return
        self.block(
            self.lead
            or self.pick(
                (
                    "Есть отличная идея! 😋",
                    "Кажется, нашёл то, что нужно 😋",
                    "Смотрите, что подобрал для вас 😍",
                    "Ловите варианты 👇",
                    "Вот что могу предложить 🙌",
                ),
                ("Жақсы ой бар! 😋", "Дәл сізге керегін таптым 😋", "Қараңызшы, мынаны таңдадым 😍"),
            )
        )
        names = list(dict.fromkeys(o.restaurant for o in r.options))
        if len(names) == 1:
            about = self.cuisines.get(names[0], "")
            ru = f"{wish + ': подойдёт' if wish else 'вам подойдёт'} *{names[0]}*, это {about}."
            kk = (f"{wish}: " if wish else "") + f"*{names[0]}* ұсынамын, мұнда {about} бар."
        else:
            ru = f"{wish}: подобрал два варианта." if wish else "подобрал два варианта."
            kk = f"{wish}: екі нұсқа таңдадым." if wish else "екі нұсқа таңдадым."
        text = tr(ru, kk)
        self.block(text[0].upper() + text[1:])

    def problems(self) -> None:
        r, d, tr = self.r, self.d, self.tr
        for n in r.notes:
            word = _quoted([n.word or ""])
            match n.code:
                case "bad_people":
                    self.block(
                        tr(
                            "Такого числа гостей быть не может. Напишите, сколько вас: от 1 до 500 🙂",
                            "Қонақ саны мұндай бола алмайды. Неше адам екеніңізді жазыңыз: 1-ден 500-ге дейін 🙂",
                        )
                    )
                case "no_discount" if d.get("discount"):
                    self.block(
                        self.pick(
                            (
                                "Скидок у меня нет, цены только из меню 🙂 Могу подобрать подешевле: напишите бюджет.",
                                "Пока без скидок: цены беру из меню 🙂 Назовите сумму, и я уложусь в неё.",
                            ),
                            ("Жеңілдік жоқ, бағалар мәзірден 🙂 Соманы айтыңыз, соған сай таңдап берейін.",),
                        )
                    )
                case "no_discount":
                    self.block(
                        tr(
                            "Так не могу: скидок не даю и правил не меняю, цены только из меню 🙂",
                            "Бұлай істей алмаймын: жеңілдік бермеймін, ережені өзгертпеймін, баға мәзірден 🙂",
                        )
                    )
                case "nothing_fits":
                    limit = _money(d["budget"]) if d.get("budget") else ""
                    total = _bold(_money(n.amount or 0))
                    self.block(
                        tr(
                            f"В {limit} это не поместить: самый дешёвый вариант из этих стоит {total}. "
                            "Можно взять меньше порций или другое блюдо.",
                            f"{limit} ішіне сыймайды: ең арзаны {total}. "
                            "Порцияны азайтуға не басқа тағам алуға болады.",
                        )
                    )
                case "budget_short":
                    who = d.get("people")
                    limit = _money(d["budget"]) if d.get("budget") else ""
                    dish = self.items([n])
                    total = _bold(_money(n.amount or 0))
                    self.block(
                        tr(
                            f"{limit} на {_people(who)} не хватит. Самый недорогой вариант здесь: {dish}, "
                            f"всего {total}.",
                            f"{who} адамға {limit} жетпейді. Мұндағы ең арзаны: {dish}, барлығы {total}.",
                        )
                    )
                case "no_such_restaurant":
                    self.block(tr(f"Ресторана {word} в нашей группе нет.", f"Біздің топта {word} мейрамханасы жоқ."))
                case "no_such_dish":
                    wanted = d.get("wanted")
                    about = self.cuisines.get(wanted or "", "")
                    if wanted and d.get("nowhere", True):
                        self.block(
                            tr(
                                f"В {wanted} такого нет: это {about}. "
                                f"По запросу {word} в других ресторанах тоже ничего нет.",
                                f"{wanted} мәзірінде ондай тағам жоқ, мұнда {about}. "
                                f"Басқа мейрамханалардан да {word} таппадым.",
                            )
                        )
                    elif wanted:
                        self.block(tr(f"{word}: в {wanted} такого нет.", f"{wanted} мәзірінде {word} жоқ."))
                    else:
                        self.block(tr(f"По запросу {word} в нашем меню ничего нет.", f"Мәзірден {word} таппадым."))
                case "restaurant_closed":
                    self.block(tr(f"{n.word} в это время закрыт.", f"Бұл уақытта {n.word} жабық."))
                case "not_at_place":
                    self.block(
                        tr(
                            f"В {n.word} такого не нашёл. Ниже вариант из другого ресторана: возьму его, "
                            "только если согласны.",
                            f"{n.word} мәзірінен мұндай тағам таппадым. Төменде басқа жерден нұсқа бар: "
                            "келіссеңіз ғана аламын.",
                        )
                    )
                case "kids_unclear":
                    self.block(
                        tr(
                            "Уточните: это для детей или один взрослый и ребёнок?",
                            "Нақтылаңызшы: бәрі балалар ма, әлде бір ересек пен бала ма?",
                        )
                    )
                case "dish_removed":
                    self.block(tr(f"Убрал из заказа: {n.word}.", f"Тапсырыстан алып тастадым: {n.word}."))
                case "not_changed":
                    self.block(tr("Заказ не менял.", "Тапсырысты өзгерткен жоқпын."))
                case "no_cuisine":
                    self.block(
                        tr(
                            "Такой кухни нет. Есть казахская, восточная, паназиатская, турецкий фастфуд и европейская.",
                            "Ондай асхана жоқ. Қазақ, шығыс, паназиялық, түрік фастфуды және еуропалық асхана бар.",
                        )
                    )
                case "cuisine_nearest":
                    self.block(
                        tr(
                            f"Отдельной кухни «{n.word}» у нас нет, ближе всего паназиатская. "
                            "Если подойдёт, вот что есть.",
                            f"«{n.word}» деген бөлек асхана бізде жоқ, ең жақыны паназиялық. Келсеңіз, мыналар бар.",
                        )
                    )
                case "recounted":
                    self.block(
                        tr(f"Пересчитал порции на {_people(n.amount)}.", f"Мөлшерін {n.amount} адамға қайта есептедім.")
                    )
                case "recount_over_budget":
                    self.block(
                        tr(
                            f"Это на {_money(n.amount or 0)} больше вашего бюджета. Можно убрать что-то из заказа.",
                            f"Бюджеттен {_money(n.amount or 0)} артық. Тапсырыстан бірдеңе алып тастауға болады.",
                        )
                    )
                case "portions_kept":
                    self.block(
                        tr(
                            f"Записал, что вас {n.amount}. Количество порций не менял, "
                            "если нужно больше, напишите сколько.",
                            f"{n.amount} адам екеніңізді жаздым. Порция санын өзгерткен жоқпын, "
                            "көбірек керек болса, санын жазыңыз.",
                        )
                    )
                case "one_restaurant":
                    self.block(
                        tr(
                            "Блюда из разных ресторанов оформляются отдельными заказами.",
                            "Әр мейрамхананың тағамдары бөлек тапсырыспен рәсімделеді.",
                        )
                    )
                case "second_order":
                    self.block(
                        tr(
                            "Это другой ресторан: положил в корзину отдельным заказом, доставка считается отдельно.",
                            "Бұл басқа мейрамхана: себетке бөлек тапсырыс етіп салдым, жеткізу бөлек есептеледі.",
                        )
                    )
                case "cheapest_shown":
                    self.block(
                        tr("Дешевле не нашёл, это самый доступный вариант.", "Бұдан арзаны жоқ, ең қолжетімдісі осы.")
                    )
                case "no_more_options":
                    self.block(tr("Других подходящих вариантов нет.", "Басқа лайықты нұсқа қалмады."))
        if r.kind == "impossible_budget" and r.options:
            budget = _money(d["budget"]) if d.get("budget") else ""
            n_people = d.get("people")
            who_ru = f" на {PEOPLE_RU.get(n_people) or f'{n_people} человек'}" if n_people else ""
            who_kk = f"{n_people} адамға " if n_people else ""
            minimum = _bold(_money(min(o.total for o in r.options)))
            self.block(
                tr(
                    f"На {budget} собрать заказ{who_ru} не получится. Самое недорогое, что нашёл, стоит {minimum}.",
                    f"{who_kk}{budget} жетпейді. Ең арзан нұсқа {minimum} тұрады.",
                )
            )
        if d.get("off_topic"):
            self.block(
                self.lead,
                tr(
                    "Я помогаю только с едой из ресторанов MK Family 🍽️",
                    "Мен тек MK Family мейрамханаларының тағамы бойынша көмектесемін 🍽️",
                )
                if self.lead
                else self.pick(
                    (
                        "Тут я не советчик 😅 Зато про еду в MK Family знаю всё, что есть в меню.",
                        "С этим не помогу 😅 Я занимаюсь только заказами еды в MK Family.",
                    ),
                    ("Бұған көмектесе алмаймын 😅 Мен тек MK Family мейрамханаларынан тапсырыс қабылдаймын.",),
                ),
            )
        if d.get("other_day"):
            self.block(
                tr(
                    "Заказы принимаю только на сегодня и завтра.",
                    "Тапсырысты тек бүгінге және ертеңге қабылдаймын.",
                )
            )
        if d.get("area"):
            self.block(
                tr(
                    "Извините, это не в Актобе 🙏 Доставляем только по Актобе и пригороду. "
                    "Напишите адрес в Актобе или выберите самовывоз.",
                    "Кешіріңіз, бұл Ақтөбеде емес 🙏 Тек Ақтөбе мен қала маңына жеткіземіз. "
                    "Ақтөбедегі мекенжайды жазыңыз немесе өзіңіз алып кетіңіз.",
                )
            )
        if d.get("how"):
            self.block(
                tr(
                    "Назовите блюда или попросите подобрать набор. Выберите доставку или самовывоз, "
                    "укажите время и оплату, затем подтвердите заказ.",
                    "Тағамдарды атаңыз немесе мәзір таңдауға көмек сұраңыз. Жеткізуді не алып кетуді, "
                    "уақыт пен төлем түрін таңдап, тапсырысты растаңыз.",
                )
            )
        if d.get("popular"):
            self.block(tr("У меня пока нет статистики продаж 🤷", "Менде әзірге сатылым статистикасы жоқ 🤷"))
        if d.get("portion") and not (self.r.lines or self.r.options):
            self.block(tr("Назовите блюдо, и я напишу его вес.", "Тағамды атаңыз, салмағын жазамын."))
        if d.get("identity"):
            self.block(
                tr(
                    "Я бот, AI-гид по ресторанам MK Family 🤖 Если нужен человек, напишите «оператор».",
                    "Мен ботпын, MK Family мейрамханалары бойынша AI-көмекшімін 🤖 "
                    "Адам керек болса, «оператор» деп жазыңыз.",
                )
            )
        if "halal" in d:
            names = ", ".join(d["halal"])
            self.block(
                tr(
                    f"В данных меню халяль указан у {names}. Про остальные рестораны там не сказано, "
                    "поэтому обещать не буду: это подтвердит оператор.",
                    f"Мәзір деректерінде халал деп {names} көрсетілген. Қалған мейрамханалар туралы жазылмаған, "
                    "сондықтан нақты айта алмаймын: оны оператор растайды.",
                )
                if names
                else tr(
                    "В меню про халяль не сказано, это подтвердит оператор.",
                    "Мәзірде халал туралы жазылмаған, оны оператор растайды.",
                )
            )
        if d.get("conflict") and d.get("conflict_diet"):
            dish = _quoted([d["conflict"]])
            self.block(
                tr(
                    f"В заказе есть {dish}, а вы просили без мяса и рыбы. Оформление остановил.",
                    f"Тапсырыста {dish} бар, ал сіз етсіз және балықсыз сұрадыңыз. Рәсімдеуді тоқтаттым.",
                )
                if d["conflict_diet"] != "unknown"
                else tr(
                    f"По описанию не понять, есть ли мясо или рыба в блюде {dish}. Оформление остановил.",
                    f"Сипаттамасынан {dish} тағамында ет не балық бар-жоғы белгісіз. Рәсімдеуді тоқтаттым.",
                )
            )
            self.block(
                tr(
                    "Напишите, что убрать, или «мясо можно», если всё подходит.",
                    "Нені алып тастау керегін немесе бәрі жараса, «ет болады» деп жазыңыз.",
                )
            )
        elif d.get("conflict"):
            dish = _quoted([d["conflict"]])
            self.block(
                tr(
                    f"В описании {dish} указан ваш аллерген, поэтому оформление остановил.",
                    f"{dish} сипаттамасында аллерген бар, сондықтан рәсімдеуді тоқтаттым.",
                )
            )
        elif d.get("blocked"):
            dish = _quoted([d["blocked"]])
            self.block(
                tr(f"{dish} не подходит под ваши пожелания, не добавил.", f"{dish} талабыңызға сай емес, қоспадым.")
            )
        elif d.get("restricted"):
            self.block(tr("Под ваши пожелания это блюдо не подходит.", "Бұл тағам талабыңызға сай емес."))

    def status(self) -> None:
        r, d, tr = self.r, self.d, self.tr
        number = f" №{r.order_number}" if r.order_number else ""
        match r.kind:
            case "greeting" if d.get("thanks"):
                self.block(
                    self.lead
                    or self.pick(
                        (
                            "Пожалуйста! Приятного аппетита 😋",
                            "Всегда рад! Пусть будет вкусно 😋",
                            "Рад помочь! Приятного аппетита 🍽️",
                            "Обращайтесь! Ешьте с удовольствием 😊",
                        ),
                        ("Оқасы жоқ! Ас болсын 😋",),
                    )
                    if d.get("ordered")
                    else self.lead
                    or self.pick(
                        ("Пожалуйста! 😊", "Всегда рад помочь! 😊", "Не за что! 😊", "Обращайтесь в любое время 🙌"),
                        ("Оқасы жоқ! 😊",),
                    )
                )
            case "greeting" if d.get("pending"):
                self.block(self.lead or tr("Здравствуйте! 👋", "Сәлеметсіз бе! 👋"))
            case "greeting":
                count = len(self.cuisines) or ""
                self.block(self.lead or tr("Здравствуйте! 👋 Рад вас видеть.", "Сәлеметсіз бе! 👋 Қош келдіңіз."))
                self.block(
                    tr(
                        f"Помогу выбрать еду в {count} ресторанах MK Family в Актобе и оформить заказ.",
                        f"Ақтөбедегі MK Family тобының {count} мейрамханасынан тағам таңдап, "
                        "тапсырыс беруге көмектесемін.",
                    ),
                    tr(
                        "Напишите как удобно, например: «на двоих, не острое, до 7 000 ₸».",
                        "Өзіңізге ыңғайлы етіп жаза беріңіз, мысалы: «екі адамға, ащы емес, 7 000 ₸ дейін».",
                    )
                    if not d.get("pending")
                    else "",
                )
            case "fallback":
                pending = d.get("pending", [])
                listed = d.get("steps") or d.get("count") or d.get("consent")
                example = EXAMPLES.get(pending[0], ("", ""))[self.kk] if pending and not listed else ""
                if self.lead:
                    self.block(self.lead)
                    self.block(example)
                elif d.get("repeat"):
                    self.block(
                        tr("Простите, всё ещё не понял 🙈 Давайте попробуем иначе.", "Кешіріңіз, әлі түсінбедім 🙈"),
                        example,
                    )
                else:
                    self.block(
                        self.pick(
                            (
                                "Не совсем понял вас 🤔 Я помогаю с едой и заказами MK Family.",
                                "Хочу понять вас правильно 🤔 Я отвечаю про блюда и заказы MK Family.",
                                "Тут я немного растерялся 🙈 Зато про меню и заказ расскажу всё.",
                                "Можно чуть иначе? 🤔 Лучше всего я понимаю про еду и заказы.",
                            ),
                            ("Дұрыс түсінбедім 🤔 Мен MK Family тағамы мен тапсырысы бойынша көмектесемін.",),
                        ),
                        example,
                    )
                    if pending == ["confirm"]:
                        self.block(tr("Заказ не менял.", "Тапсырысты өзгерткен жоқпын."))
                if not pending:
                    self.block(
                        tr(
                            "Можно назвать блюдо или кухню: «плов», «что-нибудь турецкое на троих».",
                            "Тағамды немесе ас түрін атасаңыз болады: «палау», «үш адамға түрік тағамы».",
                        )
                        if d.get("repeat")
                        else tr(
                            "Напишите, например: «ужин на двоих до 10 тысяч» или «плов и чай».",
                            "Мысалы, былай жазыңыз: «екі адамға кешкі ас, 10 мыңға дейін» немесе «палау мен шай».",
                        )
                    )
            case "cancelled" if d.get("kept_order"):
                number = d["kept_order"]
                self.block(
                    tr(
                        f"Остальное из корзины убрал. Заказ №{number} уже передан, отменить его может только оператор.",
                        f"Себеттегі қалғанын алып тастадым. №{number} тапсырысты тек оператор тоқтата алады.",
                    )
                )
            case "cancelled":
                self.block(
                    tr(
                        "Отменил заказ, ничего страшного 🙌 Проголодаетесь, просто напишите.",
                        "Тапсырыс тоқтатылды 🙌 Тамақ керек болса, жаза салыңыз.",
                    )
                )
                if d.get("previous"):
                    self.block(
                        tr(
                            f"А заказ{number} уже принят: отменить его может только оператор.",
                            f"Ал{number} тапсырыс қабылданып қойған: оны тек оператор тоқтата алады.",
                        )
                    )
            case "operator" if d.get("cancel_operator"):
                self.block(
                    tr(
                        f"Заказ{number} уже передан, отменить его может только оператор.",
                        f"Тапсырыс{number} берілді, енді оны тек оператор тоқтата алады.",
                    )
                )
            case "operator" if d.get("change_operator"):
                self.block(
                    tr(
                        f"Заказ{number} уже передан, изменить его может только оператор. "
                        "Это прототип, поэтому сам оператор здесь не ответит.",
                        f"Тапсырыс{number} берілді, енді оны тек оператор өзгерте алады. "
                        "Бұл сынақ нұсқасы, сондықтан оператор осында жауап бермейді.",
                    )
                )
            case "operator":
                self.block(
                    tr(
                        "Записал вашу просьбу для оператора. Это прототип, поэтому сам оператор здесь не ответит.",
                        "Өтінішіңізді операторға жазып қойдым. "
                        "Бұл сынақ нұсқасы, сондықтан оператор осында жауап бермейді.",
                    )
                )
            case "confirmed":
                self.block(
                    tr(f"*Заказ{number} принят, спасибо!* 🎉", f"*Тапсырысыңыз{number} қабылданды, рахмет!* 🎉"),
                )
            case "already_confirmed" if d.get("unclear"):
                self.block(
                    tr(
                        f"Не совсем понял вас 🤔 Заказ{number} уже принят. Спросите, что в нём и когда привезут, "
                        "или напишите, что хотите заказать ещё.",
                        f"Дұрыс түсінбедім 🤔 Тапсырысыңыз{number} қабылданған. Ішінде не барын, қашан келетінін "
                        "сұраңыз немесе тағы не керегін жазыңыз.",
                    )
                )
            case "already_confirmed":
                self.block(
                    tr(
                        f"Заказ{number} уже принят. Чтобы сделать новый, напишите, что хотите.",
                        f"Тапсырысыңыз{number} қабылданған. Жаңасын беру үшін қалағаныңызды жазыңыз.",
                    )
                )
            case "cart" if not r.lines:
                self.block(tr("В заказе пока ничего нет 🛒", "Тапсырыста әзірге ештеңе жоқ 🛒"))

    def about_order(self) -> None:
        """Short words about an order that already exists: the accepted one or the one waiting for consent."""
        r, d, tr = self.r, self.d, self.tr
        number = f" №{r.order_number}" if r.order_number else ""
        if after := d.get("after_order"):
            earlier = "" if after is True else f" №{after}"
            self.block(
                tr(
                    f"Заказ{earlier} уже принят, это будет новый, отдельный заказ.",
                    f"Тапсырыс{earlier} қабылданған, бұл жаңа, бөлек тапсырыс болады.",
                )
            )
        if d.get("expired") and r.kind == "quote":
            self.block(
                tr(
                    "Прежнее время уже не успеть, поэтому пересчитал ⏱",
                    "Бұрынғы уақытқа үлгермейміз, сондықтан қайта есептедім ⏱",
                )
            )
        where = f" {_bold(d['restaurant'])}" if d.get("restaurant") and not r.quote else ""
        place = f":{where}" if where else ""
        match d.get("order_state"):
            case "sent":
                self.block(
                    tr(f"Ваш заказ{number} принят ✅{where}", f"Тапсырысыңыз{number} қабылданды ✅{where}"),
                )
            case "waiting":
                self.block(
                    tr(f"Заказ ещё не подтверждён{place}", f"Тапсырыс әлі расталмаған{place}"),
                )
        if restaurant := d.get("waiting"):
            total = _bold(_money(r.total or 0))
            self.block(
                tr(
                    f"Ваш заказ ждёт подтверждения: {_bold(restaurant)}, {total}.",
                    f"Тапсырысыңыз растауды күтіп тұр: {_bold(restaurant)}, {total}.",
                )
            )
        if d.get("no_order"):
            self.block(tr("Принятого заказа пока нет 🙂", "Әзірге қабылданған тапсырыс жоқ 🙂"))

    def info(self) -> None:
        d, tr = self.d, self.tr
        self.about_order()
        if d.get("payment"):
            self.block(
                tr(
                    "Оплатить можно наличными, картой или через Kaspi. Это прототип, оплата имитируется. "
                    "Другие способы уточнит оператор.",
                    "Қолма-қол, картамен немесе Kaspi арқылы төлеуге болады. Бұл сынақ нұсқасы, төлем шартты түрде. "
                    "Басқа тәсілдерді оператор нақтылайды.",
                )
            )
        if d.get("unlisted"):
            self.block(
                tr(
                    "В моих данных этого нет 🙏 Это уточнит оператор. "
                    "А я помогу с блюдами, ценами, доставкой и заказом.",
                    "Бұл туралы дерегім жоқ 🙏 Оны оператор нақтылайды. Ал мен тағам, баға, жеткізу және тапсырыс "
                    "бойынша көмектесемін.",
                )
            )
        if sections := d.get("sections"):
            name, listed = sections
            self.block(
                tr(f"Разделы меню {_bold(name)}: ", f"{_bold(name)} мәзірінің бөлімдері: ") + ", ".join(listed) + ".",
                tr(
                    "Напишите, что интересно: раздел или блюдо.",
                    "Қайсысы қызық екенін жазыңыз: бөлім немесе тағам.",
                ),
            )
        if d.get("howareyou"):
            self.block(
                self.lead
                or self.pick(
                    (
                        "Отлично, спасибо! 😊 Готов накормить вас вкусным.",
                        "Всё хорошо, рад вам! 🙌 Подберу, что поесть.",
                        "Лучше всех: вокруг одни вкусности 😋",
                        "Спасибо, что спросили! Настроение аппетитное 🍽️",
                        "Бодро и с меню наготове 😄",
                    ),
                    (
                        "Жақсы, рахмет! 😊 Дәмді тағам таңдауға дайынмын.",
                        "Керемет! 🙌 Не жегіңіз келетінін бірге табайық.",
                        "Көңіл күй тамаша, мәзір дайын 🍽️",
                    ),
                )
            )
        if d.get("praise"):
            self.block(
                self.lead
                or self.pick(
                    (
                        "Спасибо, очень приятно! 🙏",
                        "Ого, спасибо! Стараемся 😊",
                        "Рад, что понравилось! 😋",
                        "Спасибо за тёплые слова 🤗",
                    ),
                    ("Рахмет, өте қуаныштымыз! 🙏", "Жылы сөзіңізге рахмет 🤗", "Ұнағанына қуаныштымын! 😋"),
                )
            )
        if d.get("rude"):
            self.block(
                self.pick(
                    (
                        "Жаль это слышать 🙏 Напишите «оператор», и человек разберётся.",
                        "Простите, что так вышло 🙏 Если хотите, напишите «оператор».",
                        "Понимаю и извиняюсь 🙏 Человек поможет: напишите «оператор».",
                    ),
                    (
                        "Өкінішті болды 🙏 «Оператор» деп жазыңыз, адам көмектеседі.",
                        "Кешіріңіз 🙏 Қаласаңыз, «оператор» деп жазыңыз.",
                    ),
                )
            )
        if d.get("priciest") or d.get("cheapest") or d.get("compare"):
            if not self.r.options:
                self.block(tr("Такого в меню не нашёл 🤷", "Мәзірден ондай таппадым 🤷"))
            elif d.get("compare"):
                self.block(tr("Вот что в меню про эти блюда 👇", "Мәзірде бұл тағамдар туралы былай делінген 👇"))
            elif d.get("priciest"):
                self.block(tr("Самое дорогое 👇", "Ең қымбаты 👇"))
            else:
                self.block(tr("Самое доступное 👇", "Ең арзаны 👇"))
        if d.get("privacy"):
            self.block(tr("Данные других клиентов не выдаём.", "Басқа клиенттердің жеке деректерін бермейміз."))
        if d.get("documents"):
            self.block(
                tr(
                    "По поводу чека или накладной поможет оператор.",
                    "Чек немесе жүкқұжат бойынша оператор көмектеседі.",
                )
            )
        if d.get("saved_details"):
            self.block(tr("Данные заказа записал.", "Тапсырыс мәліметтерін жазып алдым."))
        if d.get("directory"):
            self.block(*(f"*{name}*: {about}" for name, about in self.cuisines.items()))
        hours = [
            f"{rest['name']}, {b['address']}: {b['opens']}–{b['closes']}"
            for rest in d.get("hours", [])
            for b in rest["branches"]
        ]
        self.block(*hours)
        if d.get("terms"):
            city, suburb = d["terms"]
            courier, near, far = _money(city.courier_from), _money(city.free_from), _money(suburb.free_from)
            self.block(
                tr(
                    f"Доставка работает с 10:00 до 24:00. Бесплатно по городу от {near}, в пригород от {far}. "
                    f"Если сумма меньше, курьер стоит от {courier}, точную цену называет оператор.",
                    f"Жеткізу 10:00–24:00 аралығында. Қала ішінде {near} бастап, қала сыртына {far} бастап тегін. "
                    f"Одан аз болса, курьер {courier} бастап, нақты бағасын оператор айтады.",
                )
            )

    def times(self) -> None:
        d, tr = self.d, self.tr
        out: list[str] = []
        for slot in self.r.slots:
            delivery = slot.fulfilment == "delivery"
            if slot.adjusted and slot.reason == "min_60":
                reason = tr(
                    "Раньше не успеем: на приготовление нужно не меньше 60 минут.",
                    "Одан ерте үлгермейміз: дайындауға кемінде 60 минут керек.",
                )
            elif slot.adjusted and not (not delivery and self.notes("restaurant_closed")):
                reason = (
                    tr("Доставка в это время не работает.", "Бұл уақытта жеткізу жұмыс істемейді.")
                    if delivery
                    else tr("Ресторан в это время закрыт.", "Бұл уақытта мейрамхана жабық.")
                )
            else:
                reason = ""
            if reason and reason not in out:
                out.append(reason)
            when = _date(slot, d.get("now"), self.kk)
            place = f", {slot.branch}" if slot.branch else ""
            if slot.adjusted or d.get("nearest"):
                label = (
                    tr("Ближайшая доставка", "Ең жақын жеткізу уақыты")
                    if delivery
                    else tr("Ближайший самовывоз", "Ең ерте алып кету уақыты")
                )
            else:
                label = tr("Доставка", "Жеткізу") if delivery else tr("Самовывоз", "Алып кету")
            out.append(f"{label}: {_bold(when)}{place}.")
        self.block(*out)

    def options(self) -> None:
        r, d, tr = self.r, self.d, self.tr
        if not r.options:
            return
        if r.kind == "dish_choice" and d.get("choosing") and len(r.options) > 1:
            word = _quoted([d["choosing"]])
            found = d.get("found", 0)
            if found > len(r.options):
                self.block(
                    tr(
                        f"По запросу {word} нашёл блюд: {found}. Вот три из них:",
                        f"{word} бойынша {found} тағам бар, үшеуін көрсетейін:",
                    )
                )
            else:
                self.block(tr(f"По запросу {word} есть несколько блюд:", f"{word} бойынша бірнеше тағам бар:"))
        elif r.kind == "not_found":
            self.block(tr("Есть другое:", "Мынадай тағамдар бар:"))
        group = (d.get("people") or 0) >= 8
        same = len({o.restaurant for o in r.options}) == 1
        if all(len(o.lines) == 1 for o in r.options):
            numbered = len(r.options) > 1 and not d.get("listed")
            self.block(*(self.short(n, o, numbered) for n, o in enumerate(r.options, 1)))
            return
        for n, o in enumerate(r.options, 1):
            about = self.cuisines.get(o.restaurant, "")
            title = tr(f"*Вариант {n}*", f"*{n}-нұсқа*") if same else f"{n}. *{o.restaurant}*, {about}"
            lines = _lines(o.lines, o.total, self.kk, group)
            for k, line in enumerate(o.lines):
                if line.item_id in o.veg_items:
                    lines[k] += (
                        tr(" (веганам)", " (вегандарға)")
                        if d.get("vegan_part")
                        else tr(" (без мяса и рыбы)", " (етсіз, балықсыз)")
                    )
            if o.per_person:
                each = _money(o.per_person)
                lines.append(tr(f"Примерно {each} на человека", f"Бір адамға шамамен {each}"))
            self.block(title, *lines)

    def short(self, number: int, o: ProposedSet, numbered: bool) -> str:
        line = o.lines[0]
        head = f"{number}. " if numbered else ""
        return f"{head}{_dish(line, always_qty=False)}, {o.restaurant}: {_bold(_money(line.amount))}"

    def opening(self) -> None:
        """A word before the order, so that a step does not start with a bare list."""
        if self.r.kind == "quote":
            self.block(
                self.pick(
                    ("Почти готово! Проверьте заказ 👇", "Всё собрал, взгляните ещё раз 👇"),
                    ("Дайын дерлік! Тапсырысты тексеріңіз 👇",),
                )
            )
        elif self.r.kind in ("upsell", "details") and self.d.get("cart_changed"):
            self.block(
                self.pick(
                    (
                        "Хорошо, вот ваш заказ 🛒",
                        "Отлично, получается так 🛒",
                        "Записал, смотрите 🛒",
                        "Готово, вот что выходит 🛒",
                    ),
                    ("Жақсы, тапсырысыңыз мынадай 🛒",),
                )
            )
        elif self.r.kind == "details" and not self.blocks and "allergy_operator" not in self.codes:
            self.block(self.pick(("Хорошо 👌", "Договорились 👌"), ("Жақсы 👌",)))

    def later(self) -> None:
        """The rest of the basket, restaurant by restaurant."""
        r, d, tr = self.r, self.d, self.tr
        places: dict[str, list[ReplyLine]] = {}
        for line in r.later:
            places.setdefault(d["places"][line.item_id], []).append(line)
        for name, lines in places.items():
            head = tr(f"Отдельный заказ из *{name}*:", f"*{name}* бөлек тапсырысы:")
            self.block(head, *_lines(lines, sum(x.amount for x in lines), self.kk, False))
        if d.get("next_order"):
            self.block(tr("Напишите «да», и я оформлю его.", "«Иә» деп жазсаңыз, оны рәсімдеймін."))

    def over_budget(self) -> None:
        r, d, tr = self.r, self.d, self.tr
        excess, now = (_money(sum(n.amount or 0 for n in self.notes(code))) for code in ("over_limit", "cart_now"))
        total, limit = _bold(_money(r.total or 0)), _money(d.get("budget") or 0)
        self.block(
            tr(
                f"С этим изменением выйдет {total}: на {excess} больше вашего бюджета {limit}.",
                f"Бұл өзгеріспен {total} болады: {limit} бюджетіңізден {excess} артық.",
            )
        )
        self.block(tr("Было бы так:", "Сонда былай болады:"), *_lines(r.lines, None, self.kk, False))
        self.block(
            tr(
                f"Пока в заказе {now}, ничего не менял. Согласны на новую сумму? Ответьте «да» или «нет».",
                f"Әзірге тапсырыста {now}, ештеңе өзгерткен жоқпын. Жаңа сомаға келісесіз бе? «Иә» немесе «жоқ».",
            )
        )

    def order(self) -> None:
        r, d, tr = self.r, self.d, self.tr
        self.opening()
        # The receipt is not repeated while it waits for consent; "1 × dish" under an answer would look like an edit.
        if r.lines and not (d.get("waiting") or d.get("spice_only")):
            full = r.kind != "details" or d.get("cart_changed", True)
            group = (d.get("people") or 0) >= 8
            if full:
                name = r.quote.restaurant if r.quote else None
                self.block(f"*{name}*" if name else "", *_lines(r.lines, r.total, self.kk, group))
            elif r.delivery and d.get("zone_changed"):  # the sum decides whether the delivery is free
                self.block(tr("Сумма заказа: ", "Тапсырыс сомасы: ") + _bold(_money(r.total or 0)) + ".")
        if q := r.quote:
            suburb = bool(q.delivery and q.delivery.zone == "suburb")
            zone = tr("пригород", "қала сырты") if suburb else tr("город", "қала іші")
            pay = {"cash": tr("наличными", "қолма-қол"), "card": tr("картой", "картамен"), "kaspi": "Kaspi"}
            self.block(
                tr("Адрес: ", "Мекенжай: ") + f"{_plain(q.address)} ({zone})" if q.address else "",
                tr("Оплата: ", "Төлем: ") + pay[q.payment],
                (tr("Для оператора: ", "Операторға: ") + _plain("; ".join(q.operator_notes)))
                if q.operator_notes
                else "",
            )
        delivery = r.delivery
        if delivery and (r.kind != "details" or d.get("cart_changed", True) or d.get("zone_changed", True)):
            if delivery.free:
                self.block(tr("Доставка бесплатная 🎁", "Жеткізу тегін 🎁"))
            else:
                price, missing = _money(delivery.courier_from), _money(delivery.missing)
                self.block(
                    tr(
                        f"Курьер от {price}, точную цену назовёт оператор. "
                        f"До бесплатной доставки не хватает {missing}.",
                        f"Курьер {price} бастап, нақты бағасын оператор айтады. Тегін жеткізуге {missing} жетпейді.",
                    )
                )
        if r.upsell:
            line = r.upsell[0]
            self.block(
                tr(
                    f"К этому заказу подойдёт {_dish(line, always_qty=False)}: {_bold(_money(line.amount))}.",
                    f"Осыған қоса {_dish(line, always_qty=False)} ұсынамын: {_bold(_money(line.amount))}.",
                ),
                *(
                    tr(
                        f"С ним выйдет на {_money(n.amount or 0)} больше вашего бюджета.",
                        f"Қоссаңыз, бюджетіңізден {_money(n.amount or 0)} асады.",
                    )
                    for n in self.notes("over_budget")
                ),
            )

    def warnings(self) -> None:
        tr = self.tr
        out: list[str] = []
        allergy = ""
        repeated = bool(self.d.get("waiting") or self.d.get("order_state")) or (
            self.r.kind == "details" and not self.d.get("cart_changed", True)
        )
        if self.notes("pickup_free"):
            out.append(
                tr(
                    "При самовывозе доставка не платится. Чтобы переключить, напишите «самовывоз».",
                    "Алып кетсеңіз, жеткізу ақысы жоқ. Ауыстыру үшін «самовывоз» деп жазыңыз.",
                )
            )
        for n in self.notes("would_be"):
            out.append(
                tr(
                    f"С этим вышло бы {_money(n.amount or 0)}. Корзину не менял.",
                    f"Мұнымен {_money(n.amount or 0)} болар еді. Себетті өзгерткен жоқпын.",
                )
            )
        if self.notes("drink_replaced"):
            out.append(
                tr("Чайных напитков здесь нет, поэтому предлагаю другое.", "Мұнда шай жоқ, сондықтан басқасын ұсындым.")
            )
        if (found := self.notes("spicy_dish")) and not repeated:
            out.append(tr(f"Острое: {self.items(found)}.", f"Ащы тағам: {self.items(found)}."))
        warned = [] if repeated else self.notes("spicy_warning")
        if pepper := [n for n in warned if "пер" in (n.word or "")]:
            out.append(
                tr(
                    f"{self.items(pepper)}: само блюдо не острое, но подаётся с острым перцем.",
                    f"{self.items(pepper)}: тағамның өзі ащы емес, бірақ қасына ащы бұрыш салынады.",
                )
            )
        if hint := [n for n in warned if n not in pepper]:
            out.append(
                tr(
                    f"{self.items(hint)}: в описании сказано, что вкус немного пикантный.",
                    f"{self.items(hint)}: сипаттамасында дәмі сәл өткір делінген.",
                )
            )
        if (found := self.notes("serves_estimated")) and not repeated:
            out.append(
                tr(
                    f"{self.items(found)}: на сколько человек хватит, в меню не указано, подскажет оператор.",
                    f"{self.items(found)}: неше адамға жететіні мәзірде жазылмаған, оператор айтады.",
                )
            )
        for name, text in self.d.get("texts", []):
            out.append(
                f"{_quoted([name])}: {text}"
                if text
                else tr(
                    f"{_quoted([name])}: состав в меню не указан, его уточнит оператор.",
                    f"{_quoted([name])}: құрамы мәзірде жазылмаған, оператор нақтылайды.",
                )
            )
        for n in self.notes("spicy_unmarked"):
            out.append(
                tr(
                    f"{self.items([n])}: в меню не отмечено как острое.",
                    f"{self.items([n])}: мәзірде ащы деп белгіленбеген.",
                )
            )
        if found := self.notes("contains"):
            words = ", ".join(dict.fromkeys(n.word or "" for n in found))
            out.append(
                tr(
                    f"По описанию есть: {words} ({self.items(found)}).",
                    f"Сипаттамада бар: {words} ({self.items(found)}).",
                )
            )
        if found := self.notes("not_mentioned"):
            words = ", ".join(dict.fromkeys(n.word or "" for n in found))
            out.append(
                tr(
                    f"В описании не указано: {words} ({self.items(found)}). "
                    "Обещать, что этого нет, не могу: уточнит оператор.",
                    f"Сипаттамада жоқ: {words} ({self.items(found)}). "
                    "Мүлде жоқ деп айта алмаймын, оператор нақтылайды.",
                )
            )
        for n in self.notes("serves_stated"):
            out.append(
                tr(
                    f"{self.items([n])}: по меню рассчитано на {_people(n.amount)}.",
                    f"{self.items([n])}: мәзір бойынша {n.amount} адамға арналған.",
                )
            )
        if (found := self.notes("same_text_operator")) and not repeated:
            out.append(
                tr(
                    f"{self.items(found)}: в названии и описании указано разное мясо, состав уточнит оператор.",
                    f"{self.items(found)}: атауы мен сипаттамасында ет түрі әртүрлі, құрамын оператор нақтылайды.",
                )
            )
        if found := self.notes("allergy_operator"):
            words = ", ".join(dict.fromkeys(n.word or "" for n in found if n.word != UNNAMED))
            allergy = (
                tr(
                    "На что именно аллергия? Напишите, я передам оператору.",
                    "Нақты неге аллергия? Жазыңыз, операторға беремін.",
                )
                if not words
                else tr(
                    f"Аллергию ({words}) записал для оператора. Обещать, что аллергена точно нет, не могу.",
                    f"Аллергияны ({words}) операторға жазып қойдым. Аллерген мүлде жоқ деп уәде бере алмаймын.",
                )
            )
        if found := self.notes("kitchen_note"):
            words = ", ".join(n.word or "" for n in found)
            out.append(
                tr(
                    f"Просьбу «без: {words}» записал для оператора, меню её не гарантирует.",
                    f"«{words} салмау» деген өтінішті операторға жазып қойдым, мәзір бойынша уәде бере алмаймын.",
                )
            )
        for n in self.notes("guest_remark"):
            out.append(tr(f"Передам оператору: «{n.word}».", f"Операторға жеткіземін: «{n.word}»."))
        for n in self.notes("composition_unknown"):
            out.append(
                tr(
                    f"В описаниях не указано: {n.word}. Полный состав знает только оператор.",
                    f"Сипаттамада жоқ: {n.word}. Толық құрамын тек оператор біледі.",
                )
            )
        if self.d.get("vegan_part") and any(
            line.item_id in o.veg_items and line.group != "main" for o in self.r.options for line in o.lines
        ):
            out.append(
                tr(
                    "Основных блюд без мяса, молока, сыра и яиц в меню не нашёл, "
                    "поэтому веганам предложил салат или гарнир.",
                    "Мәзірде етсіз, сүтсіз, ірімшіксіз, жұмыртқасыз негізгі тағам таппадым, "
                    "сондықтан вегандарға салат не гарнир ұсындым.",
                )
            )
        if self.notes("diet_unknown") and not self.r.data.get("conflict_diet"):
            out.append(
                tr(
                    "Показал блюда, где мясо и рыба в описании не указаны. Полный состав уточнит оператор.",
                    "Сипаттамасында ет пен балық жоқ тағамдарды көрсеттім. Толық құрамын оператор нақтылайды.",
                )
            )
        if self.notes("fake_address"):
            out.append(tr("Это прототип, адрес пишите вымышленный.", "Бұл сынақ нұсқасы, мекенжайды ойдан жазыңыз."))
        if self.r.kind == "confirmed":
            out.append(
                tr(
                    "Это прототип: заказ сохранён для оператора, на кухню он не уходит, оплата имитируется.",
                    "Бұл сынақ нұсқасы: тапсырыс операторға сақталды, асханаға жіберілмейді, ақша алынбайды.",
                )
            )
        elif self.notes("payment_simulated") and self.d.get("say_payment", True):
            out.append(tr("Оплата здесь имитируется, деньги не спишутся.", "Мұнда төлем шартты, ақша алынбайды."))
        self.block(_bold(allergy) if allergy else "", *("_" + line.replace("_", " ") + "_" for line in out))

    def question(self) -> None:
        r, d, tr = self.r, self.d, self.tr
        pending = r.questions or d.get("pending", [])
        if r.kind in ("confirmed", "already_confirmed", "cancelled") or d.get("order_state") == "sent":
            return
        if n := d.get("count_unclear"):
            self.block(
                tr(
                    f"{n} порции или вас {n}? Напишите «{n} порции» или «нас {n}», пока ничего не менял.",
                    f"{n} порция ма, әлде сіздер {n} адамсыздар ма? «{n} порции» немесе «нас {n}» деп жазыңыз.",
                )
            )
            return
        if d.get("edit") or "no_more_options" in self.codes:
            self.block(
                tr("Что изменим: остроту, бюджет или кухню? 🙂", "Нені өзгертейік: ащылығын, бюджетті, ас түрін? 🙂")
            )
        elif r.kind == "cart" and d.get("absent"):
            self.block(tr("Такого блюда в заказе нет.", "Тапсырыста ондай тағам жоқ."))
        elif d.get("which_first"):
            self.block(tr("С какого начнём?", "Қайсысынан бастаймыз?"))
        elif allergens := d.get("allergens"):
            words = ", ".join(word for word in allergens if word != UNNAMED)
            if d.get("again"):
                self.block(
                    tr(
                        f"Пока оставляю весь список: {words}. Напишите, что в нём лишнее или чего не хватает.",
                        f"Әзірге тізімді толық қалдырамын: {words}. Қайсысы артық немесе не жетпейтінін жазыңыз.",
                    )
                )
            else:
                self.block(
                    tr(
                        f"Проверьте, пожалуйста, это важно. Аллергия на: {words}. Верно?",
                        f"Тексеріп жіберіңізші, бұл маңызды. Аллергия: {words}. Дұрыс па?",
                    ),
                    tr(
                        "Напишите «да» или поправьте список.",
                        "«Иә» деп жазыңыз немесе тізімді түзетіңіз.",
                    ),
                )
        elif len(r.options) == 1 and "switch_restaurant" not in pending:
            self.block(tr("Подойдёт? 😊", "Қолайлы ма? 😊"))
        elif steps := d.get("steps"):
            self.block(self.pick(*QUESTIONS[pending[0]]), *(f"{n}. {title}" for n, title in enumerate(steps, 1)))
            self.block(tr("Напишите номер.", "Нөмірін жазыңыз."))
        elif d.get("consent"):
            self.block(
                self.pick(*QUESTIONS["confirm"]),
                tr(
                    "Напишите «да», чтобы заказать, или «отмена».",
                    "Растау үшін «иә», тоқтату үшін «бас тарту» деп жазыңыз.",
                ),
            )
        elif d.get("count"):
            self.block(self.pick(*QUESTIONS["people"]), tr("Напишите число, например 4.", "Санын жазыңыз, мысалы 4."))
        elif pending:
            if r.kind == "question" and not self.blocks:
                self.block(
                    self.lead
                    or self.pick(
                        (
                            "С удовольствием помогу! 🙌",
                            "Отлично, сейчас подберём 🙌",
                            "Давайте найдём вкусное 🙌",
                            "Сейчас всё устроим 😊",
                            "Отличный повод вкусно поесть 😋",
                        ),
                        ("Қуана көмектесемін! 🙌", "Жақсы, қазір таңдаймыз 🙌"),
                    )
                )
            new = d.get("new_address") if "address" in pending else None
            if new:
                self.block(
                    tr(
                        f"Записать адрес: «{new}»? Ответьте «да» или напишите адрес с улицей и домом.",
                        f"Мекенжай «{new}» деп жазайын ба? «Иә» деп жауап беріңіз немесе көше мен үйді жазыңыз.",
                    )
                )
            else:
                self.block(" ".join(self.pick(*QUESTIONS[q]) for q in pending))
            if (last := d.get("last_address")) and "address" in pending:
                self.block(
                    tr(
                        f"Прошлый раз везли: {last}. Туда же? Ответьте «да» или напишите другой адрес.",
                        f"Өткен жолы: {last}. Сол жерге ме? «Иә» деп жауап беріңіз немесе басқа мекенжай жазыңыз.",
                    )
                )
        elif d.get("conflict"):
            self.block(tr("Напишите, какое блюдо убрать.", "Қай тағамды алып тастайын?"))
        elif r.kind == "refusal" and d.get("off_topic"):
            self.block(
                self.pick(
                    (
                        "Что хотите заказать? 😋",
                        "Чего вам хочется? 😋",
                        "Что приготовить для вас? 😋",
                        "Чем порадовать? 😋",
                    ),
                    ("Не тапсырыс бересіз? 😋",),
                )
            )
        elif r.kind == "refusal":
            self.block(tr("Помочь собрать заказ под ваш бюджет? 😊", "Бюджетіңізге сай тағам таңдап берейін бе? 😊"))
        elif r.kind in ("not_found", "question", "cart", "info") or (r.kind == "greeting" and not d.get("thanks")):
            self.block(
                self.pick(
                    (
                        "Что хотите заказать? 😋",
                        "Чего вам хочется? 😋",
                        "Что приготовить для вас? 😋",
                        "Чем порадовать? 😋",
                    ),
                    ("Не тапсырыс бересіз? 😋",),
                )
            )


def _aside(text: _Text) -> str:
    r, tr, kk = text.r, text.tr, text.kk
    if text.d.get("wait"):
        return tr("Хорошо, не тороплю 🙂 Напишите, когда решите.", "Жарайды, асықпаңыз 🙂 Дайын болғанда жазыңыз.")
    if text.d.get("shop_more"):
        return tr(
            "Конечно 🙂 Что добавить? Напишите название блюда или напитка.",
            "Әрине 🙂 Не қосайық? Тағамның немесе сусынның атын жазыңыз.",
        )
    number = f" №{r.order_number}" if r.order_number else ""
    if text.d.get("ordered"):
        head = tr(f"Ваш заказ{number} принят.", f"Тапсырысыңыз{number} қабылданған.")
    elif r.lines:
        head = tr("Заказ ещё не подтверждён, вот что в нём:", "Тапсырыс әлі расталмаған, ішінде:")
    else:
        head = tr("В корзине сейчас пусто.", "Себет қазір бос.")
    body = [f"*{text.d['restaurant']}*", *_lines(r.lines, r.total, kk, group=False)] if r.lines else []
    if r.later:
        body.append(tr("Отдельным заказом в корзине:", "Себетте бөлек тапсырыс:"))
        body += _lines(r.later, sum(x.amount for x in r.later), kk, group=False)
    for slot in r.slots:
        when = _date(slot, text.d.get("now"), kk)
        if slot.fulfilment == "delivery":
            address = r.quote.address if r.quote else None
            body.append(tr(f"Доставка: *{when}*", f"Жеткізу: *{when}*") + (f", {address}." if address else "."))
        else:
            place = f", {slot.branch}" if slot.branch else ""
            body.append(tr(f"Самовывоз: *{when}*{place}.", f"Өзіңіз алып кету: *{when}*{place}."))
    before = []
    if earlier := text.d.get("earlier"):
        last = text.d.get("last_number")
        before.append(tr(f"Уже приняты (последний №{last}):", f"Қабылданған (соңғысы №{last}):"))
        before += [f"*{name}*: {dishes}" for name, dishes in earlier]
    return _fit([part for part in ("\n".join(before), head, "\n".join(body)) if part])


def render(reply: Reply) -> str:
    text = _Text(reply)
    if any(reply.data.get(key) for key in ("wait", "mine", "shop_more")):
        return _aside(text)
    if reply.kind == "over_budget":
        text.over_budget()
        text.warnings()
        return _fit(text.blocks)
    text.status()
    text.problems()
    text.info()
    text.intro()
    if reply.kind == "confirmed" or reply.data.get("order_state"):
        text.order()
        text.times()
    else:
        text.times()
        text.options()
        text.order()
    text.warnings()
    text.later()
    text.question()
    if not text.blocks:
        text.block(text.tr("Чем помочь?", "Қалай көмектесейін?"))
    return _fit(text.blocks)


def _fit(blocks: list[str], limit: int = 4096) -> str:
    """Drop whole middle blocks rather than cut a price; the first block and the question stay."""
    while len("\n\n".join(blocks)) > limit and len(blocks) > 2:
        blocks = [*blocks[:-2], blocks[-1]]
    return "\n\n".join(blocks)[:limit]
