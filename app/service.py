"""One entry point for every channel: dedupe -> state -> NLU -> engine -> store. Task C."""

from __future__ import annotations

from datetime import datetime

from app.domain import Channel, Reply
from app.menu import Menu
from app.nlu import IntentProvider
from app.store import Store


class Bot:
    def __init__(self, menu: Menu, store: Store, provider: IntentProvider | None = None) -> None:
        self.menu = menu
        self.store = store
        self.provider = provider

    async def handle_message(
        self, channel: Channel, session_id: str, text: str, now: datetime, message_id: str | None = None
    ) -> Reply | None:
        """None when `message_id` was already handled. Turns of one session run one at a time."""
        raise NotImplementedError
