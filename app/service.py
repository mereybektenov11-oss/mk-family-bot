"""Serialize turns, meter model calls and persist results."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import Counter, deque
from collections.abc import Callable, Sequence
from datetime import datetime

from app import engine, nlu, replies
from app.domain import Channel, Intent, Reply, SessionState, StepResult
from app.llm.errors import LLMTransientError
from app.menu import Menu
from app.nlu import IntentProvider, NluContext
from app.store import Store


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

    def _take(self, n: int, sure: bool) -> bool:
        window, now = self.models[n][1], self.clock()
        while window and window[0] <= now - 60:
            window.popleft()
        spare = self.limit - len(window)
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
                if str(exc) != "429":
                    raise
                self.closed[n] = self.clock() + (exc.retry_after or 30)
                continue
            except Exception:
                self.counts["failed"] += 1
                raise
            self.latency.append(time.monotonic() - started)
            return intent
        self.counts["skipped"] += 1
        raise LLMTransientError("Out of free calls")


class Bot:
    def __init__(
        self,
        menu: Menu,
        store: Store,
        provider: IntentProvider | Sequence[IntentProvider] | None = None,
        *,
        llm_calls_per_minute: int = 14,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.menu = menu
        self.store = store
        providers = list(provider) if isinstance(provider, Sequence) else [provider] if provider else []
        self.provider = Meter(providers, llm_calls_per_minute, clock) if providers else None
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
            ctx = nlu.context(self.menu, state)
            lang = state.lang
            try:
                intent = await nlu.understand(text, ctx, self.provider)
                lang = intent.lang
                result = engine.step(self.menu, state, intent, now)
                if not nlu.private(text, ctx, intent):
                    result.state.recent = [*result.state.recent, text[:200]][-2:]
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
