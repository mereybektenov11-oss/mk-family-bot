"""Guest chat endpoints."""

import asyncio
import json
from collections import deque
from datetime import datetime
from functools import lru_cache
from time import monotonic

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import UUID4, BaseModel, Field, StrictBool

from app.config import ROOT
from app.domain import TZ, Reply
from app.menu import MENU_PATH

router = APIRouter()


class ChatRequest(BaseModel):
    session_id: UUID4
    text: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    message_id: UUID4
    test: StrictBool = False
    guest: str | None = Field(default=None, pattern=r"^MK-[2-9A-HJ-NP-Z]{8}$")


class RateLimit:
    """Sliding window. Called synchronously on the application's event loop."""

    def __init__(self, per_session: int = 30) -> None:
        self.per_session = per_session
        self.hits: dict[str, deque[float]] = {}
        self.cleanup = 0.0

    def check(self, session: str, address: str) -> None:
        now = monotonic()
        if now >= self.cleanup:
            self.hits = {k: v for k, v in self.hits.items() if v and v[-1] > now - 60}
            self.cleanup = now + 60
        # The shared limit stops only new sessions, so a flood does not cut off guests who are already ordering.
        shared = [] if self.hits.get(session) else [("new", 300)]
        keys = [(session, self.per_session), ("ip:" + address, 120), ("all", 1200), *shared]
        for key, limit in keys:
            bucket = self.hits.get(key)
            if bucket:
                while bucket and bucket[0] <= now - 60:
                    bucket.popleft()
                if len(bucket) >= limit:
                    raise HTTPException(429, "Слишком много сообщений. Попробуйте через минуту.")
        for key, _ in keys:
            self.hits.setdefault(key, deque()).append(now)


@router.post("/api/chat")
async def chat(data: ChatRequest, request: Request) -> dict[str, Reply | None]:
    state = request.app.state
    sid = ("web:test:" if data.test else "web:") + str(data.session_id)
    state.rate_limit.check(sid, request.client.host if request.client else "unknown")
    reply = await state.bot.handle_message(
        "web", sid, data.text, datetime.now(TZ), str(data.message_id), **({"guest": data.guest} if data.guest else {})
    )
    return {"reply": reply}


@router.post("/api/voice")
async def voice(request: Request, session_id: UUID4) -> dict[str, str | None]:
    """A recording of the web chat. The page then sends the words to /api/chat as a usual message."""
    mime = request.headers.get("content-type", "").split(";")[0]
    if mime != "audio/wav":
        raise HTTPException(415, "Нужна запись audio/wav.")
    state = request.app.state
    address = request.client.host if request.client else "unknown"
    state.voice_limit.check("voice:" + address, address)  # by address: a new session id costs nothing
    audio = await request.body()  # the size is limited before this by the middleware
    hear = getattr(state.bot, "hear", None)
    return {"text": await hear(audio, mime) if hear and audio else None}


@router.post("/api/guest")
async def new_guest(request: Request) -> dict[str, str]:
    """A personal code for a new visitor. The page keeps it in the browser for good."""
    state = request.app.state
    address = request.client.host if request.client else "unknown"
    state.rate_limit.check("guest:" + address, address)
    return {"code": await asyncio.to_thread(state.bot.store.create_guest, datetime.now(TZ))}


@router.get("/api/meta")
@lru_cache(maxsize=1)
def meta() -> dict[str, int | str]:
    menu = json.loads(MENU_PATH.read_text(encoding="utf-8"))
    return {"restaurants": len(menu["restaurants"]), "items": len(menu["menu"]), "menu_date": menu["updated"]}


@router.get("/")
def home() -> FileResponse:
    return FileResponse(ROOT / "app/static/chat.html")
