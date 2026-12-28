"""Orders that the developers made through the live web chat must not count as guests' orders."""

from datetime import UTC, datetime, timedelta

from app.domain import Event, Reply, SessionState
from app.store import REHEARSAL_STARTS, REHEARSAL_UNTIL, Store

INSIDE = datetime(2026, 12, 28, 11, 23, 30, tzinfo=UTC)


def talk(store: Store, sid: str, text: str, at: datetime, channel: str = "web") -> None:
    store.claim_message(f"{sid}{at}", sid, channel, text, at)  # type: ignore[arg-type]
    state = SessionState(session_id=sid)
    reply = Reply(kind="question", lang="ru", text="?")
    store.save_turn(channel, state, reply, None, at, [Event(kind="request")])  # type: ignore[arg-type]


def marks(store: Store) -> dict[str, bool]:
    return {event.session_id: event.is_test for event in store.events()}


def test_only_the_rehearsal_talks_are_marked_and_nothing_is_deleted() -> None:
    store = Store("sqlite://")
    talk(store, "web:rehearsal", REHEARSAL_STARTS[0], INSIDE)
    talk(store, "web:guest", "донер", INSIDE)
    talk(store, "web:later", REHEARSAL_STARTS[0], REHEARSAL_UNTIL + timedelta(hours=1))
    talk(store, "wa:77010000000", REHEARSAL_STARTS[0], INSIDE, "whatsapp")
    for _ in range(2):  # every start of the service runs it
        store.hide_rehearsal()
    assert marks(store) == {"web:rehearsal": True, "web:guest": False, "web:later": False, "wa:77010000000": False}
