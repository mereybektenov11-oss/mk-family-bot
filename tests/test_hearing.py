"""Voice messages in the web chat and in WhatsApp. No network: the model and Meta/Twilio are faked."""

import asyncio
import base64
import json
from typing import Any
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.channels import media, twilio, whatsapp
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


def test_meta_voice_message_is_downloaded_and_answered() -> None:
    sent: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer fake"
        if request.url.path.endswith("/media-1"):
            return httpx.Response(200, json={"url": "https://files.example/x", "mime_type": "audio/ogg; codecs=opus"})
        if request.url.host == "files.example":
            return httpx.Response(200, content=b"sound")
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "s"}]})

    client = whatsapp.WhatsAppClient("fake", "p", "v1", httpx.MockTransport(respond))
    assert asyncio.run(client.audio("media-1")) == (b"sound", "audio/ogg")


def test_twilio_downloads_only_from_twilio() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.twilio.com"
        return httpx.Response(200, content=b"sound")

    client = twilio.TwilioClient("AC1", "token", "whatsapp:+1", httpx.MockTransport(respond), pause=0)
    assert asyncio.run(client.audio("https://api.twilio.com/2010-04-01/Accounts/AC1/Messages/M/Media/E")) == b"sound"
    assert asyncio.run(client.audio("https://evil.example/x")) is None


def test_a_failed_model_hands_the_recording_to_the_other_one() -> None:
    class Broken:
        async def transcribe(self, audio: bytes, mime: str) -> str:
            raise LLMTransientError("Transport error")

    made = bot()
    made.ear, made.spare_ear = Broken(), Ear()
    assert asyncio.run(made.hear(b"sound", "audio/ogg")) == "хочу донер"
