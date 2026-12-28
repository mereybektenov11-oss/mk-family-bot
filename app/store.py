"""SQLite or Postgres through SQLAlchemy Core. Task D."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from app import memory
from app.domain import TZ, Channel, Event, Lang, OrderStatus, Quote, Reply, SessionState


class OrderRow(BaseModel):
    number: int
    session_id: str
    channel: Channel
    lang: Lang
    status: OrderStatus
    quote: Quote
    is_test: bool
    created_at: datetime
    updated_at: datetime


class EventRow(BaseModel):
    session_id: str
    channel: Channel
    is_test: bool
    event: Event
    at: datetime


class DeliveryStatus(BaseModel):
    """A WhatsApp `statuses` entry. The phone is already masked."""

    message_id: str
    status: str
    recipient_masked: str
    error_code: int | None = None
    error_text: str | None = None
    at: datetime


metadata = sa.MetaData()


def session_columns() -> list[sa.Column[Any]]:
    return [sa.Column("session_id", sa.Text, nullable=False), sa.Column("channel", sa.Text, nullable=False)]


sessions = sa.Table(
    "sessions",
    metadata,
    sa.Column("session_id", sa.Text, primary_key=True),
    sa.Column("channel", sa.Text),
    sa.Column("state", sa.Text),
    sa.Column("updated_at", sa.DateTime),
)
messages = sa.Table(
    "messages",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("message_id", sa.Text, unique=True),
    *session_columns(),
    sa.Column("direction", sa.Text),
    sa.Column("kind", sa.Text),
    sa.Column("text", sa.Text),
    sa.Column("created_at", sa.DateTime),
)
orders = sa.Table(
    "orders",
    metadata,
    sa.Column("number", sa.Integer, primary_key=True, autoincrement=True),
    *session_columns(),
    sa.Column("lang", sa.Text),
    sa.Column("status", sa.Text),
    sa.Column("quote_id", sa.Text, unique=True),
    sa.Column("quote", sa.Text),
    sa.Column("is_test", sa.Boolean),
    sa.Column("created_at", sa.DateTime),
    sa.Column("updated_at", sa.DateTime),
    sqlite_autoincrement=True,
)
events_table = sa.Table(
    "events",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    *session_columns(),
    sa.Column("is_test", sa.Boolean),
    sa.Column("kind", sa.Text),
    sa.Column("payload", sa.Text),
    sa.Column("at", sa.DateTime),
)
statuses = sa.Table(
    "delivery_statuses",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("message_id", sa.Text),
    sa.Column("status", sa.Text),
    sa.Column("recipient_masked", sa.Text),
    sa.Column("error_code", sa.Integer),
    sa.Column("error_text", sa.Text),
    sa.Column("at", sa.DateTime),
)

OFFSET = 1000
# 28.12.2026 the developers filled the live panel through the web chat without the test mark. Those talks are
# marked as tests: they leave the numbers, stay under "test orders" and are never deleted.
REHEARSAL_FROM = datetime(2026, 12, 28, 11, 22, 50, tzinfo=UTC)
REHEARSAL_UNTIL = datetime(2026, 12, 28, 11, 24, 30, tzinfo=UTC)
REHEARSAL_ORDERS = range(1011, 1023)
REHEARSAL_STARTS = (  # the first words of the talks that ended without an order
    "Хочу пиццу с ананасами из Sarqyt",
    "хотим азиатское, нас двое, до 10000",
    "суши с угрём есть?",
    "менемен с сыром из Cakes&Bakes",
)

guests = sa.Table(
    "guests",
    metadata,
    sa.Column("code", sa.Text, primary_key=True),
    sa.Column("profile", sa.Text, nullable=False),
    sa.Column("created_at", sa.DateTime),
)

history = sa.Table(
    "order_history",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("number", sa.Integer, nullable=False, index=True),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("at", sa.DateTime, nullable=False),
)


class SampleOverflow(Exception):
    """A partial report would be misleading."""


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def _local(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC).astimezone(TZ)


class Store:
    def __init__(self, database_url: str) -> None:
        """Creates tables if missing. "sqlite://" is an in-memory database (tests)."""
        try:
            url = sa.make_url(database_url)
            if url.drivername in ("postgres", "postgresql"):
                url = url.set(drivername="postgresql+psycopg")
            # A free Postgres may restart: check a pooled connection before using it.
            options: dict[str, Any] = {"hide_parameters": True, "pool_pre_ping": True}
            is_sqlite = url.get_backend_name() == "sqlite"
            memory = is_sqlite and url.database in (None, "", ":memory:")
            self._lock = Lock() if memory else nullcontext()
            if is_sqlite:
                options["connect_args"] = {"check_same_thread": False, "timeout": 15}
                if memory:
                    options["poolclass"] = StaticPool
                elif url.database:
                    Path(url.database).parent.mkdir(parents=True, exist_ok=True)
            self.engine = sa.create_engine(url, **options)
            if is_sqlite and not memory:
                with self.engine.connect() as conn:
                    conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            metadata.create_all(self.engine)
        except Exception as exc:  # the driver's message may contain the URL with its password
            raise RuntimeError(f"Database initialization failed: {type(exc).__name__}") from None

    def claim_message(self, message_id: str, session_id: str, channel: Channel, text: str, now: datetime) -> bool:
        """Save an inbound message. False when this message_id was already claimed (webhook retry)."""
        try:
            with self._lock, self.engine.begin() as conn:
                conn.execute(
                    messages.insert().values(
                        message_id=message_id,
                        session_id=session_id,
                        channel=channel,
                        direction="in",
                        kind="text",
                        text=memory.hidden(text),
                        created_at=_utc(now),
                    )
                )
        except IntegrityError:
            return False
        return True

    def create_guest(self, now: datetime) -> str:
        code = memory.new_code()
        with self._lock, self.engine.begin() as conn:
            conn.execute(guests.insert().values(code=code, profile="{}", created_at=_utc(now)))
        return code

    def load_guest(self, code: str) -> memory.Profile | None:
        """None: no such code. An empty dict: the guest asked to forget everything."""
        with self._lock, self.engine.connect() as conn:
            data = conn.scalar(sa.select(guests.c.profile).where(guests.c.code == code))
        return None if data is None else dict(json.loads(data))

    def save_guest(self, code: str, profile: memory.Profile) -> None:
        with self._lock, self.engine.begin() as conn:
            conn.execute(guests.update().where(guests.c.code == code).values(profile=json.dumps(profile)))

    def load_state(self, session_id: str) -> SessionState | None:
        with self._lock, self.engine.connect() as conn:
            data = conn.scalar(sa.select(sessions.c.state).where(sessions.c.session_id == session_id))
            return SessionState.model_validate_json(data) if data else None

    def save_turn(
        self,
        channel: Channel,
        state: SessionState,
        reply: Reply,
        order: Quote | None,
        now: datetime,
        events: Sequence[Event] = (),
    ) -> int | None:
        """Save the state, the reply, the events and the new order in ONE transaction.

        Rows of a session whose id contains ":test:" are marked is_test.

        Returns the order number; a repeated quote id returns the existing number, no second order.
        The number is also written into the stored state (last_order_number).
        """
        sid = state.session_id
        is_test = ":test:" in sid
        at = _utc(now)
        number = None
        with self._lock, self.engine.begin() as conn:
            make_insert = sqlite.insert if conn.dialect.name == "sqlite" else postgresql.insert
            repeated = False
            if order:
                insert = make_insert(orders).values(
                    session_id=sid,
                    channel=channel,
                    lang=state.lang,
                    status="new",
                    quote_id=order.id,
                    quote=order.model_dump_json(),
                    is_test=is_test,
                    created_at=at,
                    updated_at=at,
                )
                # RETURNING gives no row on a conflict. `rowcount` is not reliable here on Postgres.
                unique = insert.on_conflict_do_nothing(index_elements=["quote_id"]).returning(orders.c.number)
                repeated = conn.execute(unique).scalar_one_or_none() is None
                key = conn.execute(sa.select(orders.c.number).where(orders.c.quote_id == order.id)).scalar_one()
                number = int(key) + OFFSET
                state = state.model_copy(update={"last_order_number": number})
            values = {"channel": channel, "state": state.model_dump_json(), "updated_at": at}
            upsert = make_insert(sessions).values(session_id=sid, **values)
            conn.execute(upsert.on_conflict_do_update(index_elements=["session_id"], set_=values))
            conn.execute(
                messages.insert().values(
                    session_id=sid,
                    channel=channel,
                    direction="out",
                    kind=reply.kind,
                    text=memory.hidden(reply.text),
                    created_at=at,
                )
            )
            for event in events:
                if repeated and event.kind == "order_confirmed":
                    continue
                conn.execute(
                    events_table.insert().values(
                        session_id=sid,
                        channel=channel,
                        is_test=is_test,
                        kind=event.kind,
                        payload=event.model_dump_json(),
                        at=at,
                    )
                )
        return number

    def orders(self, limit: int = 100, since: datetime | None = None, tests: bool = True) -> list[OrderRow]:
        query = orders.select().order_by(orders.c.number.desc()).limit(limit)
        if since:
            query = query.where(orders.c.created_at >= _utc(since))
        if not tests:
            query = query.where(orders.c.is_test.is_(False))
        with self._lock, self.engine.connect() as conn:
            rows = conn.execute(query)
            return [
                OrderRow.model_validate(
                    dict(row._mapping)
                    | {
                        "number": row.number + OFFSET,
                        "quote": Quote.model_validate_json(row.quote),
                        "created_at": _local(row.created_at),
                        "updated_at": _local(row.updated_at),
                    }
                )
                for row in rows
            ]

    def hide_rehearsal(self) -> None:
        """Marks the developers' talks on the live service as tests. Safe to run at every start."""
        window = (_utc(REHEARSAL_FROM), _utc(REHEARSAL_UNTIL))
        ordered = sa.select(orders.c.session_id).where(
            orders.c.channel == "web",
            orders.c.created_at.between(*window),
            orders.c.number.in_([number - OFFSET for number in REHEARSAL_ORDERS]),
        )
        said = sa.select(messages.c.session_id, messages.c.text).where(
            messages.c.channel == "web", messages.c.direction == "in", messages.c.created_at.between(*window)
        )
        with self._lock, self.engine.begin() as conn:
            first: dict[str, str] = {}
            for row in conn.execute(said.order_by(messages.c.id)):
                first.setdefault(row.session_id, row.text)
            ids = set(conn.scalars(ordered)) | {sid for sid, text in first.items() if text in REHEARSAL_STARTS}
            if not ids:
                return
            for table in (orders, events_table):
                done = conn.execute(table.update().where(table.c.session_id.in_(ids)).values(is_test=True))
                logging.getLogger(__name__).warning("Developer talks marked as tests: %s %s", done.rowcount, table.name)

    def count_test_orders(self, since: datetime) -> int:
        query = sa.select(sa.func.count()).where(orders.c.created_at >= _utc(since), orders.c.is_test.is_(True))
        with self._lock, self.engine.connect() as conn:
            return int(conn.execute(query).scalar_one())

    def events(self, since: datetime | None = None, limit: int = 10_000, tests: bool = True) -> list[EventRow]:
        query = events_table.select().order_by(events_table.c.at.desc(), events_table.c.id.desc()).limit(limit)
        if since:
            query = query.where(events_table.c.at >= _utc(since))
        if not tests:
            query = query.where(events_table.c.is_test.is_(False))
        with self._lock, self.engine.connect() as conn:
            return [
                EventRow(
                    session_id=row.session_id,
                    channel=row.channel,
                    is_test=row.is_test,
                    event=Event.model_validate_json(row.payload),
                    at=_local(row.at),
                )
                for row in conn.execute(query)
            ]

    def set_order_status(self, number: int, status: OrderStatus, before: Sequence[OrderStatus] = ()) -> bool:
        """With `before` the change happens only from one of these statuses: operators do not overwrite each other."""
        key, now = number - OFFSET, _utc(datetime.now(TZ))
        with self._lock, self.engine.begin() as conn:
            update = orders.update().where(orders.c.number == key)
            if before:
                update = update.where(orders.c.status.in_(before))
            if conn.execute(update.values(status=status, updated_at=now)).rowcount != 1:
                return False
            conn.execute(history.insert().values(number=key, status=status, at=now))
            return True

    def save_delivery_status(self, status: DeliveryStatus) -> None:
        with self._lock, self.engine.begin() as conn:
            conn.execute(statuses.insert().values(status.model_dump() | {"at": _utc(status.at)}))

    def sample(
        self,
        start: datetime | None,
        now: datetime,
        hide: bool,
        include_events: bool,
        number: int | None = None,
        only_tests: bool = False,
    ) -> tuple[list[OrderRow], list[EventRow]]:
        def query(table: sa.Table, stamp: sa.Column[Any], cap: int) -> sa.Select[Any]:
            stmt = table.select().where(stamp <= _utc(now)).limit(cap + 1)
            if start:
                stmt = stmt.where(stamp >= _utc(start))
            if hide:
                stmt = stmt.where(table.c.is_test.is_(False))
            if only_tests:
                stmt = stmt.where(table.c.is_test.is_(True))
            return stmt

        stmt = query(orders, orders.c.created_at, 5000).order_by(orders.c.created_at.desc(), orders.c.number.desc())
        if number is not None:
            stmt = stmt.where(orders.c.number == number - OFFSET)
        with self._lock, self.engine.connect() as conn:
            result = [
                OrderRow.model_validate(
                    dict(r._mapping)
                    | {
                        "number": r.number + OFFSET,
                        "quote": Quote.model_validate_json(r.quote),
                        "created_at": _local(r.created_at),
                        "updated_at": _local(r.updated_at),
                    }
                )
                for r in conn.execute(stmt)
            ]
            facts = (
                [
                    EventRow(
                        session_id=r.session_id,
                        channel=r.channel,
                        is_test=r.is_test,
                        event=Event.model_validate_json(r.payload),
                        at=_local(r.at),
                    )
                    for r in conn.execute(query(events_table, events_table.c.at, 50000))
                ]
                if include_events
                else []
            )
        if len(result) > 5000 or len(facts) > 50000:
            raise SampleOverflow
        return result, facts

    def transition(self, number: int, expected: OrderStatus, status: OrderStatus, now: datetime) -> bool:
        key = number - OFFSET
        with self._lock, self.engine.begin() as conn:
            stmt = orders.update().where(orders.c.number == key, orders.c.status == expected)
            if conn.execute(stmt.values(status=status, updated_at=_utc(now))).rowcount != 1:
                return False
            conn.execute(history.insert().values(number=key, status=status, at=_utc(now)))
            return True

    def details(self, order: OrderRow) -> tuple[list[str], list[dict[str, object]]]:
        key = order.number - OFFSET
        log: list[dict[str, object]] = [{"status": "new", "at": order.created_at}]
        m = messages.c
        with self._lock, self.engine.connect() as conn:
            changes = history.select().where(history.c.number == key).order_by(history.c.id).limit(8)
            log.extend({"status": r.status, "at": _local(r.at)} for r in conn.execute(changes))
            if len(log) == 1 and order.status != "new":
                log.append({"status": order.status, "at": order.updated_at})
            previous = conn.scalar(
                sa.select(orders.c.created_at)
                .where(orders.c.session_id == order.session_id, orders.c.number < key)
                .order_by(orders.c.number.desc())
                .limit(1)
            )
            stmt = sa.select(m.text).where(
                m.session_id == order.session_id, m.direction == "in", m.created_at <= _utc(order.created_at)
            )
            if previous is not None:
                stmt = stmt.where(m.created_at > previous)
            texts = list(conn.scalars(stmt.order_by(m.id.desc()).limit(200)))  # the latest ones of a long talk
            return texts[::-1], log

    def forgotten(self, before: datetime, hide: bool, restaurant: str | None, only_tests: bool = False) -> int:
        """Orders of earlier days that nobody has accepted: they must not vanish from the queue at midnight."""
        stmt = sa.select(orders.c.quote).where(orders.c.status == "new", orders.c.created_at < _utc(before))
        if hide:
            stmt = stmt.where(orders.c.is_test.is_(False))
        if only_tests:
            stmt = stmt.where(orders.c.is_test.is_(True))
        with self._lock, self.engine.connect() as conn:
            quotes = [Quote.model_validate_json(raw) for raw in conn.scalars(stmt.limit(1000))]
        return sum(not restaurant or q.restaurant == restaurant for q in quotes)

    def delivery_statuses(self, limit: int = 100) -> list[DeliveryStatus]:
        with self._lock, self.engine.connect() as conn:
            rows = conn.execute(statuses.select().order_by(statuses.c.id.desc()).limit(limit))
            return [DeliveryStatus.model_validate(dict(row._mapping) | {"at": _local(row.at)}) for row in rows]
