import logging
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.channels.web import RateLimit
from app.config import Settings
from app.domain import Channel, Reply
from app.main import HideQuery, create_app
from app.store import Store


class FakeBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str | None]] = []

    async def handle_message(
        self, channel: Channel, session_id: str, text: str, now: datetime, message_id: str | None = None
    ) -> Reply | None:
        assert now.utcoffset() is not None
        call = (channel, session_id, text, message_id)
        if call in self.calls:
            return None
        self.calls.append(call)
        return Reply(kind="info", text=text, lang="ru")


def settings() -> Settings:
    return Settings.model_construct(llm_provider="none", database_url="sqlite://")


def test_chat() -> None:
    bot = FakeBot()
    with TestClient(create_app(settings(), bot, Store("sqlite://"))) as client:
        health = client.get("/health").json()
        assert health["status"] == "ok" and not (health["llm"] or health["whatsapp"] or health["twilio"])
        assert health["storage"] == "sqlite"
        assert client.get("/api/meta").json()["restaurants"] > 0
        page = client.get("/")
        assert "Новый диалог" in page.text and "innerHTML" not in page.text
        assert page.headers["x-content-type-options"] == "nosniff"
        assert client.get("/static/theme.css").is_success
        sid, mid = str(uuid4()), str(uuid4())
        data = {"session_id": sid, "message_id": mid, "text": "Сәлем", "test": True}
        assert client.post("/api/chat", json=data).json()["reply"]["text"] == data["text"]
        assert bot.calls == [("web", "web:test:" + sid, "Сәлем", mid)]
        assert client.post("/api/chat", json=data).json() == {"reply": None}
        for patch in ({"text": ""}, {"text": "a" * 1001}, {"message_id": "bad"}, {"session_id": "bad"}):
            assert client.post("/api/chat", json=data | patch).status_code == 422
        for _ in range(28):
            assert client.post("/api/chat", json=data).is_success
        assert client.post("/api/chat", json=data).status_code == 429


def test_address_limit() -> None:
    with TestClient(create_app(settings(), FakeBot())) as client:
        for i in range(121):
            data = {"session_id": str(uuid4()), "message_id": str(uuid4()), "text": "Добрый день"}
            response = client.post("/api/chat", json=data)
            assert response.status_code == (200 if i < 120 else 429)


def test_abusive_requests() -> None:
    with TestClient(create_app(settings(), FakeBot(), Store("sqlite://"))) as client:
        data = {"session_id": str(uuid4()), "message_id": str(uuid4())}
        assert client.post("/api/chat", json=data | {"text": "a" * 20_000}).status_code == 413
        assert client.post("/api/chat", content=iter([b"{}"])).status_code == 411
        secret = client.post("/api/chat", json=data | {"text": "", "extra": "echo-me"})
        assert secret.status_code == 422 and "echo-me" not in secret.text
        surrogate = client.post(
            "/api/chat", content=b'{"text":"\\ud800"}', headers={"Content-Type": "application/json"}
        )
        assert surrogate.status_code == 422
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404


def test_access_log_hides_the_query() -> None:
    args = ("1.1.1.1", "GET", "/webhook/whatsapp?hub.verify_token=secret", "1.1", 200)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert HideQuery().filter(record)
    assert "secret" not in record.getMessage() and "/webhook/whatsapp" in record.getMessage()


def test_flood_of_new_sessions_keeps_known_guests() -> None:
    limit = RateLimit()
    limit.check("guest", "a")
    for i in range(299):
        limit.check(f"new{i}", f"b{i}")
    with pytest.raises(HTTPException):
        limit.check("one more", "c")
    limit.check("guest", "a")
