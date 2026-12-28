"""Signed Twilio WhatsApp webhook and outbound messages (a second WhatsApp transport, used with the Sandbox)."""

import asyncio
import base64
import hashlib
import hmac
import logging
from collections.abc import Sequence
from datetime import datetime
from urllib.parse import parse_qsl

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from starlette.datastructures import State

from app.channels import geo, media
from app.channels.limits import SLOW_DOWN
from app.channels.whatsapp import TEXT_ONLY, _chunks, _safe
from app.config import Settings
from app.domain import TZ

router = APIRouter()
log = logging.getLogger(__name__)
PATH = "/webhook/twilio"
MAX_WEBHOOK = 65_536
MAX_BODY = 1600


def signature(token: str, url: str, params: Sequence[tuple[str, str]]) -> str:
    """X-Twilio-Signature: the URL, then every name and value in sorted order, HMAC-SHA1, base64."""
    data = url + "".join(name + value for name, value in sorted(set(params)))
    return base64.b64encode(hmac.digest(token.encode(), data.encode(), hashlib.sha1)).decode()


class TwilioClient:
    def __init__(
        self,
        account_sid: str,
        auth_token: str,
        sender: str,
        transport: httpx.AsyncBaseTransport | None = None,
        pause: float = 3.0,
    ) -> None:
        self._auth = (account_sid, auth_token)
        self._url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
        self._sender = sender
        self._transport = transport
        self._pause = pause  # the Sandbox accepts one message every three seconds
        self._turn = asyncio.Lock()  # one number is shared by every guest
        self._ready = 0.0

    async def send_text(self, to_wa_id: str, body: str) -> str | None:
        last = None
        async with httpx.AsyncClient(transport=self._transport, timeout=10, auth=self._auth) as client:
            for part in _chunks(body, MAX_BODY):
                last = await self._post(client, {"From": self._sender, "To": "whatsapp:+" + to_wa_id, "Body": part})
                if not last:
                    return None
        return last

    async def audio(self, url: str) -> bytes | None:
        """The key is sent to Twilio only; it redirects to the file storage without it."""
        if not url.startswith("https://api.twilio.com/"):
            return None
        async with httpx.AsyncClient(transport=self._transport, timeout=15, auth=self._auth) as client:
            return await media.download(client, url)

    async def _post(self, client: httpx.AsyncClient, form: dict[str, str]) -> str | None:
        for attempt in (1, 2):
            try:
                async with self._turn:
                    loop = asyncio.get_running_loop()
                    await asyncio.sleep(max(0.0, self._ready - loop.time()))
                    try:
                        response = await client.post(self._url, data=form)
                    finally:
                        self._ready = loop.time() + self._pause
            except httpx.TransportError:
                # The message may already be accepted, sending it again could duplicate it.
                log.warning("Twilio transport failed")
                return None
            try:
                data = response.json()
            except ValueError:
                data = None
            data = data if isinstance(data, dict) else {}
            if response.is_success:
                sid = data.get("sid")
                return sid if isinstance(sid, str) else None
            message = _safe(str(data.get("message", "")), self._auth[1])
            log.warning("Twilio HTTP %s code=%s message=%s", response.status_code, data.get("code"), message)
            if attempt == 2 or not (response.is_server_error or response.status_code == 429):
                return None
        return None


@router.post(PATH)
async def webhook(request: Request, tasks: BackgroundTasks) -> Response:
    config: Settings = request.app.state.settings
    token, base = config.twilio_auth_token, config.public_url
    if not (config.twilio_account_sid and token and base):
        missing = ", ".join(config.twilio_missing)
        log.warning("Twilio webhook called, but these variables are empty: %s", missing)
        raise HTTPException(503, f"Twilio не настроен. Не заполнены переменные: {missing}.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_WEBHOOK:
            raise HTTPException(413)
        raw.extend(chunk)
    pairs = parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)
    # Behind the Render proxy request.url is not the address Twilio signed.
    expected = signature(token.get_secret_value(), base.rstrip("/") + PATH, pairs)
    if not hmac.compare_digest(expected.encode(), request.headers.get("X-Twilio-Signature", "").encode()):
        log.warning("Twilio signature mismatch: the console URL must be exactly %s%s", base.rstrip("/"), PATH)
        raise HTTPException(403)
    params = dict(pairs)
    if params.get("AccountSid") != config.twilio_account_sid:
        raise HTTPException(403)
    tasks.add_task(_process, request.app.state, params)
    return Response("<Response></Response>", media_type="text/xml")


async def _process(state: State, params: dict[str, str]) -> None:
    sender = params.get("WaId") or params.get("From", "").removeprefix("whatsapp:+")
    mid = params.get("MessageSid", "")
    client: TwilioClient | None = state.twilio
    if not sender.isdecimal() or not mid or client is None:
        return
    if (verdict := state.sender_limit.check(sender)) != "ok":
        if verdict == "warn":
            await client.send_text(sender, SLOW_DOWN)
        return
    sid = "wa:" + sender
    now = datetime.now(TZ)
    text = params.get("ButtonPayload") or params.get("Body", "")
    try:
        if pin := bool(params.get("Latitude")):
            text = await geo.from_pin(state.geocoder, params.get("Latitude"), params.get("Longitude")) or ""
        mime = params.get("MediaContentType0", "").split(";")[0]
        if not text and mime.startswith("audio/"):
            sound = await client.audio(params.get("MediaUrl0", ""))
            if heard := await media.answer(state.bot, state.store, "whatsapp", sid, sound, mime, now, mid):
                await client.send_text(sender, heard.text)
            return
        if not text:
            # Media and contacts arrive with an empty body.
            if state.store.claim_message(mid, sid, "whatsapp", "", now):
                await client.send_text(sender, geo.NOT_FOUND if pin else TEXT_ONLY)
            return
        reply = await state.bot.handle_message("whatsapp", sid, text[:1000], now, mid)
        if reply:
            await client.send_text(sender, reply.text)
    except Exception as exc:
        log.warning("Could not process Twilio message: %s", type(exc).__name__)
