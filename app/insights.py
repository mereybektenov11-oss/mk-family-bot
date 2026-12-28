"""Writers receive only aggregate facts."""

import json
import logging
import re
from contextlib import suppress
from datetime import datetime, timedelta
from threading import Lock
from typing import Any, Protocol

import httpx
from pydantic import TypeAdapter

from app.analytics import MIN_ORDERS


class InsightWriter(Protocol):
    def write(self, facts: list[str]) -> list[str]: ...


class GeminiWriter:
    def __init__(self, key: str, model: str, timeout: float, transport: httpx.BaseTransport | None = None):
        self.key = key
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        self.timeout = timeout
        self.transport = transport

    def write(self, facts: list[str]) -> list[str]:
        prompt = (
            "Ты пишешь владельцу сети ресторанов. Перескажи каждый факт по порядку одним живым деловым предложением на "
            "русском. Сохрани все числа цифрами в том же порядке и метки вида [A]. Не добавляй причин, оценок, советов "
            "и сравнений, которых нет в факте. Без восклицательных знаков.\n"
        )
        body = {
            "contents": [{"parts": [{"text": prompt + json.dumps(facts, ensure_ascii=False)}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": len(facts),
                    "maxItems": len(facts),
                },
                "temperature": 0,
            },
        }
        with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
            response = client.post(self.url, headers={"x-goog-api-key": self.key}, json=body)
            response.raise_for_status()
            raw = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            return TypeAdapter(list[str]).validate_json(raw, strict=True)


CALLS_A_DAY = 40  # the live chat needs the free quota more than the dashboard does
NAME = re.compile(r"«[^»]*»")
# Claims that the facts never make, so the text must not make them either.
INVENTED = re.compile(r"!|%|процент|половин|вдвое|втрое|вырос|рост|сниз|упал|больше|меньше|рекоменд|стоит|нужно", re.I)
DENIAL = re.compile(r"\b(?:не|ни|нет|без|никто|никогда)\b", re.I)


def hide_names(fact: str) -> str:
    """Names are put back by the code: the model cannot misspell a dish, and never sees the words of a guest."""
    n = iter("ABCDEF")
    return NAME.sub(lambda _: f"[{next(n)}]", fact)


def show_names(text: str, fact: str) -> str:
    """The model's text with the names in place. Raises when the text says something that the fact does not."""
    names = NAME.findall(fact)
    marks = [f"[{letter}]" for letter in "ABCDEF"[: len(names)]]
    honest = (
        len(text) <= 180
        and sorted(re.findall(r"\[[^\]]*\]", text)) == marks
        and numbers(text) == numbers(hide_names(fact))
        and not INVENTED.search(text)
        and bool(DENIAL.search(text)) == bool(DENIAL.search(hide_names(fact)))
    )
    if not honest:
        raise ValueError
    for mark, name in zip(marks, names, strict=True):
        text = text.replace(mark, name)
    return text


class Insights:
    def __init__(self, writer: InsightWriter | None):
        self.writer = writer  # None: the facts are shown as the code wrote them
        self.cache: dict[tuple[str, ...], tuple[datetime, list[dict[str, str]]]] = {}
        self.calls: list[datetime] = []
        self.lock = Lock()

    def write(self, metrics: dict[str, Any], now: datetime) -> list[dict[str, str]]:
        if metrics["count"] < MIN_ORDERS:
            return []
        found = conclusions(metrics)
        facts = [fact for fact, _ in found]
        key = tuple(facts)
        with self.lock:
            if key in self.cache and self.cache[key][0] > now:
                return self.cache[key][1]
            result = [{"text": fact, "formula": formula, "by": "template"} for fact, formula in found]
            for item, text in zip(result, self._ask(facts, now), strict=False):
                with suppress(ValueError):
                    item.update(text=show_names(text, item["text"]), by="model")
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            written = any(item["by"] == "model" for item in result)
            self.cache[key] = (now + (timedelta(days=1) if written else timedelta(minutes=10)), result)
            return result

    def _ask(self, facts: list[str], now: datetime) -> list[str]:
        self.calls = [at for at in self.calls if at > now - timedelta(days=1)]
        if self.writer is None or len(self.calls) >= CALLS_A_DAY:
            return []
        self.calls.append(now)
        try:
            texts = self.writer.write([hide_names(fact) for fact in facts])
        except Exception as exc:
            logging.getLogger(__name__).warning("No conclusions from the model: %s", type(exc).__name__)
            return []
        return texts if len(texts) == len(facts) else []


def conclusions(m: dict[str, Any]) -> list[tuple[str, str]]:
    """What an owner can act on: every number is taken from the calculated metrics."""
    found = [(f"Средний чек {money(m['average'])} ₸, заказов без отмен {m['count']}.", "Сумма заказов ÷ число заказов")]
    if m["sold"]:
        top = m["sold"][0]
        text = f"Чаще всего берут «{top['name']}» из {top['restaurant']}, порций: {top['sold']}."
        found.append((text, "Количество по блюду в заказах без отмен"))
    if m["hours"]:
        hour, orders = max(m["hours"].items(), key=lambda pair: pair[1])
        found.append((f"Самый загруженный час {hour}, заказов: {orders}.", "Заказы без отмен по часу подтверждения"))
    if m["offered"]:
        found.append((f"На допродажу согласились {m['accepted']} из {m['offered']}.", "Согласились ÷ предложили"))
    if m["unchosen"]:
        shown = m["unchosen"][0]
        text = f"«{shown['name']}» не заказали ни разу. Сколько раз бот предлагал: {shown['proposed']}."
        found.append((text, "Предложения блюда при нуле продаж"))
    if m["missing"]:
        word, times = next(iter(m["missing"].items()))
        found.append((f"Искали и не нашли «{word}», раз: {times}.", "Запросы, на которые в меню нет блюда"))
    return found


def money(amount: float) -> str:
    return f"{round(amount):,}".replace(",", "\u00a0")


def numbers(text: str) -> list[str]:
    return re.findall(r"[-+−]?\d+(?:[.,:]\d+)*", re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", text))
