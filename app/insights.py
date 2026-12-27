"""Writers receive only aggregate facts."""

import json
import re
from datetime import datetime, timedelta
from threading import Lock
from typing import Protocol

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

    def write(self, count: int, amount: int, now: datetime) -> list[dict[str, str]]:
        if count < MIN_ORDERS:
            return []
        facts = [
            f"Сумма {count} заказов без отмен и курьера — {amount} ₸.",
            f"Средний чек — {round(amount / count, 2):g} ₸.",
        ]
        formulas = ["Сумма итогов без отмен и курьера", "Сумма заказов ÷ число заказов без отмен"]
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


def numbers(text: str) -> list[str]:
    return re.findall(r"[-+−]?\d+(?:[.,]\d+)*", text)
