"""WhatsApp through the official 360dialog Sandbox.

One key talks to one phone, and only 25 messages can be sent. Every request counts, a rejected one too, so nothing is
retried and there are no read receipts here.
"""

import hmac
import json
import logging
import re
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from starlette.datastructures import State

from app.channels import geo
from app.config import Settings
from app.domain import TZ, Button
from app.phones import mask_phone

router = APIRouter()
log = logging.getLogger(__name__)
PATH = "/webhook/d360/"
BASE = "https://waba-sandbox.360dialog.io/v1"
MAX_WEBHOOK = 1024 * 1024
SERVICE_WORDS = {"START", "NEW KEY"}  # commands to the sandbox itself, an answer would waste a message
type Record = dict[str, Any]
TEXT_ONLY = "Пожалуйста, напишите текстом. Я понимаю только текст.\nТек мәтінді түсінемін. Мәтінмен жазыңызшы."


def _records(value: object) -> Iterator[Record]:
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                yield item


def _obj(value: object) -> Record:
    return value if isinstance(value, dict) else {}


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _safe(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "[hidden]")
    return re.sub(r"\+?\d(?:[ \t().-]*\d){4,}", lambda m: mask_phone(m[0]), " ".join(text.split()))


def _chunks(body: str, limit: int = 4096) -> Iterator[str]:
    while len(body) > limit:
        end = body.rfind("\n", 1, limit + 1)
        if end < 0:
            end = limit
            yield body[:end]
            body = body[end:]
        else:
            yield body[:end]
            body = body[end + 1 :]
    if body:
        yield body


def _text(item: Record) -> str | None:
    kind = item.get("type")
    if kind == "text":
        return _string(_obj(item.get("text")).get("body"))
    if kind == "interactive":
        reply = _obj(item.get("interactive")).get("button_reply")
        if isinstance(reply, dict):
            return _string(reply.get("id")) or _string(reply.get("title"))
    if kind == "button":
        button = _obj(item.get("button"))
        return _string(button.get("payload")) or _string(button.get("text"))
    return None


def hook_token(key: str) -> str:
    """The sandbox does not sign webhooks, so the address holds a secret made from the key."""
    return hmac.digest(key.encode(), b"d360-webhook", "sha256").hex()[:40]


def hide_token(text: str) -> str:
    return re.sub(rf"({PATH})[^/?\s\"']+", r"\1[hidden]", text)


class D360Client:
    def __init__(self, key: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._key = key
        self._transport = transport
        self._buttons = True

    async def _post(self, path: str, payload: Record) -> tuple[int, Record]:
        headers = {"D360-API-KEY": self._key}
        async with httpx.AsyncClient(transport=self._transport, timeout=15, headers=headers) as client:
            try:
                response = await client.post(BASE + path, json=payload)
            except httpx.TransportError:
                log.warning("360dialog transport failed")
                return 0, {}
        try:
            data = _obj(response.json())
        except ValueError:
            data = {}
        if response.is_success:
            return response.status_code, data
        if response.status_code == 429:
            log.warning("360dialog: the sandbox limit of 25 messages is reached")
        else:
            log.warning(
                "360dialog HTTP %s %s", response.status_code, _safe(hide_token(json.dumps(data)), self._key)[:300]
            )
        return response.status_code, {}

    async def set_webhook(self, public_url: str) -> bool:
        url = public_url.rstrip("/") + PATH + hook_token(self._key)
        status, _ = await self._post("/configs/webhook", {"url": url})
        log.info("360dialog webhook %s", "is set" if 200 <= status < 300 else "is NOT set")
        return 200 <= status < 300

    async def send_text(self, to: Record, body: str, buttons: Sequence[Button] = ()) -> str | None:
        """`to` is {"to": phone} or {"recipient": user id}, exactly as the webhook named the guest."""
        base: Record = {"messaging_product": "whatsapp", "recipient_type": "individual", **to}
        if self._buttons and 1 <= len(buttons) <= 3 and len(body) <= 1024:
            replies = [{"type": "reply", "reply": {"id": b.id[:256], "title": b.title[:20]}} for b in buttons]
            interactive = {"type": "button", "body": {"text": body}, "action": {"buttons": replies}}
            status, data = await self._post("/messages", base | {"type": "interactive", "interactive": interactive})
            if status != 400:
                return _sent(data)
            self._buttons = False  # refused once: do not spend a message on buttons again
        last = None
        for part in _chunks(body):
            _, data = await self._post("/messages", base | {"type": "text", "text": {"body": part}})
            last = _sent(data)
            if not last:
                return None
        return last


def _sent(data: Record) -> str | None:
    return _string(next(_records(data.get("messages")), {}).get("id")) or None


@router.post(PATH + "{token}")
async def webhook(token: str, request: Request, tasks: BackgroundTasks) -> dict[str, bool]:
    config: Settings = request.app.state.settings
    if not config.d360_api_key:
        raise HTTPException(503, "Не заполнена переменная D360_API_KEY.")
    if not hmac.compare_digest(token.encode(), hook_token(config.d360_api_key.get_secret_value()).encode()):
        raise HTTPException(403)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_WEBHOOK:
            raise HTTPException(413)
        raw.extend(chunk)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {"ok": True}
    tasks.add_task(_process, request.app.state, _obj(data))
    return {"ok": True}


async def _process(state: State, data: Record) -> None:
    for entry in _records(data.get("entry")):
        for change in _records(entry.get("changes")):
            value = _obj(change.get("value"))
            for status in _records(value.get("statuses")):
                log.info("360dialog status=%s", _safe(_string(status.get("status"))[:20], ""))
            for message in _records(value.get("messages")):
                try:
                    await _message(state, message)
                except Exception as exc:
                    log.warning("Could not process 360dialog message: %s", type(exc).__name__)


async def _message(state: State, item: Record) -> None:
    phone, user, mid = _string(item.get("from")), _string(item.get("from_user_id")), _string(item.get("id"))
    sender = phone or user
    client: D360Client | None = state.d360
    if not sender or not mid or not item.get("type") or client is None:
        return
    text = _text(item)
    if text is not None and (not text.strip() or text.strip() in SERVICE_WORDS):
        return
    if state.sender_limit.check(sender) != "ok":
        return  # a warning would spend one of the 25 messages
    to = {"to": phone} if phone else {"recipient": user}
    sid, now = "wa:" + sender, datetime.now(TZ)
    if pin := item.get("type") == "location":
        point = _obj(item.get("location"))
        text = await geo.from_pin(state.geocoder, point.get("latitude"), point.get("longitude"))
    if text is None:
        if state.store.claim_message(mid, sid, "whatsapp", "", now):
            await client.send_text(to, geo.NOT_FOUND if pin else TEXT_ONLY)
        return
    reply = await state.bot.handle_message("whatsapp", sid, text[:1000], now, mid)
    if reply:
        await client.send_text(to, reply.text, reply.buttons)
