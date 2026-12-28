"""Voice messages: download the recording and put the heard words into the usual dialogue."""

import logging
from datetime import datetime

import httpx

from app.domain import Channel, Reply
from app.store import Store

MAX_AUDIO = 2 * 1024 * 1024  # about two minutes of a WhatsApp voice message
NOT_HEARD = "Не расслышал голосовое, напишите, пожалуйста, текстом.\nДауыстық хабарды ести алмадым, мәтінмен жазыңызшы."

log = logging.getLogger(__name__)


async def download(client: httpx.AsyncClient, url: str) -> bytes | None:
    """None: not downloaded or too large. The address is not logged, it may carry a key."""
    data = bytearray()
    try:
        async with client.stream("GET", url, follow_redirects=True) as response:
            if not response.is_success:
                log.warning("Voice download HTTP %s", response.status_code)
                return None
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_AUDIO:
                    return None
                data.extend(chunk)
    except httpx.HTTPError:
        log.warning("Voice download failed")
        return None
    return bytes(data)


async def answer(
    bot: object, store: Store, channel: Channel, sid: str, audio: bytes | None, mime: str, now: datetime, mid: str
) -> Reply | None:
    """The reply starts with what was heard, so the guest sees a mistake at once. None: already answered."""
    hear = getattr(bot, "hear", None)
    text = await hear(audio, mime) if hear and audio else None
    if not text:  # claimed here, so a repeated delivery does not send the same request twice
        if not store.claim_message(mid, sid, channel, "", now):
            return None
        return Reply(kind="info", lang="ru", text=NOT_HEARD)
    reply: Reply | None = await bot.handle_message(channel, sid, text, now, mid)  # type: ignore[attr-defined]
    if reply:
        reply.text = f"🎤 «{text}»\n\n{reply.text}"
    return reply
