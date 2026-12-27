"""SQLite or Postgres through SQLAlchemy Core. Task D."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel

from app.domain import Channel, Event, Lang, OrderStatus, Quote, Reply, SessionState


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


class Store:
    def __init__(self, database_url: str) -> None:
        """Creates tables if missing. "sqlite://" is an in-memory database (tests)."""
        raise NotImplementedError

    def claim_message(self, message_id: str, session_id: str, channel: Channel, text: str, now: datetime) -> bool:
        """Save an inbound message. False when this message_id was already claimed (webhook retry)."""
        raise NotImplementedError

    def load_state(self, session_id: str) -> SessionState | None:
        raise NotImplementedError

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
        raise NotImplementedError

    def orders(self, limit: int = 100) -> list[OrderRow]:
        raise NotImplementedError

    def events(self, since: datetime | None = None, limit: int = 10_000) -> list[EventRow]:
        raise NotImplementedError

    def set_order_status(self, number: int, status: OrderStatus) -> bool:
        raise NotImplementedError

    def save_delivery_status(self, status: DeliveryStatus) -> None:
        raise NotImplementedError

    def delivery_statuses(self, limit: int = 100) -> list[DeliveryStatus]:
        raise NotImplementedError
