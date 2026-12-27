from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from secrets import token_hex

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.domain import TZ, SessionState
from app.main import create_app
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
            return c.patch(
                path + "/status?period=all", headers=HEAD, json={"status": status, "expected": old}
            ).status_code

        assert move("cooking", "new") == 409
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(lambda _: move("accepted", "new"), range(2))) == [200, 409]
        assert move("cooking", "accepted") == 200
        assert move("handed_over", "cooking") == 200
        assert move("cancelled", "handed_over") == 409
        assert len(c.get(path + "?period=all").json()["history"]) == 4
        assert c.post("/api/logout", headers=HEAD).is_success
        assert c.get(path).status_code == 401
