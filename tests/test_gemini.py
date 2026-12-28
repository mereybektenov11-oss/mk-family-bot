import asyncio
import json
import logging

import httpx
import pytest

from app.llm.errors import LLMConfigError, LLMError, LLMOutputError, LLMTransientError
from app.nlu import NluContext
from app.nlu.gemini import GeminiProvider

KEY = "test-only-marker"


async def call(handler: httpx.MockTransport, timeout: float = 1) -> object:
    provider = GeminiProvider(KEY, "demo", timeout, handler)
    try:
        return await provider.extract("маған", NluContext())
    finally:
        await provider.aclose()


def test_request(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == "https://generativelanguage.googleapis.com/v1beta/models/demo:generateContent"
        assert request.headers["x-goog-api-key"] == KEY
        assert KEY.encode() not in request.content
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"]
        assert "маған" in body["contents"][0]["parts"][0]["text"]
        config = body["generationConfig"]
        assert config["temperature"] == 0 and config["responseMimeType"] == "application/json"
        assert not {"address", "option", "consent"} & config["responseJsonSchema"]["properties"].keys()
        parts = [
            {"text": '{"people":4,'},
            {"text": '"quantity":-1,"address":"x","payment":"gold","time":{"at":"28:00","asap":true}}'},
        ]
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": parts}}]})

    result = asyncio.run(call(httpx.MockTransport(respond)))
    from app.domain import Intent, TimeWish

    assert result == Intent(people=4, time=TimeWish(asap=True))
    assert KEY not in caplog.text


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, LLMConfigError),
        (401, LLMConfigError),
        (403, LLMConfigError),
        (404, LLMConfigError),
        (429, LLMTransientError),
        (503, LLMTransientError),
        (200, LLMOutputError),
        (0, LLMTransientError),
        (-1, LLMTransientError),
    ],
)
def test_errors(status: int, error: type[LLMError], caplog: pytest.LogCaptureFixture) -> None:
    count = 0

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        if status == 0:
            raise httpx.ConnectError(KEY)
        if status < 0:
            await asyncio.sleep(1)
        return httpx.Response(status, text=KEY)

    with pytest.raises(error) as info:
        asyncio.run(call(httpx.MockTransport(respond), 0.05))
    assert count == 1
    assert KEY not in str(info.value) + caplog.text


@pytest.mark.parametrize(
    "candidate",
    [
        {},
        {"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{}"}]}},
        {"finishReason": "STOP", "content": {"parts": [{"text": "[]"}]}},
        {"finishReason": "STOP", "content": {"parts": [{"text": "invalid"}]}},
        {"finishReason": "STOP", "content": {"parts": []}},
        {"finishReason": "STOP", "content": {"parts": [{"text": '{"people":-9}'}]}},
    ],
)
def test_bad_shape(candidate: dict[str, object]) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"candidates": [candidate]})

    with pytest.raises(LLMOutputError):
        asyncio.run(call(httpx.MockTransport(respond)))


def test_spare_model_answers_when_the_quota_is_over() -> None:
    asked: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path.split("/")[-1].split(":")[0])
        if asked[-1] == "first":
            return httpx.Response(429)
        return httpx.Response(
            200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"people":4}'}]}}]}
        )

    async def run() -> None:
        provider = GeminiProvider(KEY, "first", 1, httpx.MockTransport(respond), "spare")
        for _ in range(2):
            assert (await provider.extract("төртеуміз", NluContext())).people == 4
        await provider.aclose()

    asyncio.run(run())
    assert asked == ["first", "spare", "spare"], "an exhausted model rests, so a guest does not wait for it"


def test_both_models_over_quota() -> None:
    async def run() -> None:
        provider = GeminiProvider(KEY, "first", 1, httpx.MockTransport(lambda _: httpx.Response(429)), "spare")
        for _ in range(2):
            with pytest.raises(LLMTransientError):
                await provider.extract("төртеуміз", NluContext())
        await provider.aclose()

    asyncio.run(run())
