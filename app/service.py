"""Serialize turns, meter model calls and persist results."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections import Counter, deque
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from app import assistant, engine, memory, nlu, replies, voice
from app.domain import CartLine, Channel, Intent, ProposedSet, Reply, SessionState, StepResult
from app.llm.errors import LLMTransientError
from app.menu import Menu
from app.nlu import IntentProvider, NluContext
from app.nlu.rules import parse
from app.store import Store

LEAD_TIMEOUT = 2.0  # seconds; a guest should not wait long for a pleasantry


VOICE_PER_MINUTE = 10
"""The model that writes down voice has a free limit too, so recordings are counted apart from texts."""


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

    async def converse(self, text: str, context: str) -> assistant.Chat | None:
        """A free answer. It leaves the reserve for messages that have to be understood."""
        for n, (provider, _) in [*enumerate(self.models)] * 2:  # a second round after a passing failure
            if not isinstance(provider, assistant.Talker) or not self._take(n, True):
                continue
            self.counts["calls"] += 1
            try:
                async with asyncio.timeout(10):
                    return await provider.converse(text, context)
            except LLMTransientError as exc:
                if str(exc) == "429":
                    self.closed[n] = self.clock() + (exc.retry_after or 30)
                self.counts["failed"] += 1
                logging.getLogger(__name__).warning("No talk: %s", exc)  # a status code or a transport error
        return None

    def take_mood(self) -> bool:
        """A mood is a pleasantry: it may use half of the calls of the last model, never those of the first."""
        n = len(self.models) - 1
        return self._used(n) < self.limit // 2 and self._take(n, True)


@runtime_checkable
class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, mime: str) -> str: ...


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
        self.ear: Transcriber | None = reader if isinstance(reader, Transcriber) else None
        self._locks: dict[int, asyncio.Lock] = {}
        self.clock = clock
        self.heard: deque[float] = deque()
        # Another model writes the recording down when the first one fails.
        others: list[object] = [p for p in providers]
        self.spare_ear: Transcriber | None = next(
            (p for p in others if isinstance(p, Transcriber) and p is not self.ear), None
        )

    async def hear(self, audio: bytes, mime: str) -> str | None:
        """The words of a recording. None: no model, a failure or silence."""
        if self.ear is None:
            return None
        now = self.clock()
        while self.heard and self.heard[0] <= now - 60:
            self.heard.popleft()
        if len(self.heard) >= VOICE_PER_MINUTE:
            return None
        self.heard.append(now)
        for ear in filter(None, (self.ear, self.spare_ear)):
            try:
                return (await ear.transcribe(audio, mime))[:1000] or None
            except Exception as exc:
                logging.getLogger(__name__).warning("No transcript: %s", type(exc).__name__)
        return None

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

    async def _talk(self, text: str, ctx: NluContext, state: SessionState, now: datetime) -> Reply | None:
        """The model's own answer to a question or a chat. None: the engine reads the message."""
        if self.provider is None:
            return None
        base = parse(text, ctx).intent
        if not assistant.talkable(text, base, state.pending, bool(state.cart)):
            return None
        # A question asked instead of the address is checked like any other message.
        beside = ctx.model_copy(update={"pending": []}) if "?" in text and assistant.question(text, base) else ctx
        if nlu.private(text, beside, base):
            return None
        asked = state.model_copy(deep=True)
        if base.spicy != "unknown":  # "что есть не острое?": the wish stays for the order
            asked.slots.spicy = base.spicy
        if base.vegetarian is not None:
            asked.slots.vegetarian = base.vegetarian
        asked.slots.exclude = list(dict.fromkeys([*asked.slots.exclude, *base.exclude]))[:10]
        try:
            chat = await self.provider.converse(text, assistant.context(self.menu, asked, now))
        except Exception as exc:
            logging.getLogger(__name__).warning("No talk: %s", type(exc).__name__)
            return None
        if chat is None:
            return None
        reply = assistant.reply(self.menu, asked, now, base.lang, chat, [], text)
        if reply:
            state.slots = asked.slots
            state.offered_address = None  # this reply names no address
            state.recent = [*state.recent, text[:200]][-2:]
            self._suggest(state, reply)
        return reply

    def _suggest(self, state: SessionState, reply: Reply) -> None:
        """Keeps the dishes of a free answer, so that "беру второе" picks one of them."""
        held = {line.item_id for line in state.cart}
        if state.pending[:1] not in ([], ["upsell"]) or not reply.lines or held & {x.item_id for x in reply.lines}:
            return
        state.options = [
            ProposedSet(
                restaurant=self.menu.get(line.item_id).restaurant,
                lines=[line],
                total=line.amount,
                serves=self.menu.get(line.item_id).serves,
            )
            for line in reply.lines
        ]
        state.pending, state.choice_query, state.suggested = ["dish_choice"], None, True

    async def _memory(
        self,
        state: SessionState,
        profile: memory.Profile | None,
        ask: str | None,
        unknown: bool,
        channel: Channel,
        now: datetime,
    ) -> StepResult:
        """Answers about the code itself. They change nothing in the order."""
        kk = state.lang == "kk"
        state.offered_address = None  # "yes" takes an address only from the message right before it
        if unknown:
            text = "Мұндай код таппадым." if kk else "Такой код я не нашёл. Проверьте его, пожалуйста."
        elif ask == "forget":
            if state.guest:
                await asyncio.to_thread(self.store.save_guest, state.guest, {})
            state.placed = []
            text = "Барлығын ұмыттым." if kk else "Забыл всё, что помнил о ваших заказах и предпочтениях."
        else:
            if not state.guest:
                state.guest = await asyncio.to_thread(self.store.create_guest, now)
                profile = {}
            head = f"Сіздің кодыңыз: *{state.guest}*" if kk else f"Ваш личный код: *{state.guest}*"
            tail = (
                "Басқа құрылғыда не WhatsApp-та осы кодты жазыңыз."
                if kk
                else "Напишите его с другого устройства или в WhatsApp, и я вас узнаю."
            )
            known = memory.summary(self.menu, profile or {}, state.lang)
            text = "\n\n".join(part for part in (head, known, tail) if part)
        data = {"guest": state.guest} if state.guest else {}
        return StepResult(state=state, reply=Reply(kind="info", lang=state.lang, text=text, data=data))

    def _repeat(self, state: SessionState, profile: memory.Profile, now: datetime) -> StepResult:
        """Put the last order into a cart and let the engine check it like any other."""
        items = memory.last_items(self.menu, profile)
        if not items:
            text = "Алдыңғы тапсырыс жоқ." if state.lang == "kk" else "Прошлых заказов у вас пока нет."
            return StepResult(state=state, reply=Reply(kind="info", lang=state.lang, text=text))
        fresh = SessionState(
            session_id=state.session_id,
            lang=state.lang,
            guest=state.guest,
            order_seq=state.order_seq + 1,
            last_order_number=state.last_order_number,
            placed=state.placed,
            operator_notes=[n for n in state.operator_notes if n.startswith("Аллергия: ")],
            cart=[CartLine(item_id=item_id, qty=qty) for item_id, qty in items],
            stage="details",
            upsell_offered=True,
        )
        name = self.menu.get(items[0][0]).restaurant
        if state.stage not in ("handed_off", "cancelled"):  # what waits for other restaurants is not lost
            waiting = [*state.later, *state.cart]
            fresh.later = [x for x in waiting if self.menu.get(x.item_id).restaurant != name]
        memory.seed(fresh, profile)
        fresh.slots.allergies = list(dict.fromkeys([*state.slots.allergies, *fresh.slots.allergies]))[:10]
        fresh.slots.restaurant = self.menu.get(items[0][0]).restaurant
        return engine.step(self.menu, fresh, Intent(action="answer", lang=state.lang), now)

    async def handle_message(
        self,
        channel: Channel,
        session_id: str,
        text: str,
        now: datetime,
        message_id: str | None = None,
        guest: str | None = None,
    ) -> Reply | None:
        """Use bounded lock stripes so an active lock is never evicted."""
        async with self._locks.setdefault(hash(session_id) % 4096, asyncio.Lock()):
            if message_id is not None and not await asyncio.to_thread(
                self.store.claim_message, message_id, session_id, channel, text, now
            ):
                return None
            state = await asyncio.to_thread(self.store.load_state, session_id) or SessionState(session_id=session_id)
            before = state.model_copy(deep=True)
            code, rest = memory.said_code(text)
            profile: memory.Profile | None = None
            unknown = False
            for candidate in (code, state.guest, guest):
                if candidate and (profile := await asyncio.to_thread(self.store.load_guest, candidate)) is not None:
                    if candidate != state.guest:
                        state.guest = candidate
                        memory.seed(state, profile)
                    break
                unknown = unknown or candidate == code is not None
            ask = memory.asked(rest) if rest else None
            if ask and re.search("[әіңғүұқөһ]", rest.lower()):
                state.lang = "kk"
            diet: bool | None = None
            named: list[str] = []
            offered: list[ProposedSet] = []
            if state.suggested:
                state.suggested = False
                picked = parse(rest, nlu.context(self.menu, state)).intent if rest else None
                if not (
                    picked and picked.option and not picked.yes_no
                ):  # a "да" picks nothing  # nothing else is held to the suggestion
                    offered, state.options, state.pending = state.options, [], []
            ctx = nlu.context(self.menu, state)
            lang = state.lang
            try:
                if rest and assistant.rude(rest) and assistant.only_rude(rest, parse(rest, ctx).intent):
                    state.offered_address = None
                    polite = Reply(kind="info", lang=state.lang, text=assistant.POLITE[state.lang])
                    result = StepResult(state=state, reply=polite)
                    intent = None
                elif unknown or (code and not rest) or ask in ("code", "recall", "forget"):
                    result = await self._memory(state, profile, ask, unknown, channel, now)
                    profile = await asyncio.to_thread(self.store.load_guest, result.state.guest or "")
                    intent = None
                elif ask == "repeat":
                    result = self._repeat(state, profile or {}, now)
                    intent = None
                elif answer := await self._talk(rest, ctx, state, now):
                    if offered and not state.suggested:  # talk about them leaves the suggestions standing
                        state.options, state.pending, state.suggested = offered, ["dish_choice"], True
                    result = StepResult(state=state, reply=answer)
                    intent = None
                else:
                    intent = await nlu.understand(rest, ctx, self.provider)
                    lang, diet, named = intent.lang, intent.vegetarian, intent.allergies
                    result = engine.step(self.menu, state, intent, now)
                if intent and not nlu.private(rest, ctx, intent):
                    result.state.recent = [*result.state.recent, rest[:200]][-2:]
                    if "address" not in state.pending and not intent.address:
                        await self._add_lead(result.reply, rest, result.state)
                    if intent.action == "greet" and self.provider:
                        assistant.greeting(self.menu, result.state, now, result.reply)
                    if (
                        intent
                        and intent.action == "greet"
                        and profile
                        and (known := memory.summary(self.menu, profile, lang))
                    ):
                        again = (
                            "«Өткен жолғыдай» деп жазсаңыз, қайталаймын."
                            if lang == "kk"
                            else "Напишите «повтори прошлый заказ», если хотите так же."
                        )
                        hint = f"\n{again}" if memory.last_items(self.menu, profile) else ""
                        result.reply.text += f"\n\n{known}{hint}"
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "%s %s", type(exc).__name__, hashlib.sha256(session_id.encode()).hexdigest()[:16]
                )
                state.offered_address = None
                reply = Reply(kind="fallback", lang=lang, data={"pending": state.pending})
                reply.text = replies.render(reply)
                result = StepResult(state=state, reply=reply)
                intent = None
            number = await asyncio.to_thread(
                self.store.save_turn, channel, result.state, result.reply, result.order, now, events=result.events
            )
            if number is not None:
                result.reply.order_number = number
                result.reply.text = replies.render(result.reply)
            owner = result.state.guest
            if owner and profile is not None and ask != "forget":
                stored = await asyncio.to_thread(self.store.load_guest, owner) or {}
                changed = memory.updated(stored, before, result.state, diet, named, result.order, number)
                if changed != stored:
                    await asyncio.to_thread(self.store.save_guest, owner, changed)
            return result.reply
