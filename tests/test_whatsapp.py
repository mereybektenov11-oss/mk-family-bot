import asyncio
import hmac
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.channels.whatsapp import WhatsAppClient
from app.domain import Button
from app.main import create_app
from app.phones import alternate_kz_form, mask_phone, outbound_number
from app.store import Store
from tests.test_web import FakeBot, settings

PHONE = "77081234567"


def test_numbers() -> None:
    assert mask_phone(PHONE) == "••• •• 67"
    assert "1" not in mask_phone("1111")
    assert outbound_number(PHONE) == "+" + PHONE
    assert alternate_kz_form(PHONE) == "787081234567"
    assert alternate_kz_form("787081234567") == PHONE
    assert alternate_kz_form("123456") is None


def test_sender() -> None:
    sent: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer fake"
        sent.append(json.loads(request.content))
        if len(sent) == 1:
            return httpx.Response(429)
        if len(sent) == 2:
            return httpx.Response(400, json={"error": {"code": 131030}})
        return httpx.Response(200, json={"messages": [{"id": "sent"}]})

    client = WhatsAppClient("fake", "p", "v1", httpx.MockTransport(respond))
    assert asyncio.run(client.send_text(PHONE, "hi", [Button(id="y", title="Да")])) == "sent"
    assert sent[2]["to"] == "+787081234567" and sent[2]["type"] == "interactive"
    asyncio.run(client.send_text(PHONE, "a" * 3000 + "\n" + "b" * 3000, []))
    assert len(sent) == 5 and all(len(x["text"]["body"]) <= 4096 for x in sent[3:])


def test_webhook(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO")
    config = settings()
    config.whatsapp_app_secret = SecretStr("secret")
    config.whatsapp_verify_token = SecretStr("check")
    config.whatsapp_phone_number_id = "p"
    config.whatsapp_token = SecretStr("fake")
    bot, store = FakeBot(), Store("sqlite://")
    app = create_app(config, bot, store)
    url = "/webhook/whatsapp"
    sent: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "out"}]})

    with TestClient(app) as client:
        app.state.whatsapp = WhatsAppClient("fake", "p", "v1", httpx.MockTransport(respond))
        assert client.get(url).status_code == 403
        assert client.get(url + "?hub.mode=subscribe&hub.verify_token=check&hub.challenge=abc").text == "abc"
        assert client.post(url, content=b"{").status_code == 401
        value = {
            "metadata": {"phone_number_id": "p"},
            "messages": [
                None,
                {"id": "m", "from": PHONE, "type": "interactive", "interactive": {"button_reply": {"id": "yes"}}},
                {"id": "n", "from": PHONE, "type": "audio"},
            ],
            "statuses": [{"id": "wamid.SECRET", "status": "failed", "errors": [{"code": 42, "title": "error"}]}],
        }
        raw = json.dumps({"entry": [None, {"changes": [{"value": value}]}]}).encode()
        headers = {"X-Hub-Signature-256": "sha256=" + hmac.digest(b"secret", raw, "sha256").hex()}
        assert client.post(url, content=raw + b" ", headers=headers).status_code == 401
        for _ in range(2):
            assert client.post(url, content=raw, headers=headers).json() == {"ok": True}
        assert bot.calls == [("whatsapp", "wa:" + PHONE, "yes", "m")]
        assert len([item for item in sent if "to" in item]) == 2
        assert any(item.get("typing_indicator") == {"type": "text"} for item in sent)
        assert store.delivery_statuses()[0].error_code == 42
        assert "status=failed" in caplog.text and "SECRET" not in caplog.text and PHONE not in caplog.text


def test_missing_configuration_and_body_limit() -> None:
    config = settings()
    url = "/webhook/whatsapp"
    with TestClient(create_app(config, FakeBot())) as client:
        assert client.get(url).status_code == 403
        assert client.post(url).status_code == 503
        config.whatsapp_app_secret = SecretStr("secret")
        assert client.post(url, content=b"x" * (1024 * 1024 + 1)).status_code == 413
