import asyncio

from app.domain import Intent
from app.nlu import NluContext
from app.service import Bot
from app.store import Store
from tests.helpers import NOW, menu


class Fake:
    calls = 0

    async def extract(self, text: str, ctx: NluContext) -> Intent:
        self.calls += 1
        return Intent(action="greet")


def test_limit() -> None:
    async def run() -> None:
        t = 0.0
        provider = Fake()

        def clock() -> float:
            return t

        bot = Bot(menu(), Store("sqlite://"), provider, llm_calls_per_minute=1, clock=clock)
        other = Bot(menu(), Store("sqlite://"), provider, llm_calls_per_minute=1, clock=clock)
        await bot.handle_message("web", "a", "донер из курицы", NOW)
        await bot.handle_message("web", "a", "ыыы", NOW)
        reply = await other.handle_message("web", "b", "ыыы", NOW)
        assert reply and reply.kind == "fallback" and provider.calls == 1
        t = 60
        await bot.handle_message("web", "b", "ыыы", NOW)
        assert int(provider.calls) == 2

    asyncio.run(run())


def test_failure_preserves_state() -> None:
    class Broken:
        async def extract(self, text: str, ctx: NluContext) -> Intent:
            raise RuntimeError(text)

    async def run() -> None:
        store = Store("sqlite://")
        bot = Bot(menu(), store, Broken(), clock=lambda: 0.0)
        await bot.handle_message("web", "a", "донер из курицы", NOW)
        before = store.load_state("a")
        r = await bot.handle_message("web", "a", "ыыы", NOW)
        assert before and before.cart and store.load_state("a") == before
        assert r and r.kind == "fallback" and "ыыы" not in r.text

    asyncio.run(run())
