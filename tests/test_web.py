from datetime import datetime
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import Settings
from app.domain import Channel, Reply
from app.main import create_app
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
        assert client.get("/health").json() == {"status": "ok", "llm": False, "whatsapp": False}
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
