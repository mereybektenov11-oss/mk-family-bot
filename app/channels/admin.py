"""The owner's panel: sign in, orders with their statuses, what guests look for."""

import hmac
import re
import secrets
from datetime import datetime
from time import monotonic, time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.config import DEMO_PASSWORD, ROOT, Settings
from app.demand import CUISINES, analytics, period_start
from app.domain import TZ, OrderStatus, RestaurantName
from app.nlu import lexicon as lex
from app.phones import mask_phone
from app.replies import tidy_portion
from app.store import OrderRow
from app.text import fold

router = APIRouter()
COOKIE = "mk_admin"
HOURS = 12
MAX_FAILURES = 10
MAX_FAILURES_TOGETHER = 100  # the address comes from a header, a guesser can change it
EVERYBODY = "*"
FAILURE_WINDOW = 300
MAX_ADDRESSES = 5000
MAX_ORDERS = 10_000
MAX_EVENTS = 100_000
SHOWN_ORDERS = 200
PICTURES = ROOT / "app/static"
# Only dishes with a picture on the restaurant's site. Some dishes share one there.
PHOTOS = frozenset(file.stem for file in (PICTURES / "dishes").glob("*.webp"))
LOGOS: dict[RestaurantName, str] = {
    "Taksim Fast Food": "taksimfastfood",
    "Wok Point": "wokpoint",
    "Friday": "friday",
    "NAN Cakes&Bakes": "cakesbakes",
    "AFSONA": "afsona",
    "Afsona Family": "afsonafamily",
    "Sarqyt": "sarqyt",
    "Traveler's Coffee": "travelerscoffee",
}
LOGINS = ("админ", "admin")
# The published password only watches. Orders are moved by the owner's own password, if one is set.
Role = Literal["observer", "operator"]
# A cancelled or handed over order is final.
BEFORE: dict[OrderStatus, tuple[OrderStatus, ...]] = {
    "accepted": ("new",),
    "cooking": ("accepted",),
    "handed_over": ("cooking",),
    "cancelled": ("new", "accepted", "cooking"),
}


class Sessions:
    """Signed cookies and a limit of wrong passwords. A restart signs everybody out."""

    def __init__(self) -> None:
        self.key = secrets.token_bytes(32)
        self.failures: dict[str, list[float]] = {}
        self.revoked: set[str] = set()

    def _sign(self, payload: str) -> str:
        return hmac.digest(self.key, payload.encode(), "sha256").hex()

    def issue(self, role: Role = "observer") -> str:
        payload = f"{int(time()) + HOURS * 3600}-{secrets.token_hex(8)}-{role}"
        return f"{payload}.{self._sign(payload)}"

    def valid(self, cookie: str) -> bool:
        payload, _, signature = cookie.partition(".")
        good = hmac.compare_digest(signature.encode(), self._sign(payload).encode())
        return good and cookie not in self.revoked and int(payload.partition("-")[0]) > time()

    def role(self, cookie: str) -> Role | None:
        """Signed with the rest of the cookie: a client cannot promote itself."""
        if not self.valid(cookie):
            return None
        return "operator" if cookie.partition(".")[0].endswith("-operator") else "observer"

    def revoke(self, cookie: str) -> None:
        if self.valid(cookie):
            self.revoked.add(cookie)

    def blocked(self, address: str, together: bool = True) -> bool:
        everybody = self._recent(EVERYBODY)  # counted on every call: this also drops the old entries
        return self._recent(address) >= MAX_FAILURES or (together and everybody >= MAX_FAILURES_TOGETHER)

    def _recent(self, address: str) -> int:
        recent = [at for at in self.failures.pop(address, []) if at > monotonic() - FAILURE_WINDOW]
        if recent:
            self.failures[address] = recent
        return len(recent)

    def failed(self, address: str) -> None:
        for key in (address, EVERYBODY):
            self.failures[key] = [*self.failures.pop(key, []), monotonic()]
        if len(self.failures) > MAX_ADDRESSES:
            del self.failures[next(iter(self.failures))]


def signed_in(request: Request) -> bool:
    sessions: Sessions = request.app.state.admin
    return sessions.valid(request.cookies.get(COOKIE, ""))


def require(request: Request, response: Response) -> Role:
    response.headers["Cache-Control"] = "no-store"
    sessions: Sessions = request.app.state.admin
    role = sessions.role(request.cookies.get(COOKIE, ""))
    if role is None:
        raise HTTPException(401, "Войдите в панель.")
    return role


def require_operator(role: Annotated[Role, Depends(require)]) -> None:
    if role != "operator":
        raise HTTPException(403, "Только просмотр: статусы меняет оператор.")


class Login(BaseModel):
    login: str = Field(max_length=100)
    password: str = Field(max_length=200)


class NewStatus(BaseModel):
    status: Literal["accepted", "cooking", "handed_over", "cancelled"]


@router.get("/admin/login")
def login_page(request: Request) -> Response:
    if signed_in(request):
        return RedirectResponse("/admin", 303)
    return FileResponse(ROOT / "app/static/login.html", headers={"Cache-Control": "no-store"})


@router.get("/admin")
def panel(request: Request) -> Response:
    if not signed_in(request):
        return RedirectResponse("/admin/login", 303)
    return FileResponse(ROOT / "app/static/admin.html", headers={"Cache-Control": "no-store"})


@router.post("/api/admin/login")
async def login(data: Login, request: Request, response: Response) -> dict[str, bool]:
    config: Settings = request.app.state.settings
    sessions: Sessions = request.app.state.admin
    address = request.client.host if request.client else "unknown"
    owner = config.panel_password.get_secret_value()
    # The demo password is published: nothing to guess, and a shared limit would only let a stranger lock the jury out.
    if sessions.blocked(address, together=data.password != DEMO_PASSWORD):
        raise HTTPException(429, "Слишком много попыток. Подождите 5 минут.")
    operator = owner != DEMO_PASSWORD and hmac.compare_digest(data.password.encode(), owner.encode())
    right_password = operator or hmac.compare_digest(data.password.encode(), DEMO_PASSWORD.encode())
    if data.login.strip().casefold() not in LOGINS or not right_password:
        sessions.failed(address)
        raise HTTPException(401, "Неверный логин или пароль.")
    response.set_cookie(
        COOKIE,
        sessions.issue("operator" if operator else "observer"),
        max_age=HOURS * 3600,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return {"ok": True}


@router.post("/api/admin/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    request.app.state.admin.revoke(request.cookies.get(COOKIE, ""))
    response.delete_cookie(COOKIE)
    return {"ok": True}


def _photo(item_id: str) -> str | None:
    return f"/static/dishes/{item_id}.webp" if item_id in PHOTOS else None


# Notes written by the bot itself, safe for anybody to read.
OWN_NOTES = (
    "Гость просит связаться с оператором",
    "Аллергенов названо больше, чем помещается в заказ: уточнить у гостя",
)


def _known(text: str) -> bool:
    """Every word is a dish, an ingredient or a joining word: no name or story can hide in it."""
    words = re.findall(r"\w+", fold(text))
    return bool(words) and all(
        word in ("с", "со", "из", "по", "на", "и", "без")
        or lex.dish_word(word)
        or any(re.fullmatch(pattern, word) for pattern in lex.INGREDIENTS.values())
        for word in words
    )


def _note(note: str, hide: bool) -> str:
    """The published password reads only what the bot wrote or what is plainly food; the rest is hidden."""
    if not hide or note in OWN_NOTES:
        return note
    if note.startswith("Аллерг"):
        allergen = note.partition(": ")[2]
        return note if allergen and _known(allergen) else "Аллергия: уточнить у гостя"
    if note.startswith("Просьба гостя: "):
        return "Просьба гостя скрыта"  # quoted words may hold a name
    dish, mark, word = note.partition(": без ")
    return note if mark and _known(dish) and _known(word) else "Примечание скрыто"


def _public(name: str) -> bool:
    """A word the guest typed reaches the watcher only if all of it is food, a cuisine or another chain."""
    return name in CUISINES.values() or _known(name) or bool(re.fullmatch(lex.OTHER_PLACES, name))


def _order(row: OrderRow, hide: bool, moves: bool = True) -> dict[str, Any]:
    quote = row.quote
    phone = row.session_id.removeprefix("wa:")
    return {
        "number": row.number,
        "status": row.status,
        "next": [status for status, before in BEFORE.items() if moves and row.status in before],
        "channel": row.channel,
        "guest": mask_phone(phone) if row.channel == "whatsapp" else None,
        "lang": row.lang,
        "is_test": row.is_test,
        "created_at": row.created_at,
        "restaurant": quote.restaurant,
        "logo": f"/static/restaurants/{LOGOS[quote.restaurant]}.webp",
        "lines": [
            {
                "name": line.name,
                "portion": tidy_portion(line.portion),
                "qty": line.qty,
                "amount": line.amount,
                "photo": _photo(line.item_id),
            }
            for line in quote.lines
        ],
        "total": quote.total,
        "courier": bool(quote.delivery and not quote.delivery.free),
        "fulfilment": quote.slot.fulfilment,
        "branch": quote.slot.branch,
        "address": None if hide else quote.address,
        "address_hidden": bool(quote.address) and hide,
        "at": quote.slot.at,
        "payment": quote.payment,
        "people": quote.people,
        "notes": [_note(note, hide) for note in quote.operator_notes],
    }


@router.get("/api/admin/data")
def data(
    request: Request,
    role: Annotated[Role, Depends(require)],
    days: Literal["1", "7", "30"] = "7",
    tests: bool = False,
) -> dict[str, Any]:
    state = request.app.state
    now = datetime.now(TZ)
    since = period_start(now, int(days))
    orders = state.store.orders(MAX_ORDERS, since, tests)
    events = state.store.events(since, MAX_EVENTS, tests)
    numbers = analytics(orders, events, state.menu)
    for row in [*numbers["sold"], *(numbers["unsold"] or [])]:
        row["photo"] = _photo(row.pop("id"))
    hide = role != "operator"
    if hide:
        for key in ("asked", "missing"):
            rows = numbers[key]
            numbers[key] = [row for row in rows if _public(row["name"])]
            if unnamed := sum(row["count"] for row in rows if not _public(row["name"])):
                numbers[key].append({"name": "другие запросы: названия видит оператор", "count": unnamed})
    return {
        "role": role,
        "since": since,
        "now": now,
        "test_orders": state.store.count_test_orders(since),
        "orders": [_order(order, hide, not hide) for order in orders[:SHOWN_ORDERS]],
        "more_orders": max(0, len(orders) - SHOWN_ORDERS),
        "analytics": numbers,
    }


@router.post("/api/admin/orders/{number}/status", dependencies=[Depends(require_operator)])
def change(number: Annotated[int, Path(ge=1, le=2**31 - 1)], new: NewStatus, request: Request) -> dict[str, bool]:
    if not request.app.state.store.set_order_status(number, new.status, BEFORE[new.status]):
        raise HTTPException(409, "Статус уже изменился. Обновите список.")
    return {"ok": True}
