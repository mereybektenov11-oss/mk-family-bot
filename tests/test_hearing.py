"""Voice messages in the web chat and as recordings. No network: the model is faked."""

import asyncio
import base64
import json
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.channels import media
from app.llm.errors import LLMTransientError
from app.main import create_app
from app.nlu.gemini import GeminiProvider
from app.service import Bot
from app.store import Store
from tests.helpers import NOW, menu
from tests.test_web import settings


class Ear:
    async def transcribe(self, audio: bytes, mime: str) -> str:
        assert audio == b"sound"
        return "хочу донер"


def bot() -> Bot:
    made = Bot(menu(), Store("sqlite://"))
    made.ear = Ear()
    return made


def test_heard_words_go_through_the_usual_dialogue() -> None:
    reply = asyncio.run(media.answer(made := bot(), made.store, "whatsapp", "wa:1", b"sound", "audio/ogg", NOW, "m1"))
    assert reply and reply.kind == "dish_choice" and reply.text.startswith("🎤 «хочу донер»")


def test_without_a_model_the_guest_is_asked_to_write() -> None:
    plain = Bot(menu(), Store("sqlite://"))
    reply = asyncio.run(media.answer(plain, plain.store, "whatsapp", "wa:1", b"sound", "audio/ogg", NOW, "m1"))
    assert reply and reply.text == media.NOT_HEARD
    again = media.answer(plain, plain.store, "whatsapp", "wa:1", b"sound", "audio/ogg", NOW, "m1")
    assert asyncio.run(again) is None


def test_the_model_gets_the_recording() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        part = json.loads(request.content)["contents"][0]["parts"][-1]["inline_data"]
        assert part == {"mime_type": "audio/ogg", "data": base64.b64encode(b"sound").decode()}
        content = {"parts": [{"text": '{"text": " хочу донер "}'}]}
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": content}]})

    provider = GeminiProvider("k", "demo", 1, httpx.MockTransport(respond))
    assert asyncio.run(provider.transcribe(b"sound", "audio/ogg")) == "хочу донер"


def test_web_voice_returns_the_words() -> None:
    made = bot()
    with TestClient(create_app(settings(), made, made.store)) as client:
        url = f"/api/voice?session_id={uuid4()}"
        response = client.post(url, content=b"sound", headers={"Content-Type": "audio/wav"})
        assert response.json() == {"text": "хочу донер"}
        assert client.post(url, content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415
        big = b"0" * (media.MAX_AUDIO + 1)
        assert client.post(url, content=big, headers={"Content-Type": "audio/wav"}).status_code == 413


def test_a_failed_model_hands_the_recording_to_the_other_one() -> None:
    class Broken:
        async def transcribe(self, audio: bytes, mime: str) -> str:
            raise LLMTransientError("Transport error")

    made = bot()
    made.ear, made.spare_ear = Broken(), Ear()
    assert asyncio.run(made.hear(b"sound", "audio/ogg")) == "хочу донер"
