"""Model answers for measurements: recorded once, replayed for free, with a daily cap on new calls.

The free tier has 500 calls a day for each model and the live site needs them, so tests never touch the main model:
new calls go to the spare one, at most LIMIT a day (Pacific time, as Google counts). Everything lives in data/local.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.config import Settings
from app.domain import Intent
from app.llm.errors import LLMTransientError
from app.nlu import IntentProvider, NluContext
from app.nlu.gemini import SYSTEM, GeminiProvider

LIMIT = 150


class Recorded:
    def __init__(self, provider: IntentProvider | None, folder: Path, limit: int = LIMIT) -> None:
        self.provider, self.limit = provider, limit
        folder.mkdir(parents=True, exist_ok=True)
        self.answers = folder / "model_answers.json"
        self.calls = folder / "model_calls.json"
        self.known: dict[str, dict[str, object]] = self._read(self.answers)
        self.counts = {"replayed": 0, "asked": 0, "over_cap": 0}

    @staticmethod
    def _read(path: Path) -> dict[str, dict[str, object]]:
        return dict(json.loads(path.read_text("utf-8"))) if path.exists() else {}

    def _spend(self) -> bool:
        day = f"{datetime.now(UTC) - timedelta(hours=8):%Y-%m-%d}"
        used = json.loads(self.calls.read_text("utf-8")).get(day, 0) if self.calls.exists() else 0
        if used >= self.limit:
            return False
        self.calls.write_text(json.dumps({day: used + 1}), "utf-8")
        return True

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        whole = json.dumps([SYSTEM, text, ctx.model_dump(mode="json")], ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(whole.encode()).hexdigest()
        if key in self.known:
            self.counts["replayed"] += 1
            return Intent.model_validate(self.known[key])
        if self.provider is None or not self._spend():
            self.counts["over_cap"] += 1
            raise LLMTransientError("Out of test calls for today")
        self.counts["asked"] += 1
        intent = await self.provider.extract(text, ctx)
        self.known[key] = intent.model_dump(mode="json", exclude_defaults=True)
        self.answers.write_text(json.dumps(self.known, ensure_ascii=False), "utf-8")
        return intent


def provider() -> Recorded:
    config = Settings()
    assert config.llm_api_key and config.llm_spare_model, "LLM_API_KEY is empty"
    spare = GeminiProvider(config.llm_api_key.get_secret_value(), config.llm_spare_model, config.llm_timeout_s)
    return Recorded(spare, Path("data/local"))
