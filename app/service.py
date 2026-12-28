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

from app import engine, nlu, replies, voice
from app.domain import UNNAMED, Channel, Intent, Reply, SessionState, StepResult
from app.menu import Menu
from app.nlu import IntentProvider, NluContext
from app.store import Store


@lru_cache(maxsize=32)
def _timeline(clock: Callable[[], float]) -> deque[float]:
    """Share each injected time source across bot instances."""
    return deque()


LEAD_TIMEOUT = 2.0  # seconds; a guest should not wait long for a pleasantry


class _Meter:
    calls: ClassVar[deque[float]] = deque()
    guard = Lock()

    def __init__(self, provider: IntentProvider, limit: int, clock: Callable[[], float]) -> None:
        self.provider = provider
        self.limit = limit
        self.clock = clock
        # Injected clocks have their own timeline.
        self.window = self.calls if clock is time.monotonic else _timeline(clock)

    def take(self, limit: int) -> bool:
        with self.guard:
            now = self.clock()
            while self.window and self.window[0] <= now - 60:
                self.window.popleft()
            if len(self.window) >= limit:
                return False
            self.window.append(now)
            return True

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        if not self.take(self.limit):
            return Intent()
        async with asyncio.timeout(10):
            return await self.provider.extract(text, ctx)


class Bot:
    def __init__(
        self,
        menu: Menu,
        store: Store,
        provider: IntentProvider | None = None,
        reader: voice.MoodReader | None = None,
        *,
        llm_calls_per_minute: int = 12,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.menu = menu
        self.store = store
        self.provider = _Meter(provider, llm_calls_per_minute, clock) if provider else None
        self.reader = reader
        self._locks: dict[int, asyncio.Lock] = {}

    async def _add_lead(self, reply: Reply, text: str, state: SessionState) -> None:
        """Open the reply by the guest's mood. Understanding comes first, so this uses at most half of the calls."""
        if not voice.suitable(reply, text, state) or not self._has_place(reply):
            return
        mood = voice.spoken(text)
        # A clear order has no hidden mood, so its guest does not wait for the model.
        if mood is None and reply.kind != "proposal" and not voice.personal(text):
            mood = await self._ask_mood(text)
        lead = voice.opening(mood, reply) if mood else None
        if lead:
            reply.data["lead"] = lead
            reply.text = replies.render(reply)

    async def _ask_mood(self, text: str) -> str | None:
        if self.reader is None or self.provider is None or not self.provider.take(self.provider.limit // 2):
            return None
        try:
            async with asyncio.timeout(LEAD_TIMEOUT):
                return await self.reader.mood(text)
        except Exception as exc:
            logging.getLogger(__name__).warning("No mood: %s", type(exc).__name__)
            return None

    @staticmethod
    def _has_place(reply: Reply) -> bool:
        """Some replies start with something more important, a call for them would be wasted."""
        probe = reply.model_copy(update={"data": reply.data | {"lead": "\x00"}})
        return "\x00" in replies.render(probe)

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
                if "address" not in state.pending and not intent.address:
                    await self._add_lead(result.reply, text, result.state)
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
