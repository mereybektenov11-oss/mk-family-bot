from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from secrets import token_hex

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.domain import TZ, SessionState
from app.main import create_app
from app.phones import mask_numbers
from app.store import Store
from tests.helpers import cart_chat

HEAD = {"origin": "http://testserver", "x-dashboard": "1"}
KEY = token_hex()


def client(store: Store, key: str = KEY) -> TestClient:
    return TestClient(
        create_app(
            settings=Settings(_env_file=None, dashboard_password=SecretStr(key), llm_provider="none"), store=store
        )
    )


def seed(db: Store, sid: str, now: datetime) -> int:
    c = cart_chat(("MK439", 2), fulfilment="pickup", payment="cash", time={"asap": True})
    c.state.session_id = sid
    c.say("оформить")
    reply = c.say("подтверждаю")
    db.claim_message(sid, sid, "whatsapp", "<script>", now)
    number = db.save_turn("whatsapp", SessionState(session_id=sid), reply, c.orders[0], now)
    assert number
    return number


def test_auth() -> None:
    db = Store("sqlite://")
    with client(db, "") as c:
        assert c.post("/api/login", headers=HEAD, json={"password": KEY}).status_code == 503
    with client(db) as c:
        for path in ("orders", "orders/1001", "analytics", "insights", "products"):
            assert c.get("/api/" + path).status_code == 401
        assert c.patch("/api/orders/1001/status", json={}).status_code == 401
        assert c.post("/api/login", json={"password": KEY}).status_code == 403
        c.cookies.set("owner", "forged")
        assert c.get("/api/orders").status_code == 401
        from app.dashboard import sign

        c.cookies.clear()
        c.cookies.set("owner", sign(KEY.encode(), 1))
        assert c.get("/api/orders").status_code == 401
        for _ in range(10):
            assert c.post("/api/login", headers=HEAD, json={"password": ""}).status_code == 401
        assert c.post("/api/login", headers=HEAD, json={"password": KEY}).status_code == 429


def test_queue() -> None:
    db = Store("sqlite://")
    with client(db) as c:
        assert c.post("/api/login", headers=HEAD, json={"password": KEY}).is_success
        assert c.get("/api/analytics").json()["average"] is None
        now = datetime.now(TZ) - timedelta(seconds=1)
        n = seed(db, "wa:test:70000000042", now)
        assert c.get("/api/orders?tests=hide&period=all").json()["orders"] == []
        assert c.get("/api/orders?period=all").json()["orders"][0]["is_test"]
        path = f"/api/orders/{n}"
        data = c.get(path + "?period=all").json()
        assert data["messages"] == ["<script>"] and data["phone"].endswith("42")
        assert "70000000042" not in str(data)

        def move(status: str, old: str) -> int:
            body = {"status": status, "expected": old}
            return int(c.patch(path + "/status?period=all", headers=HEAD, json=body).status_code)

        assert move("cooking", "new") == 409
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(lambda _: move("accepted", "new"), range(2))) == [200, 409]
        assert move("cooking", "accepted") == 200
        assert move("handed_over", "cooking") == 200
        assert move("cancelled", "handed_over") == 409
        assert len(c.get(path + "?period=all").json()["history"]) == 4
        assert c.post("/api/logout", headers=HEAD).is_success
        assert c.get(path).status_code == 401


def test_an_unaccepted_order_of_yesterday_is_not_lost() -> None:
    db = Store("sqlite://")
    with client(db) as c:
        assert c.post("/api/login", headers=HEAD, json={"password": KEY}).is_success
        n = seed(db, "wa:test:70000000042", datetime.now(TZ) - timedelta(days=1, seconds=1))
        today = c.get("/api/orders").json()
        assert today["orders"] == [] and today["forgotten"] == 1
        assert c.get("/api/orders?restaurant=Taksim Fast Food").json()["forgotten"] == 0
        assert c.get("/api/orders?period=all").json()["forgotten"] == 0
        assert db.transition(n, "new", "cancelled", datetime.now(TZ))
        assert c.get("/api/orders").json()["forgotten"] == 0
        report = c.get("/api/analytics?period=all").json()
        assert report["hours"] == {} and report["days"] == {} and report["converted"] == 0
        assert report["unsold_total"] is None


def test_typed_phones_are_masked() -> None:
    for text in ("87011234567", "8.701.123.45.67", "8–701–123–45–67", "+7\u00a0701\u00a0123\u00a045\u00a067"):
        assert mask_numbers(f"тел {text}, кв 3") == "тел ••• •• 67, кв 3"
    assert mask_numbers("Абая 15, кв 3, 12 990 ₸") == "Абая 15, кв 3, 12 990 ₸"


def test_a_long_talk_still_opens_and_hides_typed_phones() -> None:
    db = Store("sqlite://")
    with client(db) as c:
        assert c.post("/api/login", headers=HEAD, json={"password": KEY}).is_success
        now, sid = datetime.now(TZ) - timedelta(seconds=1), "wa:test:70000000042"
        for k in range(210):
            db.claim_message(f"m{k}", sid, "whatsapp", f"Абая 15, тел +7 (701) 123-45-{k % 90 + 10}", now)
        n = seed(db, sid, now)
        data = c.get(f"/api/orders/{n}?period=all").json()
        assert len(data["messages"]) == 200
        assert "701" not in str(data["messages"]) and data["messages"][0].startswith("Абая 15")


def test_a_body_without_a_length_is_refused_before_the_login_check() -> None:
    with client(Store("sqlite://")) as c:
        for method in ("POST", "PATCH", "PUT", "DELETE"):
            assert c.request(method, "/api/orders/1001/status", content=iter([b"x"])).status_code == 411


JURY = token_hex()


def jury_client(store: Store, owner_key: str = KEY) -> TestClient:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr(owner_key),
        dashboard_jury_password=SecretStr(JURY),
        llm_provider="none",
    )
    return TestClient(create_app(settings=settings, store=store))


def test_the_jury_sees_only_test_orders_without_personal_details() -> None:
    db = Store("sqlite://")
    now = datetime.now(TZ) - timedelta(seconds=5)
    real, test = seed(db, "wa:77010000001", now), seed(db, "web:test:1", now)
    c = cart_chat(
        ("MK439", 2), fulfilment="delivery", zone="city", address="Абая 15", payment="cash", time={"asap": True}
    )
    c.state.session_id = "web:test:2"
    c.say("оформить")
    c.say("да, предупредите повара, что это для Айгуль")
    db.claim_message("m2", "web:test:2", "web", "меня зовут Айгуль, Абая 15", now)
    c.say("да")
    order = c.orders[0]
    private = db.save_turn("web", c.state, c.say("спасибо"), order, now)
    with jury_client(db) as web:
        assert web.post("/api/login", headers=HEAD, json={"password": JURY}).status_code == 200
        listed = web.get("/api/orders?period=all&tests=hide").json()
        assert {o["number"] for o in listed["orders"]} == {test, private} and listed["role"] == "jury"
        assert web.get(f"/api/orders/{real}?period=all").status_code == 404
        card = web.get(f"/api/orders/{private}?period=all")
        assert card.json()["address"] == "скрыт" and card.json()["messages"] == []
        assert "Айгуль" not in card.text and "Абая" not in card.text
        for name in ("analytics", "products", "insights"):
            assert web.get(f"/api/{name}?period=all&tests=hide").json()["sample_size"] == 2
        body = {"expected": "new", "status": "cancelled"}
        for number in (real, test):
            assert web.patch(f"/api/orders/{number}/status?period=all", headers=HEAD, json=body).status_code == 403
        assert all(o.status == "new" for o in db.orders())
        assert web.post("/api/logout", headers=HEAD).status_code == 200


def test_the_jury_cannot_sign_the_cookie_of_the_owner() -> None:
    from time import time

    from app.dashboard import sign

    db = Store("sqlite://")
    number = seed(db, "wa:77010000001", datetime.now(TZ))
    with jury_client(db) as web:
        web.cookies.set("owner", sign(JURY.encode(), int(time()) + 100, "owner"))
        assert web.get("/api/orders").status_code == 401
    with jury_client(db, "") as web:  # the owner has no password: the jury still can look
        assert web.post("/api/login", headers=HEAD, json={"password": ""}).status_code == 401
        assert web.post("/api/login", headers=HEAD, json={"password": JURY}).json() == {"ok": True}
    with jury_client(db, JURY) as web:  # equal passwords give the smaller rights
        web.post("/api/login", headers=HEAD, json={"password": JURY})
        assert web.get(f"/api/orders/{number}").status_code == 404
        web.cookies.clear()
        web.cookies.set("owner", sign(JURY.encode(), int(time()) + 100, "owner"))
        assert web.get("/api/orders").status_code == 401
    from app.dashboard import known_allergy

    assert known_allergy("Аллергия: рыба") == "Аллергия: рыба"
    assert known_allergy("Аллергия: 87010000001") == "Аллергия: указана гостем"
