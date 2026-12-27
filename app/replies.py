"""Bilingual chat copy, derived solely from a structured reply."""

from __future__ import annotations

from datetime import datetime

from app.domain import Note, Reply, ReplyLine, SlotInfo

_RU = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
_KK = [
    "қаңтар",
    "ақпан",
    "наурыз",
    "сәуір",
    "мамыр",
    "маусым",
    "шілде",
    "тамыз",
    "қыркүйек",
    "қазан",
    "қараша",
    "желтоқсан",
]
_CUISINES = [
    "түрік фастфуды",
    "паназиялық тағамдар",
    "халал фастфуд",
    "түрік және еуропа тағамдары, наубайхана",
    "шығыс тағамдары",
    "шығыс және азия тағамдары",
    "қазақтың ұлттық тағамдары",
    "еуропа тағамдары мен кофе",
]
_QUESTIONS = {
    "people": ("Сколько вас человек?", "Неше адамға тапсырыс бересіз?"),
    "spicy": ("Острое подойдёт?", "Ащы тағам жарай ма?"),
    "budget": ("На какую сумму рассчитываете?", "Қанша теңгеге тапсырыс бергіңіз келеді?"),
    "cuisine": ("Какую кухню предпочитаете?", "Қай елдің тағамдарын ұнатасыз?"),
    "fulfilment": ("Доставка или самовывоз?", "Жеткізіп берейік пе, әлде өзіңіз алып кетесіз бе?"),
    "zone": (
        "Доставка в город или в пригород (Нур-Сити, Келешек, Заречный)?",
        "Қалаға жеткізейік пе, әлде қала сыртына ма (Нур-Сити, Келешек, Заречный)?",
    ),
    "address": ("По какому адресу доставить?", "Қай мекенжайға жеткізейік?"),
    "time": ("К какому времени приготовить?", "Сағат нешеге дайындайық?"),
    "payment": (
        "Как оплатите — наличными, картой или через Kaspi?",
        "Қолма-қол төлейсіз бе, картамен бе, әлде Kaspi арқылы ма?",
    ),
    "proposal": ("Какой вариант выберете?", "Қай нұсқаны таңдайсыз?"),
    "dish_choice": ("Что добавить в корзину?", "Себетке қайсысын қосайын?"),
    "confirm": ("Подтверждаете заказ?", "Тапсырысты растайсыз ба?"),
    "upsell": ("Добавить к заказу?", "Тапсырысқа қосайын ба?"),
    "switch_restaurant": ("Заменить корзину этим блюдом?", "Себеттегі тағамдардың орнына осыны қосайын ба?"),
}


def _money(n: int) -> str:
    return f"{n:,} ₸".replace(",", "\u00a0")


def _date(slot: SlotInfo, now: str | None, kk: bool) -> str:
    t = slot.at
    days = (t.date() - datetime.fromisoformat(now).date()).days if now else 0
    day = "бүгін" if kk else "сегодня"
    if days:
        prefix = ("ертең, " if kk else "завтра, ") if days == 1 else ""
        day = f"{prefix}{t.day} {(_KK if kk else _RU)[t.month - 1]},"
    if kk:
        n = t.minute
        suffix = {
            0: "де",
            1: "де",
            2: "де",
            3: "те",
            4: "те",
            5: "те",
            6: "да",
            7: "де",
            8: "де",
            9: "да",
            10: "да",
            20: "да",
            30: "да",
            40: "та",
            50: "де",
        }.get(n % 10 or n, "де")
        return f"{day} сағат {t:%H:%M}-{suffix}"
    return f"{day} в {t:%H:%M}"


def _note(n: Note, names: dict[str, str], kk: bool) -> str:
    name = names.get(n.item_id or "", "Тағам" if kk else "Блюдо")
    w = n.word or ""
    amount = _money(n.amount or 0)
    translations = {
        "no_discount": (
            "Скидку сделать не могу, цены беру из меню.",
            "Бағалар мәзірде көрсетілген. Жеңілдік жасай алмаймын.",
        ),
        "no_such_restaurant": (f"«{w}» не входит в нашу группу.", f"«{w}» біздің желіге кірмейді."),
        "no_such_dish": (f"«{w}» в меню не нашёл.", f"Мәзірден «{w}» таба алмадым."),
        "restaurant_closed": (f"{w} в это время закрыт.", f"Бұл уақытта {w} жабық."),
        "one_restaurant": (
            "В одном заказе могут быть блюда только одного ресторана.",
            "Бір тапсырысқа бір ғана мейрамхананың тағамдарын қосуға болады.",
        ),
        "cheapest_shown": (
            "Дешевле не нашёл. Вот самый доступный вариант.",
            "Бұдан арзаны табылмады. Ең қолжетімді нұсқа осы.",
        ),
        "no_more_options": ("Других подходящих вариантов пока нет.", "Басқа қолайлы нұсқа қалмады."),
        "spicy_dish": (f"«{name}» — острое блюдо.", f"«{name}» — ащы тағам."),
        "spicy_warning": (
            f"«{name}»: {w}.",
            f"«{name}» ащы емес, бірақ " + ("ащы бұрыш бөлек беріледі." if "пер" in w else "дәмі сәл өткір."),
        ),
        "same_text_operator": (
            f"У «{name}» название и описание расходятся. Состав уточнит оператор.",
            f"«{name}» атауы мен сипаттамасы сәйкес келмейді. Құрамын оператор нақтылайды.",
        ),
        "allergy_operator": (
            f"Отметил аллергию для оператора ({w}). Гарантировать отсутствие аллергена не могу.",
            f"Аллергия туралы операторға белгі қалдырдым ({w}). Аллерген жоқ деп кепілдік бере алмаймын.",
        ),
        "composition_unknown": (
            f"В описании не указано: {w}. Полный состав неизвестен.",
            f"Сипаттамада «{w}» көрсетілмеген. Толық құрамы белгісіз.",
        ),
        "diet_unknown": ("Полный состав других блюд неизвестен.", "Басқа тағамдардың толық құрамы белгісіз."),
        "budget_total": (f"Бюджет на весь заказ — {amount}.", f"Жалпы бюджет — {amount}."),
        "over_budget": (
            f"С добавкой выйдет на {amount} дороже вашего бюджета.",
            f"Қоссаңыз, бюджеттен {amount} асып кетеді.",
        ),
        "payment_simulated": ("Это прототип: оплата имитируется.", "Бұл сынақ нұсқасы. Шотыңыздан ақша алынбайды."),
        "fake_address": ("Для проверки укажите вымышленный адрес.", "Сынақ үшін ойдан шығарылған мекенжай жазыңыз."),
        "serves_estimated": (
            f"Для «{name}» число порций оценил по весу.",
            f"«{name}» порциясының санын салмағына қарап шамаладым.",
        ),
        "drink_replaced": ("Чайных напитков в меню этого ресторана нет.", "Бұл мейрамхананың мәзірінде шай жоқ."),
    }
    return translations[n.code][kk]


def _lines(lines: list[ReplyLine], total: int | None, kk: bool, group: bool) -> list[str]:
    out = []
    for line in lines:
        portion = f", {line.portion}" if line.portion else ""
        out.append(f"{line.qty} × {line.name}{portion}: {_money(line.amount)}")
    if group:
        labels = {
            "main": ("Основные блюда", "Негізгі тағамдар"),
            "drink": ("Напитки", "Сусындар"),
            "salad": ("Салаты", "Салаттар"),
            "side": ("Гарниры", "Гарнир"),
            "set": ("Сеты", "Жиынтықтар"),
            "kids": ("Детские блюда", "Балалар тағамы"),
            "breakfast": ("Завтраки", "Таңғы ас"),
        }
        counts = {k: sum(line.qty for line in lines if line.group == k) for k in labels}
        out.append(", ".join(f"{labels[k][kk]}: {count}" for k, count in counts.items() if count))
    if total is not None:
        out.append(("*Барлығы: " if kk else "*Итого: ") + _money(total) + "*")
    return out


def render(reply: Reply) -> str:
    r = reply
    d = r.data
    kk = r.lang == "kk"

    def tr(ru: str, kz: str) -> str:
        return kz if kk else ru

    kind = r.kind
    dishes = [*r.lines, *r.upsell, *(line for o in r.options for line in o.lines)]
    names = {line.item_id: line.name for line in dishes}
    first = {
        "no_discount",
        "no_such_restaurant",
        "no_such_dish",
        "restaurant_closed",
        "one_restaurant",
        "cheapest_shown",
        "no_more_options",
    }
    out = [_note(n, names, kk) for n in r.notes if n.code in first]
    cuisines = dict(d.get("cuisines", {}))
    if kk:
        cuisines = dict(zip(cuisines, _CUISINES, strict=False))
    if d.get("wanted"):
        wanted = d["wanted"]
        out.insert(0, f"{wanted} — {cuisines.get(wanted, '')}.")
    if d.get("directory"):
        out.extend(f"{k} — {v}" for k, v in cuisines.items())
    for rest in d.get("hours", []):
        for b in rest["branches"]:
            out.append(f"{rest['name']}, {b['address']}: {b['opens']}–{b['closes']}")
    if d.get("terms"):
        city, sub = d["terms"]
        c, u, p = _money(city.free_from), _money(sub.free_from), _money(city.courier_from)
        out.append(
            tr(
                f"Доставка с 10:00 до 24:00 от {p}, точную цену назовёт оператор. "
                f"Бесплатно по городу от {c}, в пригород от {u}.",
                f"Жеткізу уақыты 10:00–24:00. Бағасы {p} бастап, нақты құнын оператор айтады. "
                f"Қала ішінде {c}, қала сыртында {u} сомасынан бастап тегін.",
            )
        )
    if kind == "greeting":
        out.append(tr("Пожалуйста.", "Оқасы жоқ.") if d.get("thanks") else tr("Здравствуйте.", "Сәлеметсіз бе."))
    if kind == "fallback":
        out.append(
            tr(
                "Не совсем понял. Напишите иначе, например «плов» или «ужин на двоих».",
                "Түсінбедім. Басқаша жазып көріңіз. Мысалы, «палау» немесе «екі адамға кешкі ас».",
            )
        )
    if kind == "cancelled":
        out.append(tr("Заказ отменён.", "Тапсырыс тоқтатылды."))
    if kind == "operator":
        out.append(
            tr(
                "После подтверждения отменить заказ может только оператор.",
                "Расталған тапсырысты тек оператор тоқтата алады.",
            )
            if d.get("cancel_operator")
            else tr(
                "В прототипе я только записал просьбу для оператора.",
                "Сынақ нұсқасында өтінішіңізді операторға арнап жазып қана қойдым.",
            )
        )
    if kind in ("confirmed", "already_confirmed"):
        number = f" №{r.order_number}" if r.order_number else ""
        out.append(
            tr(
                f"Заказ{number} уже подтверждён."
                if kind == "already_confirmed"
                else f"Заказ{number} подтверждён и в очереди у оператора. Это прототип: оплата имитируется.",
                f"Тапсырысыңыз{number} расталды. Оператордың кезегінде. Бұл сынақ нұсқасы, ақша алынбайды.",
            )
        )
    if kind == "impossible_budget":
        budget = _money(d["budget"]) if d.get("budget") else ""
        minimum = _money(r.options[0].total) if r.options else ""
        out.append(
            tr(
                f"В бюджет {budget} не укладываемся. Минимум — {minimum}.",
                f"{budget} жеткіліксіз. Ең арзан нұсқа — {minimum}.",
            )
        )
    if d.get("conflict"):
        out.append(
            tr(
                f"В описании «{d['conflict']}» указан аллерген. Оформление приостановлено.",
                f"«{d['conflict']}» сипаттамасында аллерген көрсетілген. Тапсырысты рәсімдеу тоқтатылды.",
            )
        )
    elif d.get("blocked"):
        out.append(
            tr(
                f"«{d['blocked']}» не подходит под ваши ограничения. Не добавил.",
                f"«{d['blocked']}» талабыңызға сай келмейді. Себетке қоспадым.",
            )
        )
    if d.get("absent"):
        out.append(tr("Такого блюда в корзине нет.", "Себетте мұндай тағам жоқ."))
    if kind == "cart" and not r.lines:
        out.append(tr("Корзина пуста.", "Себет бос."))
    for slot in r.slots:
        label = tr("Доставка", "Жеткізу") if slot.fulfilment == "delivery" else tr("Самовывоз", "Алып кету")
        place = f", {slot.branch}" if slot.branch else ""
        out.append(f"{label} — {_date(slot, d.get('now'), kk)}{place}.")
        if slot.adjusted:
            reason = (
                tr(
                    "На приготовление и доставку или выдачу нужно от 60 минут.",
                    "Тапсырысты дайындап беру үшін кемінде 60 минут қажет.",
                )
                if slot.reason == "min_60"
                else tr(
                    "В выбранное время ресторан или служба доставки не работает.",
                    "Таңдаған уақытта мейрамхана немесе жеткізу қызметі жұмыс істемейді.",
                )
            )
            if reason not in out:
                out.append(reason)
    group = (d.get("people") or 0) >= 8
    if kind == "proposal" and r.options:
        name = r.options[0].restaurant
        out.append(
            tr(f"Подойдёт {name} — {cuisines.get(name, '')}.", f"{name} ұсынамын. Мұнда {cuisines.get(name, '')} бар.")
        )
    for j, o in enumerate(r.options, 1):
        out.append(f"{j}. *{o.restaurant}*")
        out.extend(_lines(o.lines, o.total, kk, group))
    if r.quote:
        out.append(r.quote.restaurant)
    if r.lines:
        out.extend(_lines(r.lines, r.total, kk, group))
    if r.quote:
        if r.quote.address:
            out.append(tr("Адрес: ", "Мекенжай: ") + r.quote.address.replace("₸", ""))
        pay = {"cash": tr("наличными", "қолма-қол"), "card": tr("картой", "картамен"), "kaspi": "Kaspi"}
        out.append(tr("Оплата: ", "Төлем: ") + pay[r.quote.payment])
    if r.delivery:
        delivery = r.delivery
        if delivery.free:
            out.append(tr("Доставка бесплатная.", "Жеткізу тегін."))
        else:
            price, missing = _money(delivery.courier_from), _money(delivery.missing)
            out.append(
                tr(
                    f"Доставка от {price}, точную цену назовёт оператор. До бесплатной доставки не хватает {missing}.",
                    f"Жеткізу құны {price} бастап, нақты бағасын оператор айтады. Тегін жеткізуге {missing} жетпейді.",
                )
            )
    if r.upsell:
        out.append(tr("К заказу предлагаю:", "Қосымша ұсынамын:"))
        out.extend(_lines(r.upsell, None, kk, False))
    out.extend(_note(n, names, kk) for n in r.notes if n.code not in first)
    pending = r.questions or d.get("pending", [])
    if d.get("edit") or any(n.code == "no_more_options" for n in r.notes):
        out.append(tr("Что изменим — остроту, бюджет или кухню?", "Ащылығын, бюджетті әлде ас түрін өзгертеміз бе?"))
    elif len(r.options) == 1 and "switch_restaurant" not in pending:
        out.append(tr("Добавить в корзину?", "Себетке қосайын ба?"))
    elif pending:
        out.append(" ".join(_QUESTIONS[q][kk] for q in pending))
    elif d.get("conflict"):
        out.append(tr("Напишите, какое блюдо убрать из корзины.", "Себеттен қай тағамды алып тастау керегін жазыңыз."))
    elif kind == "refusal":
        out.append(tr("Помочь подобрать заказ под ваш бюджет?", "Бюджетіңізге сай тағам таңдап берейін бе?"))
    elif kind in ("not_found", "question", "cart", "greeting", "info") and not d.get("thanks"):
        out.append(tr("Что бы вы хотели заказать?", "Не тапсырыс бергіңіз келеді?"))
    text = "\n".join(out) or tr("Чем могу помочь?", "Қалай көмектесейін?")
    return text if len(text) <= 4096 else _shorten(out)


def _shorten(parts: list[str]) -> str:
    """Keep the first lines, total and final question without splitting prices."""
    head = "\n".join(parts[:3])[:1400]
    tail = ""
    for part in reversed(parts[3:]):
        if len(part) + len(tail) > 2600:
            break
        tail = part + "\n" + tail
    return head + "\n…\n" + tail.strip()
