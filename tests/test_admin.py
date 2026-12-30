from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.channels.admin import COOKIE, LOGOS, MAX_FAILURES, MAX_FAILURES_TOGETHER, PHOTOS, Sessions, _order, _photo
from app.demand import ENOUGH_ORDERS, analytics, period_start
from app.domain import TZ, Event
from app.main import create_app
from app.service import Bot
from app.store import Store
from tests.helpers import menu
from tests.test_web import settings

PHONE = "77081234567"
OWNER = "owner-test-password"
ORDER = ("донер из курицы", "да", "доставка", "город, ул. Примерная 5, кв 12", "как можно скорее, картой", "да")


@pytest.fixture
def client() -> Iterator[TestClient]:
    config = settings()
    config.panel_password = SecretStr(OWNER)
    store = Store("sqlite://")
    with TestClient(create_app(config, Bot(menu(), store), store)) as opened:
        yield opened


def sign_in(client: TestClient, login: str = "админ", password: str = OWNER) -> int:
    return int(client.post("/api/admin/login", json={"login": login, "password": password}).status_code)


def order(client: TestClient, sid: str = "web:1", channel: str = "web") -> None:
    import asyncio

    # The clock is fixed inside opening hours, the panel counts by the real one.
    now = datetime.now(TZ).replace(hour=13, minute=0)
    for text in ORDER:
        asyncio.run(client.app.state.bot.handle_message(channel, sid, text, now))  # type: ignore[attr-defined]


def data(client: TestClient, query: str = "") -> dict[str, Any]:
    response = client.get("/api/admin/data" + query)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return dict(response.json())


def test_panel_is_closed_without_a_password(client: TestClient) -> None:
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"
    assert client.get("/api/admin/data").status_code == 401
    assert client.post("/api/admin/orders/1001/status", json={"status": "accepted"}).status_code == 401
    assert sign_in(client, password="112") == 401 and sign_in(client, login="гость") == 401
    client.cookies.set(COOKIE, "9999999999.00")
    assert client.get("/api/admin/data").status_code == 401


@pytest.mark.parametrize("login", ["админ", " Админ ", "admin"])
def test_sign_in_and_out(client: TestClient, login: str) -> None:
    assert "Пароль" in client.get("/admin/login").text
    response = client.post("/api/admin/login", json={"login": login, "password": "111"})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert "Заказы" in client.get("/admin").text
    client.post("/api/admin/logout", json={})
    assert client.get("/api/admin/data").status_code == 401


def test_guessing_is_limited(client: TestClient) -> None:
    assert [sign_in(client, password="0") for _ in range(MAX_FAILURES)] == [401] * MAX_FAILURES
    assert sign_in(client) == 429


def test_guessing_from_changing_addresses_is_limited_too() -> None:
    sessions = Sessions()
    for number in range(MAX_FAILURES_TOGETHER):
        assert not sessions.blocked(f"10.0.0.{number}")
        sessions.failed(f"10.0.0.{number}")
    assert sessions.blocked("10.0.1.1")


@pytest.mark.parametrize(("password", "expected"), [("111", 200), ("own password", 429)])
def test_strangers_cannot_lock_the_owner_out_of_the_demo(client: TestClient, password: str, expected: int) -> None:
    client.app.state.settings.panel_password = SecretStr(password)  # type: ignore[attr-defined]
    for number in range(MAX_FAILURES_TOGETHER):
        client.app.state.admin.failed(f"10.0.0.{number}")  # type: ignore[attr-defined]
    assert sign_in(client, password=password) == expected


def test_old_failures_are_dropped_without_the_shared_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = Sessions()
    monkeypatch.setattr("app.channels.admin.monotonic", lambda: 0.0)
    sessions.failed("10.0.0.1")
    monkeypatch.setattr("app.channels.admin.monotonic", lambda: 10_000.0)
    sessions.blocked("10.0.0.2", together=False)
    assert not sessions.failures.get("*")


def test_a_copied_cookie_stops_working_after_sign_out(client: TestClient) -> None:
    sign_in(client)
    copy = client.cookies[COOKIE]
    client.post("/api/admin/logout", json={})
    client.cookies.set(COOKIE, copy)
    assert client.get("/api/admin/data").status_code == 401


def test_orders_and_dishes_have_real_pictures(client: TestClient) -> None:
    order(client)
    sign_in(client)
    shown = data(client)
    first = shown["orders"][0]
    for url in (first["logo"], first["lines"][0]["photo"], shown["analytics"]["sold"][0]["photo"]):
        picture = client.get(url)
        assert picture.status_code == 200 and picture.content[8:12] == b"WEBP" and len(picture.content) < 40_000
    known = {item.id for item in menu().items}
    assert known >= PHOTOS and len(PHOTOS) > 700
    for restaurant in menu().restaurants:
        assert client.get(f"/static/restaurants/{LOGOS[restaurant.name]}.webp").status_code == 200
    assert _photo("no such dish") is None


def test_wrong_order_number(client: TestClient) -> None:
    sign_in(client)
    for number in (0, 2**31, 10**30):
        assert client.post(f"/api/admin/orders/{number}/status", json={"status": "accepted"}).status_code == 422
    assert client.post("/api/admin/orders/9999/status", json={"status": "accepted"}).status_code == 409


def test_many_test_orders_do_not_push_out_a_real_one(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.channels.admin.MAX_ORDERS", 2)
    monkeypatch.setattr("app.channels.admin.SHOWN_ORDERS", 1)
    order(client)
    for number in range(3):
        order(client, f"web:test:{number}")
    sign_in(client)
    shown = data(client)
    assert [row["number"] for row in shown["orders"]] == [1001] and shown["test_orders"] == 3
    assert data(client, "?tests=true")["more_orders"] == 1


def test_order_moves_through_its_statuses(client: TestClient) -> None:
    order(client)
    sign_in(client)
    shown = data(client)["orders"][0]
    assert shown["number"] == 1001 and shown["next"] == ["accepted", "cancelled"]
    assert shown["total"] == sum(line["amount"] for line in shown["lines"])
    assert shown["lines"][0]["portion"] == "490\u00a0г"
    url = "/api/admin/orders/1001/status"
    assert client.post(url, json={"status": "handed_over"}).status_code == 409
    for status in ("accepted", "cooking", "handed_over"):
        assert client.post(url, json={"status": status}).status_code == 200
    assert data(client)["orders"][0]["next"] == []
    assert client.post(url, json={"status": "cancelled"}).status_code == 409
    assert client.post(url, json={"status": "new"}).status_code == 422


def test_both_panels_share_the_history(client: TestClient) -> None:
    order(client)
    sign_in(client)
    store: Store = client.app.state.store  # type: ignore[attr-defined]
    url = "/api/admin/orders/1001/status"
    client.post(url, json={"status": "accepted"})
    assert store.transition(1001, "accepted", "cooking", datetime.now(TZ))
    assert client.post(url, json={"status": "accepted"}).status_code == 409
    client.post(url, json={"status": "handed_over"})
    _, log = store.details(store.orders()[0])
    assert [step["status"] for step in log] == ["new", "accepted", "cooking", "handed_over"]


def test_guest_data_is_hidden_with_the_demo_password(client: TestClient) -> None:
    order(client, "wa:" + PHONE, "whatsapp")
    sign_in(client, password="111")
    answer = client.get("/api/admin/data").text
    assert PHONE not in answer and "Примерная" not in answer and "67" in answer
    assert data(client)["orders"][0]["address_hidden"]

    row = client.app.state.store.orders()[0]  # type: ignore[attr-defined]
    row.quote.operator_notes = [f"Аллергия, звонить +7 708 123-45-67 или {PHONE}"]
    hidden = _order(row, True)["notes"][0]
    assert hidden.startswith("Аллергия") and "708" not in hidden
    assert PHONE in _order(row, False)["notes"][0]

    assert sign_in(client) == 200  # the owner's own password shows the address
    assert "Примерная" in data(client)["orders"][0]["address"]


def test_test_orders_are_shown_on_request(client: TestClient) -> None:
    order(client, "web:test:1")
    sign_in(client)
    hidden = data(client)
    assert hidden["orders"] == [] and hidden["test_orders"] == 1 and hidden["analytics"]["average"] is None
    assert len(data(client, "?tests=true")["orders"]) == 1
    assert client.get("/api/admin/data?days=5").status_code == 422


def test_numbers_come_from_orders_and_events(client: TestClient) -> None:
    order(client)
    order(client, "web:2")
    sign_in(client)
    client.post("/api/admin/orders/1002/status", json={"status": "cancelled"})
    found = data(client)
    numbers, kept = found["analytics"], found["orders"][1]
    assert numbers["orders"] == 1 and numbers["revenue"] == numbers["average"] == kept["total"]
    assert numbers["new"] == 1 and numbers["upsell"] == {"offered": 2, "accepted": 2}
    assert numbers["reached"] == {"talks": 2, "ordered": 2}
    assert sum(row["count"] for row in numbers["sold"]) == sum(line["qty"] for line in kept["lines"])
    assert numbers["unsold"] is None, f"less than {ENOUGH_ORDERS} orders say nothing"


def test_what_guests_ask_and_do_not_find(client: TestClient) -> None:
    import asyncio

    for sid in ("web:1", "web:2"):
        for text in ("Хочу пиццу с ананасами из Sarqyt", "хотим азиатское, нас двое"):
            asyncio.run(client.app.state.bot.handle_message("web", sid, text, datetime.now(TZ)))  # type: ignore[attr-defined]
    sign_in(client)
    numbers = data(client)["analytics"]
    assert {"name": "Азиатская кухня", "count": 2} in numbers["asked"]
    assert numbers["missing"][0]["count"] == 2 and "ананас" in numbers["missing"][0]["name"]


def test_empty_numbers_and_the_period() -> None:
    numbers = analytics([], [], menu())
    assert numbers["revenue"] == 0 and numbers["average"] is None and numbers["asked"] == []
    now = datetime(2026, 12, 28, 13, tzinfo=TZ)
    assert period_start(now, 1) == now.replace(hour=0)
    assert period_start(now, 7) == now.replace(hour=0) - timedelta(days=6)
    assert Event(kind="not_found").word is None


@pytest.mark.parametrize("page", ["admin", "login"])
def test_pages_are_square_white_and_safe(page: str) -> None:
    from app.config import ROOT

    html = (ROOT / f"app/static/{page}.html").read_text(encoding="utf-8")
    css = (ROOT / "app/static/admin.css").read_text(encoding="utf-8")
    assert "innerHTML" not in html and "/static/admin.css" in html and 'class="flow"' in html
    assert "backdrop-filter" in css and "/static/avatar.svg" in html
    assert "border-radius:0" in css and "--page:#FFFFFF" in css and "prefers-reduced-motion" in css


def test_quoted_guest_words_are_hidden_with_the_demo_password() -> None:
    from app.channels.admin import _note

    assert _note("Просьба гостя: позовите Айгуль", True) == "Просьба гостя скрыта"
    assert _note("Просьба гостя: без лука", False) == "Просьба гостя: без лука"


def own_panel(client: TestClient) -> None:
    client.app.state.settings.panel_password = SecretStr(OWNER)  # type: ignore[attr-defined]


def move(client: TestClient, number: int, status: str = "accepted") -> int:
    return int(client.post(f"/api/admin/orders/{number}/status", json={"status": status}).status_code)


@pytest.mark.parametrize("owner_set", [False, True])
def test_the_published_password_only_watches_and_sees_nothing_private(client: TestClient, owner_set: bool) -> None:
    order(client)
    if owner_set:
        own_panel(client)
    else:
        client.app.state.settings.panel_password = SecretStr("111")  # type: ignore[attr-defined]
    assert sign_in(client, password="111") == 200
    seen = data(client)
    shown = seen["orders"][0]
    assert seen["role"] == "observer" and shown["next"] == [] and shown["address"] is None
    assert move(client, shown["number"]) == 403
    assert data(client)["orders"][0]["status"] == "new"


def test_the_owner_moves_orders_and_a_stale_move_is_refused(client: TestClient) -> None:
    order(client)
    own_panel(client)
    assert sign_in(client, password=OWNER) == 200
    seen = data(client)
    number = seen["orders"][0]["number"]
    assert seen["role"] == "operator" and seen["orders"][0]["address"]
    assert move(client, number) == 200 and move(client, number) == 409
    client.post("/api/admin/logout", json={})
    assert move(client, number, "cooking") == 401


def test_the_role_cannot_be_chosen_by_the_client(client: TestClient) -> None:
    sign_in(client, password="111")
    cookie = client.cookies[COOKIE]
    client.cookies.clear()
    client.cookies.set(COOKIE, cookie.replace("observer", "operator"))
    assert client.get("/api/admin/data").status_code == 401


def test_the_watcher_does_not_read_a_guest_s_own_words_in_the_demand_lists(client: TestClient) -> None:
    import asyncio

    for text in ("есть ли у таксима Айгуль Сериковна", "есть ли пицца с ананасами в Sarqyt"):
        asyncio.run(client.app.state.bot.handle_message("web", f"web:{text}", text, datetime.now(TZ)))  # type: ignore[attr-defined]
    sign_in(client, password="111")
    seen = client.get("/api/admin/data").text.lower()
    assert "сериковна" not in seen and "пицца с ананасами" in seen


@pytest.mark.parametrize(
    ("note", "shown"),
    [
        ("Гость просит связаться с оператором", "Гость просит связаться с оператором"),
        ("Аллергия: орехи", "Аллергия: орехи"),
        ("Аллергия: на то что ела Айгуль", "Аллергия: уточнить у гостя"),
        ("плов: без лук", "плов: без лук"),
        ("Просьба гостя: позвоните Айгуль", "Просьба гостя скрыта"),
        ("что-то о Сериковне", "Примечание скрыто"),
    ],
)
def test_the_watcher_sees_only_known_words_in_notes(note: str, shown: str) -> None:
    from app.channels.admin import _note

    assert _note(note, True) == shown and _note(note, False) == note


@pytest.mark.parametrize(("name", "public"), [("пицца с ананасами", True), ("пицца для айгуль", False), ("kfc", True)])
def test_a_demand_row_is_public_only_when_every_word_is_known(name: str, public: bool) -> None:
    from app.channels.admin import _public

    assert _public(name) is public


def test_the_watcher_is_told_how_many_requests_are_hidden(client: TestClient) -> None:
    import asyncio

    for number, text in enumerate(("донер с осьминогом из таксима", "суп из акулы у саркыт")):
        asyncio.run(client.app.state.bot.handle_message("web", f"web:{number}", text, datetime.now(TZ)))  # type: ignore[attr-defined]
    sign_in(client, password="111")
    rows = data(client)["analytics"]["missing"]
    assert rows == [{"name": "другие запросы: названия видит оператор", "count": 2}]
