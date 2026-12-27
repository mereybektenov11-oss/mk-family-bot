"""Serialize turns, meter model calls and persist results."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache
from threading import Lock
from typing import ClassVar

from app import engine, nlu, replies
from app.domain import UNNAMED, Channel, Intent, Reply, SessionState, StepResult
from app.menu import Menu
from app.nlu import IntentProvider, NluContext
from app.store import Store


@lru_cache(maxsize=32)
def _timeline(clock: Callable[[], float]) -> deque[float]:
    """Share each injected time source across bot instances."""
    return deque()


class _Meter:
    calls: ClassVar[deque[float]] = deque()
    guard = Lock()

    def __init__(self, provider: IntentProvider, limit: int, clock: Callable[[], float]) -> None:
        self.provider = provider
        self.limit = limit
        self.clock = clock
        # Injected clocks have their own timeline.
        self.window = self.calls if clock is time.monotonic else _timeline(clock)

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        with self.guard:
            now = self.clock()
            while self.window and self.window[0] <= now - 60:
                self.window.popleft()
            if len(self.window) >= self.limit:
                return Intent()
            self.window.append(now)
        async with asyncio.timeout(10):
            return await self.provider.extract(text, ctx)


class Bot:
    def __init__(
        self,
        menu: Menu,
        store: Store,
        provider: IntentProvider | None = None,
        *,
        llm_calls_per_minute: int = 12,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.menu = menu
        self.store = store
        self.provider = _Meter(provider, llm_calls_per_minute, clock) if provider else None
        self._locks: dict[int, asyncio.Lock] = {}

    async def handle_message(
        self, channel: Channel, session_id: str, text: str, now: datetime, message_id: str | None = None
    ) -> Reply | None:
        """Use bounded lock stripes so an active lock is never evicted."""
        async with self._locks.setdefault(hash(session_id) % 4096, asyncio.Lock()):
            if message_id is not None and not await asyncio.to_thread(
                self.store.claim_message, message_id, session_id, channel, text, now
            ):
                return None
            state = await asyncio.to_thread(self.store.load_state, session_id) or SessionState(session_id=session_id)
            ctx = NluContext(
                lang=state.lang,
                pending=state.pending,
                has_cart=bool(state.cart),
                allergy_open=UNNAMED in state.slots.allergies,
            )
            lang = state.lang
            try:
                intent = await nlu.understand(text, ctx, self.provider)
                lang = intent.lang
                result = engine.step(self.menu, state, intent, now)
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "%s %s", type(exc).__name__, hashlib.sha256(session_id.encode()).hexdigest()[:16]
                )
                reply = Reply(kind="fallback", lang=lang, data={"pending": state.pending})
                reply.text = replies.render(reply)
                result = StepResult(state=state, reply=reply)
            number = await asyncio.to_thread(
                self.store.save_turn, channel, result.state, result.reply, result.order, now, events=result.events
            )
            if number is not None:
                result.reply.order_number = number
                result.reply.text = replies.render(result.reply)
            return result.reply
