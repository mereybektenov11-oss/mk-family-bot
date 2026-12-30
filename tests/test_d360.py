import json
import logging
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.channels.d360 import PATH, TEXT_ONLY, D360Client, hook_token
from app.channels.geo import NOT_FOUND, Geocoder
from app.config import Settings
from app.domain import Button
from app.main import HideQuery, create_app
from app.phones import mask_phone
from app.service import Bot
from app.store import Store
from tests.helpers import menu
from tests.test_web import settings

KEY = "sandbox-key"
PHONE = "77081234567"
URL = PATH + hook_token(KEY)


class Sandbox:
    def __init__(self, *statuses: int) -> None:
        self.statuses = list(statuses)
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["D360-API-KEY"] == KEY and request.url.host == "waba-sandbox.360dialog.io"
        self.sent.append((request.url.path, json.loads(request.content)))
        status = self.statuses.pop(0) if self.statuses else 201
        return httpx.Response(status, json={"messages": [{"id": "out"}]} if status == 201 else {"detail": KEY})

    @property
    def client(self) -> D360Client:
        return D360Client(KEY, httpx.MockTransport(self))


def event(text: str, mid: str = "m1", **sender: str) -> dict[str, Any]:
    message = {"id": mid, "type": "text", "text": {"body": text}, **(sender or {"from": PHONE})}
    return {"entry": [{"changes": [{"field": "messages", "value": {"messages": [message]}}]}]}


def talk(sandbox: Sandbox, *events: dict[str, Any]) -> list[dict[str, Any]]:
    config = settings()
    config.d360_api_key = SecretStr(KEY)
    store = Store("sqlite://")
    app = create_app(config, Bot(menu(), store), store)
    with TestClient(app) as client:
        app.state.d360 = sandbox.client
        assert client.get("/health").json()["whatsapp"] is True
        for item in events:
            assert client.post(URL, json=item).status_code == 200
    return [body for path, body in sandbox.sent if path == "/v1/messages"]


def test_guest_gets_one_answer_in_the_documented_form() -> None:
    sent = talk(Sandbox(), event("Нас двое, хотим азиатское, до 7 000 ₸"), event("повтор", "m1"))
    assert len(sent) == 1, "a repeated webhook must not spend a message"
    assert sent[0]["to"] == PHONE and sent[0]["messaging_product"] == "whatsapp"
    assert sent[0]["type"] == "interactive" and "*Wok Point*" in sent[0]["interactive"]["body"]["text"]


def test_whole_order_fits_the_sandbox() -> None:
    steps = ("донер из курицы", "нет", "самовывоз", "как можно скорее, картой", "да")
    sent = talk(Sandbox(), *(event(text, f"m{n}") for n, text in enumerate(steps)))
    assert len(sent) == len(steps) and "принят" in json.dumps(sent[-1], ensure_ascii=False)


def test_guest_without_a_shared_number() -> None:
    sent = talk(Sandbox(), event("привет", from_user_id="KZ.123"))
    assert sent[0]["recipient"] == "KZ.123" and "to" not in sent[0]


def test_nothing_is_spent_on_service_words_statuses_and_garbage() -> None:
    status = {"entry": [{"changes": [{"value": {"statuses": [{"id": "x", "status": "read"}]}}]}]}
    assert talk(Sandbox(), event("START"), event("NEW KEY", "m2"), event("  ", "m3"), status, {"entry": 1}, {}) == []


def test_limit_and_errors_are_not_retried(caplog: pytest.LogCaptureFixture) -> None:
    for code in (429, 403, 502):
        assert len(talk(Sandbox(code), event("привет"))) == 1
    assert KEY not in caplog.text and PHONE not in caplog.text and "25 messages" in caplog.text


def test_refused_buttons_become_text_once() -> None:
    sandbox = Sandbox(400)
    sent = talk(sandbox, event("Нас двое, хотим азиатское, до 7 000 ₸"), event("1", "m2"))
    assert [body["type"] for body in sent] == ["interactive", "text", "text"]


def test_voice_message_gets_a_hint() -> None:
    item = event("")
    item["entry"][0]["changes"][0]["value"]["messages"][0] = {"id": "a", "from": PHONE, "type": "audio"}
    assert "текст" in talk(Sandbox(), item)[0]["text"]["body"]


def test_only_the_secret_address_works() -> None:
    config = settings()
    with TestClient(create_app(config, store=Store("sqlite://"))) as client:
        assert client.post(URL, json={}).status_code == 503
        config.d360_api_key = SecretStr(KEY)
        assert client.post(PATH + "guess", json={}).status_code == 403
        assert client.post(URL, content=b"{").status_code == 200
        assert client.post(URL, content=b"a" * (1024 * 1024 + 1)).status_code == 413
    assert KEY not in URL


@pytest.mark.parametrize(("status", "ok"), [(200, True), (401, False)])
def test_webhook_registers_itself(status: int, ok: bool) -> None:
    import asyncio

    sandbox = Sandbox(status)
    assert asyncio.run(sandbox.client.set_webhook("https://bot.example/")) is ok
    assert sandbox.sent == [("/v1/configs/webhook", {"url": "https://bot.example" + URL})]


def test_long_text_is_split_without_buttons() -> None:
    import asyncio

    sandbox = Sandbox()
    asyncio.run(sandbox.client.send_text({"to": PHONE}, "a" * 3000 + "\n" + "b" * 3000, [Button(id="1", title="1")]))
    assert [len(body["text"]["body"]) for _, body in sandbox.sent] == [3000, 3000]


def test_secret_address_stays_out_of_the_logs(caplog: pytest.LogCaptureFixture) -> None:
    import asyncio

    args = ("1.2.3.4", "POST", URL + "?a=1", "1.1", 200)
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert HideQuery().filter(record) and record.getMessage().count(PATH + "[hidden]") == 1
    assert hook_token(KEY) not in record.getMessage()

    refused = {"detail": "x" * 250 + f" bad url https://bot.example{URL}", "key": KEY}
    client = D360Client(KEY, httpx.MockTransport(lambda _: httpx.Response(400, json=refused)))
    asyncio.run(client.set_webhook("https://bot.example"))
    assert "360dialog HTTP 400" in caplog.text
    assert hook_token(KEY)[:8] not in caplog.text and KEY not in caplog.text


def test_phone_numbers_are_masked() -> None:
    assert mask_phone(PHONE) == "••• •• 67"
    assert "1" not in mask_phone("1111")


def test_public_url_comes_from_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://bot.onrender.com")
    assert Settings(_env_file=None).public_url == "https://bot.onrender.com"


@pytest.mark.parametrize(("status", "expected"), [(200, "📍 Адрес: улица Менделеева, 18"), (503, NOT_FOUND)])
def test_a_shared_location_is_read_as_an_address(status: int, expected: str) -> None:
    place = {"ISO3166-2-lvl4": "KZ-15", "road": "улица Менделеева", "house_number": "18"}
    heard: list[str] = []

    class Listener(Bot):
        async def handle_message(self, channel, session_id, text, now, message_id=None, guest=None):  # type: ignore[no-untyped-def]
            heard.append(text)
            return None

    config = settings()
    config.d360_api_key = SecretStr(KEY)
    store = Store("sqlite://")
    app = create_app(config, Listener(menu(), store), store)
    sandbox = Sandbox()
    item = event("")
    message = {"id": "p", "from": PHONE, "type": "location", "location": {"latitude": 50.28, "longitude": 57.2}}
    item["entry"][0]["changes"][0]["value"]["messages"][0] = message
    with TestClient(app) as client:
        app.state.d360 = sandbox.client
        app.state.geocoder = Geocoder(httpx.MockTransport(lambda _: httpx.Response(status, json={"address": place})))
        assert client.post(URL, json=item).status_code == 200
    if status == 200:
        assert heard == [expected]
    else:
        assert [body["text"]["body"] for _, body in sandbox.sent] == [expected] and not heard


def test_a_repeated_voice_note_spends_one_message() -> None:
    item = event("")
    item["entry"][0]["changes"][0]["value"]["messages"][0] = {"id": "a", "from": PHONE, "type": "audio"}
    assert [body["text"]["body"] for body in talk(Sandbox(), item, item)] == [TEXT_ONLY]
