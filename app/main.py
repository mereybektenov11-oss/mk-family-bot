"""Application wiring."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime
from importlib import import_module
from typing import Protocol

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import dashboard
from app.channels import admin, d360, twilio, web, whatsapp
from app.channels.limits import SenderLimit
from app.channels.media import MAX_AUDIO
from app.config import ROOT, Settings, get_settings
from app.domain import Channel, Reply
from app.menu import load_menu
from app.service import Bot
from app.store import Store

MAX_BODY = 16_384


class HideQuery(logging.Filter):
    """Meta sends the verify token in the query string, the 360dialog address ends with a secret: keep both out."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, *rest = record.args
            record.args = (client, method, d360.hide_token(str(path).split("?")[0]), *rest)
        return True


class ChatBot(Protocol):
    async def handle_message(
        self, channel: Channel, session_id: str, text: str, now: datetime, message_id: str | None = None
    ) -> Reply | None: ...


def create_app(settings: Settings | None = None, bot: ChatBot | None = None, store: Store | None = None) -> FastAPI:
    # Without this the INFO lines with WhatsApp delivery statuses would be lost under uvicorn.
    logging.basicConfig(
        level=(settings or get_settings()).log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)

    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, HideQuery) for item in access.filters):
        access.addFilter(HideQuery())

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            state = application.state
            config = settings or get_settings()
            state.settings = config
            db = store if store is not None else Store(config.database_url)
            if store is None:
                stack.callback(db.engine.dispose)
            db.hide_rehearsal()
            state.store = db
            state.dashboard = dashboard.Dashboard(config, db)
            state.admin = admin.Sessions()
            state.menu = load_menu()
            state.rate_limit = web.RateLimit()
            state.voice_limit = web.RateLimit(per_session=10)
            state.sender_limit = SenderLimit()
            state.whatsapp = None
            if config.whatsapp_token and config.whatsapp_phone_number_id:
                state.whatsapp = whatsapp.WhatsAppClient(
                    config.whatsapp_token.get_secret_value(),
                    config.whatsapp_phone_number_id,
                    config.whatsapp_api_version,
                )
            state.d360 = None
            if config.d360_api_key:
                state.d360 = d360.D360Client(config.d360_api_key.get_secret_value())
                if config.public_url:  # the guest's messages come to the address where the service runs now
                    hook = asyncio.create_task(state.d360.set_webhook(config.public_url))
                    stack.callback(hook.cancel)
            state.twilio = None
            if config.twilio_account_sid and config.twilio_auth_token:
                state.twilio = twilio.TwilioClient(
                    config.twilio_account_sid, config.twilio_auth_token.get_secret_value(), config.twilio_from
                )
            if bot is None:
                providers = []
                if config.llm_enabled and config.llm_api_key:
                    for model in filter(None, (config.llm_model, config.llm_spare_model)):
                        gemini = import_module("app.nlu.gemini").GeminiProvider(
                            api_key=config.llm_api_key.get_secret_value(),
                            model=model,
                            timeout_s=config.llm_timeout_s,
                        )
                        stack.push_async_callback(gemini.aclose)
                        providers.append(gemini)
                state.bot = Bot(state.menu, db, providers, providers[-1] if providers else None)
            else:
                state.bot = bot
            yield

    application = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    application.include_router(web.router)
    application.include_router(admin.router)
    application.include_router(dashboard.router)
    application.include_router(whatsapp.router)
    application.include_router(twilio.router)
    application.include_router(d360.router)
    application.mount("/static", StaticFiles(directory=ROOT / "app/static"), name="static")

    @application.get("/health")
    async def health() -> dict[str, str | bool | None]:
        config: Settings = application.state.settings
        return {
            "status": "ok",
            "llm": config.llm_enabled,
            "whatsapp": config.whatsapp_enabled or config.twilio_enabled or config.d360_enabled,
            "d360": config.d360_enabled,
            "twilio": config.twilio_enabled,
            "storage": application.state.store.engine.dialect.name,
            "commit": (config.commit or "")[:7] or None,
        }

    @application.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        # The default answer repeats the whole input.
        return JSONResponse({"detail": "Неверный запрос."}, 422)

    @application.middleware("http")
    async def headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        size = request.headers.get("content-length", "")
        limit = MAX_AUDIO if request.url.path == "/api/voice" else MAX_BODY
        if (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and request.url.path.startswith("/api/")
            and (not size.isdecimal() or "transfer-encoding" in request.headers)
        ):
            response: Response = JSONResponse({"detail": "Нужен заголовок Content-Length."}, 411)
        elif request.url.path.startswith("/api/") and size.isdecimal() and int(size) > limit:
            response = JSONResponse({"detail": "Слишком большой запрос."}, 413)
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        if request.url.path in ("/dashboard", "/static/dashboard.html"):
            response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    return application


app = create_app()
