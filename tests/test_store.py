import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.domain import Event, Quote, Reply, SessionState, SlotInfo
from app.store import Store
from tests.helpers import NOW


def test_claim() -> None:
    store = Store("sqlite://")
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda _: store.claim_message("id", "s", "web", "hi", NOW), range(12))) == 1
    assert store.load_state("s") is None


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_turn(tmp_path: Path, backend: str) -> None:
    url = f"sqlite:///{tmp_path.as_posix()}/sub/test.db"
    if backend == "postgres":
        url = os.environ.get("TEST_POSTGRES_URL", "")
        if not url:
            pytest.skip("runs in CI, needs an empty database in TEST_POSTGRES_URL")
    store = Store(url)
    assert store.claim_message("m", "web:test:s", "web", "hi", NOW)
    assert not store.claim_message("m", "web:test:s", "web", "hi", NOW)
    state = SessionState(session_id="web:test:s")
    quote = Quote(
        id="q",
        restaurant="Friday",
        lines=[],
        total=0,
        delivery=None,
        address=None,
        payment="cash",
        slot=SlotInfo(fulfilment="pickup", at=NOW, adjusted=False),
    )
    reply = Reply(kind="confirmed", lang="ru")
    event = Event(kind="order_confirmed")

    def save(_: int) -> int | None:
        return store.save_turn("web", state, reply, quote, NOW, [event])

    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(save, range(4))) == [1001] * 4
    loaded = store.load_state(state.session_id)
    assert loaded and loaded.last_order_number == 1001
    assert store.set_order_status(1001, "accepted")
    assert not store.set_order_status(2000, "accepted")
    (row,) = store.orders()
    assert row.status == "accepted" and row.is_test and row.quote == quote and row.created_at == NOW
    (saved,) = store.events(NOW)
    assert saved.is_test and saved.event == event
    assert not store.events(NOW + timedelta(seconds=1))
    store.engine.dispose()


def test_failed_turn_rolls_back() -> None:
    store = Store("sqlite://")
    with store.engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER fail BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'failed'); END"
        )
    with pytest.raises(sa.exc.IntegrityError):
        store.save_turn(
            "web", SessionState(session_id="s"), Reply(kind="info", lang="ru"), None, NOW, [Event(kind="request")]
        )
    assert store.load_state("s") is None
    with store.engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT count(*) FROM messages").scalar_one() == 0
