"""Writers receive only aggregate facts."""

import json
import re
from datetime import datetime, timedelta
from threading import Lock
from typing import Any, Protocol

import httpx
from pydantic import TypeAdapter

from app.analytics import MIN_ORDERS


class InsightWriter(Protocol):
    def write(self, facts: list[str]) -> list[str]: ...


class TemplateWriter:
    def write(self, facts: list[str]) -> list[str]:
        return facts.copy()


class GeminiWriter:
    def __init__(self, key: str, model: str, timeout: float, transport: httpx.BaseTransport | None = None):
        self.key = key
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        self.timeout = timeout
        self.transport = transport

    def write(self, facts: list[str]) -> list[str]:
        prompt = "Кратко перефразируй по-русски каждый вывод по порядку. Сохрани все цифры и смысл. Без восклицаний. "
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
            },
        }
        with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
            response = client.post(self.url, headers={"x-goog-api-key": self.key}, json=body)
            response.raise_for_status()
            raw = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            return TypeAdapter(list[str]).validate_json(raw, strict=True)


class Insights:
    def __init__(self, writer: InsightWriter):
        self.writer = writer
        self.cache: dict[tuple[str, ...], tuple[datetime, list[dict[str, str]]]] = {}
        self.lock = Lock()

    def write(self, metrics: dict[str, Any], now: datetime) -> list[dict[str, str]]:
        if metrics["count"] < MIN_ORDERS:
            return []
        found = conclusions(metrics)
        facts, formulas = [fact for fact, _ in found], [formula for _, formula in found]
        key = tuple(facts)
        with self.lock:
            if key in self.cache and self.cache[key][0] > now:
                return self.cache[key][1]
            try:
                texts = self.writer.write(facts.copy())
                for text, fact in zip(texts, facts, strict=True):
                    if len(text) > 180 or "!" in text or numbers(text) != numbers(fact):
                        raise ValueError
            except Exception:
                texts = TemplateWriter().write(facts)
            result = [{"text": t, "formula": f} for t, f in zip(texts, formulas, strict=True)]
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (now + timedelta(minutes=10), result)
            return result


def conclusions(m: dict[str, Any]) -> list[tuple[str, str]]:
    """What an owner can act on: every number is taken from the calculated metrics."""
    found = [(f"Средний чек {round(m['average'])} ₸, заказов без отмен {m['count']}.", "Сумма заказов ÷ число заказов")]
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


def numbers(text: str) -> list[str]:
    return re.findall(r"[-+−]?\d+(?:[.,]\d+)*", text)
