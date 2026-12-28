"""Owner dashboard. Public shell, protected data. The jury has its own password and only looks at test orders."""

import hmac
import re
from collections import deque
from datetime import datetime
from time import monotonic, time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, SecretStr

from app.analytics import CUISINES, LABELS, PRODUCT_KEYS, Period, by_hour, calculate, period_start, summary
from app.config import ROOT, Settings
from app.domain import TZ, OrderStatus, RestaurantName
from app.insights import GeminiWriter, Insights, InsightWriter
from app.menu import load_menu
from app.nlu.lexicon import INGREDIENTS, dish_word
from app.phones import mask_numbers, mask_phone
from app.store import OrderRow, SampleOverflow, Store

router = APIRouter()
TTL = 12 * 3600
NEXT = {"new": "accepted", "accepted": "cooking", "cooking": "handed_over"}


Role = Literal["owner", "jury"]


def secret(value: SecretStr | None) -> bytes:
    return value.get_secret_value().encode() if value else b""


class Dashboard:
    def __init__(self, settings: Settings, store: Store):
        self.store = store
        self.key = secret(settings.dashboard_password)
        self.jury_key = secret(settings.dashboard_jury_password)
        if self.jury_key and hmac.compare_digest(self.key, self.jury_key):
            self.key = b""  # equal passwords: whoever knows one could sign the cookie of the owner
        self.attempts: deque[tuple[float, str]] = deque()
        self.menu = load_menu()
        writer: InsightWriter | None = None
        if settings.llm_enabled and settings.llm_api_key:
            # The spare model: the main one keeps its free calls for the guests.
            model = settings.llm_spare_model or settings.llm_model
            writer = GeminiWriter(settings.llm_api_key.get_secret_value(), model, settings.llm_timeout_s)
        self.insights = Insights(writer)

    def passwords(self) -> list[tuple[Role, bytes]]:
        both: list[tuple[Role, bytes]] = [("jury", self.jury_key), ("owner", self.key)]
        return [(role, key) for role, key in both if key]


def sign(key: bytes, expires: int, role: Role = "owner") -> str:
    return f"{expires}." + hmac.digest(key, f"{role}:{expires}".encode(), "sha256").hex()


def secure(request: Request) -> bool:
    return (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )


def check_origin(request: Request) -> None:
    scheme = "https" if secure(request) else "http"
    if request.headers.get("x-dashboard") != "1" or request.headers.get("origin") != f"{scheme}://{request.url.netloc}":
        raise HTTPException(403, "Запрос с другого сайта запрещён.")


class Login(BaseModel):
    password: SecretStr


@router.get("/dashboard")
def page() -> FileResponse:
    return FileResponse(ROOT / "app/static/dashboard.html")


@router.post("/api/login")
async def login(request: Request, response: Response, data: Login) -> dict[str, bool]:
    check_origin(request)
    d: Dashboard = request.app.state.dashboard
    if not d.passwords():
        raise HTTPException(503, "Панель закрыта. Пароль владельца не задан.")
    host = request.client.host if request.client else ""
    now = monotonic()
    while d.attempts and d.attempts[0][0] <= now - 60:
        d.attempts.popleft()
    if len(d.attempts) >= 200 or sum(ip == host for _, ip in d.attempts) >= 10:
        raise HTTPException(429, "Слишком много попыток. Повторите через минуту.")
    d.attempts.append((now, host))
    said = data.password.get_secret_value().encode()
    found = [(role, key) for role, key in d.passwords() if hmac.compare_digest(said, key)]
    if not found:
        raise HTTPException(401, "Неверный пароль.")
    role, key = found[0]
    response.set_cookie(
        "owner",
        sign(key, int(time()) + TTL, role),
        max_age=TTL,
        httponly=True,
        secure=secure(request),
        samesite="strict",
        path="/api",
    )
    return {"ok": True}


def viewer(request: Request) -> Role:
    """Whose cookie it is. The jury knows its own key, so the role is a part of the signed text."""
    d: Dashboard = request.app.state.dashboard
    token = request.cookies.get("owner", "")
    expires = int(token.split(".")[0]) if re.fullmatch(r"[0-9]{1,12}\.[a-f0-9]{64}", token) else 0
    role = next((role for role, key in d.passwords() if hmac.compare_digest(token, sign(key, expires, role))), None)
    if role is None or expires <= time():
        raise HTTPException(401, "Войдите в панель.")
    if request.method != "GET":
        check_origin(request)
    return role


def owner(role: Annotated[Role, Depends(viewer)]) -> None:
    if role != "owner":
        raise HTTPException(403, "Вход для жюри открывает только просмотр.")


@router.post("/api/logout", dependencies=[Depends(viewer)])
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie("owner", path="/api", httponly=True, samesite="strict")
    return {"ok": True}


class Sample:
    def __init__(
        self,
        request: Request,
        role: Annotated[Role, Depends(viewer)],
        period: Period = "today",
        tests: Literal["show", "hide"] = "show",
        restaurant: RestaurantName | None = None,
    ):
        d: Dashboard = request.app.state.dashboard
        self.d = d
        self.jury = role == "jury"
        self.now = datetime.now(TZ)
        self.restaurant = restaurant
        self.hide = tests == "hide" and not self.jury
        self.start = start = period_start(period, self.now)
        name = request.url.path.rsplit("/", 1)[1]
        number = request.path_params.get("number")
        if number is not None and not 0 < int(number) < 2**32:
            raise HTTPException(404, "Заказ не найден.")
        try:
            self.rows, self.events = d.store.sample(
                start,
                self.now,
                self.hide,
                name in ("analytics", "products", "insights"),
                int(number) if number else None,
                self.jury,
            )
        except SampleOverflow:
            raise HTTPException(413, "Слишком много данных. Выберите меньший период.") from None
        self.selected = [o for o in self.rows if not restaurant or o.quote.restaurant == restaurant]
        self.meta = {
            "period": {"from": start, "to": self.now, "label": LABELS[period]},
            "calculated_at": self.now,
            "sample_size": len(self.selected),
            "role": role,
        }

    def one(self) -> OrderRow:
        if not self.selected:
            raise HTTPException(404, "Заказ не найден.")
        return self.selected[0]


Data = Annotated[Sample, Depends()]


ALLERGY = "Аллергия: "


def known_allergy(note: str) -> str:
    """A guest may have typed anything as an allergen: only foods from our own list are shown to the jury."""
    return note if note.removeprefix(ALLERGY) in INGREDIENTS else ALLERGY + "указана гостем"


def brief(o: OrderRow, now: datetime) -> dict[str, Any]:
    q = o.quote
    return dict(
        number=o.number,
        channel=o.channel,
        lang=o.lang,
        status=o.status,
        created_at=o.created_at,
        restaurant=q.restaurant,
        total=q.total,
        is_test=o.is_test,
        slot=q.slot,
        allergy=any("аллерг" in note.casefold() for note in q.operator_notes),
        waiting_seconds=int((now - o.created_at).total_seconds()),
    )


@router.get("/api/orders")
def orders(s: Data) -> dict[str, Any]:
    return (
        s.meta
        | summary(s.selected, s.now)
        | dict(
            hours=by_hour(s.selected),
            forgotten=s.d.store.forgotten(s.start, s.hide, s.restaurant, s.jury) if s.start else 0,
            orders=[brief(o, s.now) for o in s.selected],
            restaurants=[r.name for r in s.d.menu.restaurants],
        )
    )


@router.get("/api/orders/{number:int}")
def detail(number: int, s: Data) -> dict[str, Any]:
    o = s.one()
    messages, history = s.d.store.details(o)
    hidden = {
        "address": o.quote.address and mask_numbers(o.quote.address),
        "operator_notes": [mask_numbers(note) for note in o.quote.operator_notes],
    }
    if s.jury:  # a tester may have typed a real address or name
        messages = []
        hidden = {
            "address": "скрыт" if o.quote.address else None,
            "operator_notes": sorted({known_allergy(n) for n in o.quote.operator_notes if n.startswith(ALLERGY)}),
        }
    return (
        s.meta
        | brief(o, s.now)
        | o.quote.model_dump(exclude={"id"})
        | hidden
        | dict(
            phone=mask_phone(o.session_id) if o.channel == "whatsapp" and not s.jury else None,
            payment_label="оплата имитируется",
            messages=[mask_numbers(text) for text in messages],
            history=history,
        )
    )


class Change(BaseModel):
    status: OrderStatus
    expected: OrderStatus


@router.patch("/api/orders/{number:int}/status", dependencies=[Depends(owner)])
def change(number: int, data: Change, s: Data) -> dict[str, Any]:
    old = s.one().status
    if (
        old != data.expected
        or old not in NEXT
        or data.status not in ("cancelled", NEXT[old])
        or not s.d.store.transition(number, old, data.status, s.now)
    ):
        raise HTTPException(409, "Статус изменился или переход недоступен. Обновите заказ.")
    return s.meta | dict(number=number, status=data.status)


def figures(s: Sample) -> dict[str, Any]:
    metrics = calculate(s.rows, s.events, s.d.menu, s.now, s.restaurant)
    if s.jury:  # a searched word is typed by a guest and may be a name: only foods and cuisines are shown
        for key in ("popular", "missing"):
            metrics[key] = {
                word: times
                for word, times in metrics[key].items()
                if word in CUISINES.values() or all(dish_word(part) for part in word.split())
            }
    return metrics


@router.get("/api/analytics")
def analytics(s: Data) -> dict[str, Any]:
    return s.meta | figures(s)


@router.get("/api/products")
def products(s: Data) -> dict[str, Any]:
    metrics = figures(s)
    return s.meta | {k: metrics[k] for k in PRODUCT_KEYS}


@router.get("/api/insights")
def insights(s: Data) -> dict[str, Any]:
    metrics = figures(s)
    items = s.d.insights.write(metrics, s.now)
    return s.meta | dict(
        count=metrics["count"],
        insights=items,
        note=None if items else "Данных пока мало. Выводы появятся после 10 подтверждённых заказов.",
    )
