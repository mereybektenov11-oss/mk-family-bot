"""Serialize turns, meter model calls and persist results."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import Counter, deque
from collections.abc import Callable, Sequence
from datetime import datetime

from app import engine, nlu, replies, voice
from app.domain import Channel, Intent, Reply, SessionState, StepResult
from app.llm.errors import LLMTransientError
from app.menu import Menu
from app.nlu import IntentProvider, NluContext
from app.store import Store

LEAD_TIMEOUT = 2.0  # seconds; a guest should not wait long for a pleasantry


class Meter:
    """Keeps under the free limit of each model and moves to the next one when the first is used up."""

    RESERVE = 4  # calls a minute kept for messages that the rules did not understand

    def __init__(
        self, providers: Sequence[IntentProvider], limit: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.clock = clock
        self.limit = limit
        self.models: list[tuple[IntentProvider, deque[float]]] = [(p, deque()) for p in providers]
        self.closed: dict[int, float] = {}
        self.counts: Counter[str] = Counter()
        self.latency: deque[float] = deque(maxlen=500)

    def _used(self, n: int) -> int:
        window = self.models[n][1]
        while window and window[0] <= self.clock() - 60:
            window.popleft()
        return len(window)

    def _take(self, n: int, sure: bool) -> bool:
        window, now = self.models[n][1], self.clock()
        spare = self.limit - self._used(n)
        if self.closed.get(n, 0) > now or spare <= (self.RESERVE if sure and self.limit > self.RESERVE else 0):
            return False
        window.append(now)
        return True

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        for n, (provider, _) in enumerate(self.models):
            if not self._take(n, ctx.sure):
                continue
            started = time.monotonic()
            self.counts["calls"] += 1
            try:
                async with asyncio.timeout(10):
                    intent = await provider.extract(text, ctx)
            except LLMTransientError as exc:
                self.counts["limit" if str(exc) == "429" else "failed"] += 1
                if str(exc) == "429":
                    self.closed[n] = self.clock() + (exc.retry_after or 30)
                elif not str(exc).isdecimal():  # a timeout: the guest has waited long enough
                    raise
                continue
            except Exception:
                self.counts["failed"] += 1
                raise
            self.latency.append(time.monotonic() - started)
            return intent
        self.counts["skipped"] += 1
        raise LLMTransientError("Out of free calls")

    def take_mood(self) -> bool:
        """A mood is a pleasantry: it may use half of the calls of the last model, never those of the first."""
        n = len(self.models) - 1
        return self._used(n) < self.limit // 2 and self._take(n, True)


class Bot:
    def __init__(
        self,
        menu: Menu,
        store: Store,
        provider: IntentProvider | Sequence[IntentProvider] | None = None,
        reader: voice.MoodReader | None = None,
        *,
        llm_calls_per_minute: int = 14,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.menu = menu
        self.store = store
        providers = list(provider) if isinstance(provider, Sequence) else [provider] if provider else []
        self.provider = Meter(providers, llm_calls_per_minute, clock) if providers else None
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
        if self.reader is None or self.provider is None or not self.provider.take_mood():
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
            ctx = nlu.context(self.menu, state)
            lang = state.lang
            try:
                intent = await nlu.understand(text, ctx, self.provider)
                lang = intent.lang
                result = engine.step(self.menu, state, intent, now)
                if not nlu.private(text, ctx, intent):
                    result.state.recent = [*result.state.recent, text[:200]][-2:]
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
