from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.domain import Intent
from app.llm.errors import LLMTransientError
from app.nlu import NluContext
from tests.recorded import Recorded


class Model:
    asked = 0

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        self.asked += 1
        return Intent(action="greet")


def test_answers_are_replayed_and_new_calls_are_capped(tmp_path: Path) -> None:
    model = Model()
    recorded = Recorded(model, tmp_path, limit=1)
    for _ in range(3):
        assert asyncio.run(recorded.extract("привет", NluContext())).action == "greet"
    with pytest.raises(LLMTransientError):
        asyncio.run(recorded.extract("другое", NluContext()))
    again = Recorded(None, tmp_path)
    assert asyncio.run(again.extract("привет", NluContext())).action == "greet"
    assert model.asked == 1
