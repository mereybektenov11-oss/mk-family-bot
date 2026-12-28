import asyncio
import itertools
from typing import Any
from urllib.parse import parse_qsl, urlencode

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.channels.geo import NOT_FOUND, Geocoder
from app.channels.twilio import TwilioClient, signature
from app.channels.whatsapp import TEXT_ONLY
from app.config import Settings
from app.main import create_app
from app.store import Store
from tests.test_web import FakeBot, settings

PHONE = "77081234567"
URL = "/webhook/twilio"


def test_signature_matches_twilio_sdk_example() -> None:
    # Published vector from twilio-python, tests/unit/test_request_validator.py.
    params = [
        ("CallSid", "CA1234567890ABCDE"),
        ("Digits", "1234"),
        ("From", "+14158675309"),
        ("To", "+18005551212"),
        ("Caller", "+14158675309"),
    ]
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    assert signature("12345", url, params) == "RSOYDt4T1cUTdK1PDd93/VVr8B8="


def test_public_url_comes_from_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://bot.onrender.com")
    assert Settings(_env_file=None).public_url == "https://bot.onrender.com"


def test_sender_splits_and_waits_out_rate_limit() -> None:
    sent: list[dict[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/2010-04-01/Accounts/AC1/Messages.json"
        assert request.headers["authorization"].startswith("Basic ")
        sent.append(dict(parse_qsl(request.content.decode())))
        if len(sent) == 1:
            return httpx.Response(429)
        return httpx.Response(201, json={"sid": "SM1"})

    client = TwilioClient("AC1", "token", "whatsapp:+14155238886", httpx.MockTransport(respond), pause=0)
    assert asyncio.run(client.send_text(PHONE, "a" * 1000 + "\n" + "b" * 1000)) == "SM1"
    assert len(sent) == 3 and all(len(item["Body"]) <= 1600 for item in sent)
    assert sent[-1]["To"] == "whatsapp:+" + PHONE and sent[-1]["From"] == "whatsapp:+14155238886"


def test_error_is_logged_without_secrets(caplog: pytest.LogCaptureFixture) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": 63015, "message": f"s3cret for +{PHONE} not joined"})

    client = TwilioClient("AC1", "s3cret", "whatsapp:+1", httpx.MockTransport(respond), pause=0)
    assert asyncio.run(client.send_text(PHONE, "hi")) is None
    assert "63015" in caplog.text and PHONE not in caplog.text and "s3cret" not in caplog.text


def test_parallel_replies_share_the_rate_limit() -> None:
    times: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        times.append(asyncio.get_running_loop().time())
        return httpx.Response(201, json={"sid": "SM"})

    client = TwilioClient("AC1", "token", "whatsapp:+1", httpx.MockTransport(respond), pause=0.05)

    async def send() -> list[str | None]:
        return await asyncio.gather(*(client.send_text(PHONE, "hi") for _ in range(4)))

    assert asyncio.run(send()) == ["SM"] * 4
    assert all(later - earlier >= 0.04 for earlier, later in itertools.pairwise(times))


def test_server_error_is_retried_once() -> None:
    codes = [503, 201]

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(codes.pop(0), json={"sid": "SM"})

    client = TwilioClient("AC1", "token", "whatsapp:+1", httpx.MockTransport(respond), pause=0)
    assert asyncio.run(client.send_text(PHONE, "hi")) == "SM"


def test_webhook() -> None:
    config = settings()
    config.twilio_account_sid = "AC1"
    config.twilio_auth_token = SecretStr("token")
    config.public_url = "https://bot.example/"
    bot, sent = FakeBot(), list[dict[str, str]]()
    app = create_app(config, bot, Store("sqlite://"))

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(dict(parse_qsl(request.content.decode())))
        return httpx.Response(201, json={"sid": "out"})

    def post(client: TestClient, params: dict[str, str], token: str = "token") -> Any:
        headers = {
            "X-Twilio-Signature": signature(token, "https://bot.example" + URL, list(params.items())),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        return client.post(URL, content=urlencode(params), headers=headers)

    base = {"AccountSid": "AC1", "From": "whatsapp:+" + PHONE, "WaId": PHONE, "NumMedia": "0"}
    with TestClient(app) as client:
        assert client.get("/health").json()["whatsapp"] is True
        app.state.twilio = TwilioClient("AC1", "token", "whatsapp:+1", httpx.MockTransport(respond), pause=0)
        text = base | {"MessageSid": "SM1", "Body": "донер", "Forwarded": ""}
        assert post(client, text, token="wrong").status_code == 403
        assert post(client, text | {"AccountSid": "AC2"}).status_code == 403
        for _ in range(2):
            answer = post(client, text)
            assert answer.text == "<Response></Response>"
            assert answer.headers["content-type"].startswith("text/xml")
        assert bot.calls == [("whatsapp", "wa:" + PHONE, "донер", "SM1")]
        assert [item["Body"] for item in sent] == ["донер"]
        media = base | {"MessageSid": "SM2", "Body": "", "NumMedia": "1"}
        post(client, media)
        post(client, media)
        assert [item["Body"] for item in sent][1:] == [TEXT_ONLY]
        place = {"ISO3166-2-lvl4": "KZ-15", "road": "улица Менделеева", "house_number": "18"}
        app.state.geocoder = Geocoder(httpx.MockTransport(lambda _: httpx.Response(200, json={"address": place})))
        post(client, base | {"MessageSid": "SM3", "Body": "", "Latitude": "50.28", "Longitude": "57.2"})
        assert bot.calls[-1] == ("whatsapp", "wa:" + PHONE, "Мой адрес: улица Менделеева, 18", "SM3")
        app.state.geocoder = Geocoder(httpx.MockTransport(lambda _: httpx.Response(503)))
        post(client, base | {"MessageSid": "SM4", "Body": "", "Latitude": "50.3", "Longitude": "57.1"})
        assert [item["Body"] for item in sent][-1] == NOT_FOUND
        assert client.post(URL, content=b"a" * 70_000).status_code == 413


def test_webhook_is_closed_without_keys() -> None:
    with TestClient(create_app(settings(), FakeBot(), Store("sqlite://"))) as client:
        answer = client.post(URL, content=b"Body=1")
        assert answer.status_code == 503 and "TWILIO_ACCOUNT_SID" in answer.json()["detail"]
