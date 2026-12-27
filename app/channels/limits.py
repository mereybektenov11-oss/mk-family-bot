"""One WhatsApp sender must not spend the replies, the model and the message quota of all the others."""

from collections import deque
from collections.abc import Callable
from time import monotonic
from typing import Literal

PER_MINUTE = 15
PER_DAY = 300
MAX_SENDERS = 10_000
SLOW_DOWN = (
    "Слишком много сообщений подряд. Подождите минуту и продолжим.\n"
    "Хабарлама тым көп. Бір минуттан кейін жалғастырайық."
)


class SenderLimit:
    """Sliding windows in memory. Called on the application's event loop."""

    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self.clock = clock
        self.hits: dict[str, deque[float]] = {}
        self.warned: dict[str, float] = {}

    def check(self, sender: str) -> Literal["ok", "warn", "drop"]:
        """ "warn" at most once a minute: the refusal itself must not become a flood."""
        now = self.clock()
        hits = self.hits.pop(sender, None) or deque()
        while hits and hits[0] <= now - 86_400:
            hits.popleft()
        self.hits[sender] = hits  # the most recent sender goes to the end
        if len(self.hits) > MAX_SENDERS:
            oldest = next(iter(self.hits))
            del self.hits[oldest]
            self.warned.pop(oldest, None)
        if len(hits) < PER_DAY and sum(at > now - 60 for at in list(hits)[-PER_MINUTE:]) < PER_MINUTE:
            hits.append(now)
            return "ok"
        if now - self.warned.get(sender, -60.0) < 60:
            return "drop"
        self.warned[sender] = now
        return "warn"
