"""Signed Meta webhook and outbound WhatsApp messages."""

import asyncio
import hmac
import json
import logging
import re
from collections.abc import Iterator, Sequence
from contextlib import suppress
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse
from starlette.datastructures import State

from app.channels import geo, media
from app.channels.limits import SLOW_DOWN
from app.config import Settings
from app.domain import TZ, Button
from app.phones import alternate_kz_form, mask_phone, outbound_number
from app.store import DeliveryStatus

router = APIRouter()
log = logging.getLogger(__name__)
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


def _error(error: Record, token: str) -> tuple[int | None, str]:
    code = error.get("code")
    fields = (error.get("title"), error.get("message"), _obj(error.get("error_data")).get("details"))
    return (code if isinstance(code, int) else None, _safe(" | ".join(str(x) for x in fields if x), token))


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


class WhatsAppClient:
    def __init__(
        self, token: str, phone_number_id: str, api_version: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._token = token
        self._url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
        self._graph = f"https://graph.facebook.com/{api_version}/"
        self._transport = transport

    async def audio(self, media_id: str) -> tuple[bytes | None, str]:
        """A voice message: Meta first gives the address of the file, then the file itself."""
        if not re.fullmatch(r"[\w-]+", media_id):
            return None, ""
        headers = {"Authorization": "Bearer " + self._token}
        async with httpx.AsyncClient(transport=self._transport, timeout=15, headers=headers) as client:
            try:
                info = _obj((await client.get(self._graph + media_id)).json())
            except (httpx.HTTPError, ValueError):
                log.warning("WhatsApp media lookup failed")
                return None, ""
            url = _string(info.get("url"))
            if not url.startswith("https://"):
                return None, ""
            return await media.download(client, url), _string(info.get("mime_type")).split(";")[0]

    async def _post(self, payload: Record) -> Record:
        payload["messaging_product"] = "whatsapp"
        headers = {"Authorization": "Bearer " + self._token}
        transient = False
        alternate = False
        async with httpx.AsyncClient(transport=self._transport, timeout=10, headers=headers) as client:
            while True:
                try:
                    response = await client.post(self._url, json=payload)
                except httpx.TransportError:
                    if transient:
                        log.warning("WhatsApp transport failed")
                        return {}
                    transient = True
                    continue
                try:
                    data = _obj(response.json())
                except ValueError:
                    data = {}
                if response.is_success and "error" not in data:
                    return data
                code, message = _error(_obj(data.get("error")), self._token)
                log.warning("WhatsApp HTTP %s code=%s message=%s", response.status_code, code, message)
                if code == 131030 and not alternate:
                    other = alternate_kz_form(payload.get("to", ""))
                    if other:
                        alternate = True
                        payload["to"] = outbound_number(other)
                        continue
                if not transient and (response.is_server_error or response.status_code == 429):
                    transient = True
                    continue
                return {}

    async def send_text(self, to_wa_id: str, body: str, buttons: Sequence[Button] = ()) -> str | None:
        last = None
        for part in _chunks(body):
            payload: Record = {"to": outbound_number(to_wa_id)}
            if 1 <= len(buttons) <= 3 and len(body) <= 1024:
                replies = [{"type": "reply", "reply": {"id": b.id[:256], "title": b.title[:20]}} for b in buttons]
                payload.update(
                    type="interactive",
                    interactive={"type": "button", "body": {"text": part}, "action": {"buttons": replies}},
                )
            else:
                payload.update(type="text", text={"body": part})
            result = await self._post(payload)
            last = _string(next(_records(result.get("messages")), {}).get("id"))
            if not last:
                return None
        return last

    async def mark_read(self, message_id: str) -> None:
        with suppress(Exception):
            await self._post({"status": "read", "message_id": message_id, "typing_indicator": {"type": "text"}})


@router.get("/webhook/whatsapp")
async def verify(request: Request) -> PlainTextResponse:
    config: Settings = request.app.state.settings
    token = config.whatsapp_verify_token
    query = request.query_params
    if (
        not token
        or query.get("hub.mode") != "subscribe"
        or "hub.challenge" not in query
        or not hmac.compare_digest(query.get("hub.verify_token", "").encode(), token.get_secret_value().encode())
    ):
        raise HTTPException(403)
    return PlainTextResponse(query["hub.challenge"])


@router.post("/webhook/whatsapp")
async def webhook(request: Request, tasks: BackgroundTasks) -> dict[str, bool]:
    config: Settings = request.app.state.settings
    secret = config.whatsapp_app_secret
    if not secret:
        raise HTTPException(503)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 1024 * 1024:
            raise HTTPException(413)
        raw.extend(chunk)
    expected = "sha256=" + hmac.digest(secret.get_secret_value().encode(), raw, "sha256").hex()
    if not hmac.compare_digest(expected.encode(), request.headers.get("X-Hub-Signature-256", "").encode()):
        raise HTTPException(401)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {"ok": True}
    tasks.add_task(_process, request.app.state, _obj(data))
    return {"ok": True}


def _status(state: State, item: Record) -> None:
    app_secret = state.settings.whatsapp_app_secret.get_secret_value().encode()
    token = state.settings.whatsapp_token
    secret = token.get_secret_value() if token else ""
    errors = [_error(err, secret) for err in _records(item.get("errors"))]
    code = errors[0][0] if errors else None
    details = " | ".join(msg for _, msg in errors)
    recipient = mask_phone(_string(item.get("recipient_id")))
    at = datetime.now(TZ)
    if "timestamp" in item:
        with suppress(ValueError, TypeError, OSError, OverflowError):
            at = datetime.fromtimestamp(int(item["timestamp"]), TZ)
    status = DeliveryStatus(
        message_id=item["id"],
        status=item["status"],
        recipient_masked=recipient,
        error_code=code,
        error_text=details or None,
        at=at,
    )
    state.store.save_delivery_status(status)
    log.info(
        "WhatsApp status=%s ref=%s recipient=%s code=%s details=%s",
        _safe(status.status, secret),
        # A wamid contains the phone number in base64, so only a keyed digest is logged.
        hmac.digest(app_secret, status.message_id.encode(), "sha256").hex()[:12],
        recipient,
        code,
        details,
    )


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


async def _message(state: State, item: Record) -> None:
    sender, mid = _string(item.get("from")), _string(item.get("id"))
    if not sender or not mid or not item.get("type"):
        return
    client: WhatsAppClient | None = state.whatsapp
    if (verdict := state.sender_limit.check(sender)) != "ok":
        if verdict == "warn" and client:
            await client.send_text(sender, SLOW_DOWN, [])
        return
    sid = "wa:" + sender
    now = datetime.now(TZ)
    text = _text(item)
    if pin := item.get("type") == "location":
        point = _obj(item.get("location"))
        text = await geo.from_pin(state.geocoder, point.get("latitude"), point.get("longitude"))
    voice_id = _string(_obj(item.get("audio")).get("id"))
    if text is None and voice_id and client:
        sound, mime = await client.audio(voice_id)
        if heard := await media.answer(state.bot, state.store, "whatsapp", sid, sound, mime, now, mid):
            await client.send_text(sender, heard.text, heard.buttons)
        return
    if text is None:
        if client and state.store.claim_message(mid, sid, "whatsapp", "", now):
            await client.send_text(sender, geo.NOT_FOUND if pin else TEXT_ONLY, [])
        return
    if not text:
        return
    read = asyncio.create_task(client.mark_read(mid)) if client else None
    try:
        if read:
            await asyncio.sleep(0)
        reply = await state.bot.handle_message("whatsapp", sid, text[:1000], now, mid)
        if reply and client:
            await client.send_text(sender, reply.text, reply.buttons)
    finally:
        if read:
            read.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await read


async def _process(state: State, data: Record) -> None:
    phone_id = state.settings.whatsapp_phone_number_id
    for entry in _records(data.get("entry")):
        for change in _records(entry.get("changes")):
            value = _obj(change.get("value"))
            if not phone_id or _obj(value.get("metadata")).get("phone_number_id") != phone_id:
                continue
            for status in _records(value.get("statuses")):
                try:
                    _status(state, status)
                except Exception:
                    log.warning("Could not process WhatsApp status")
            for message in _records(value.get("messages")):
                try:
                    await _message(state, message)
                except Exception:
                    log.warning("Could not process WhatsApp message")
