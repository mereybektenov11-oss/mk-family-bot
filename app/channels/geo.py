"""The address of a shared location: reverse geocoding by OpenStreetMap (Nominatim)."""

import asyncio
import logging
import re
from time import monotonic

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.nlu import PIN

router = APIRouter()
URL = "https://nominatim.openstreetmap.org/reverse"
# The usage policy of the public server: at most one request a second and a name of the application.
AGENT = "food-order-bot-hackathon/1.0"
REGION = "KZ-15"  # Aktobe region, no restaurant delivers outside it
CACHED = 1000
NOT_FOUND = (
    "Не получилось определить адрес по точке. Напишите улицу и дом текстом.\n"
    "Нүкте бойынша мекенжай анықталмады. Көше мен үйді мәтінмен жазыңыз."
)


class Point(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Geocoder:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.client = httpx.AsyncClient(timeout=5, headers={"User-Agent": AGENT}, transport=transport)
        self.lock = asyncio.Lock()
        self.last = 0.0
        self.known: dict[tuple[float, float], str | None] = {}
        self.waiting = 0

    async def address(self, lat: float, lon: float) -> str | None:
        """Street and house, or None: the guest then types the address."""
        key = (round(lat, 4), round(lon, 4))  # about ten metres
        if key in self.known:
            return self.known[key]
        if self.waiting >= 5:  # a webhook must not queue for longer than a few seconds
            return None
        self.waiting += 1
        try:
            async with self.lock:
                if key in self.known:
                    return self.known[key]
                await asyncio.sleep(max(0.0, self.last + 1 - monotonic()))
                self.last = monotonic()
                response = await self.client.get(
                    URL,
                    params={"format": "jsonv2", "lat": key[0], "lon": key[1], "accept-language": "ru", "zoom": 18},
                )
            response.raise_for_status()
            found = _short(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            logging.getLogger(__name__).warning("Geocoder: %s", type(exc).__name__)
            return None
        finally:
            self.waiting -= 1
        if len(self.known) >= CACHED:
            del self.known[next(iter(self.known))]
        self.known[key] = found
        return found

    async def aclose(self) -> None:
        await self.client.aclose()


def _short(data: object) -> str | None:
    parts = data.get("address") if isinstance(data, dict) else None
    if not isinstance(parts, dict) or parts.get("ISO3166-2-lvl4") != REGION:
        return None
    street = next((parts[k] for k in ("road", "pedestrian", "square", "neighbourhood", "suburb") if parts.get(k)), None)
    if not street:
        return None
    house = parts.get("house_number")
    return f"{street}, {house}" if house else str(street)


async def from_pin(geocoder: Geocoder, lat: object, lon: object) -> str | None:
    """A location sent in WhatsApp as the message the guest would have typed."""
    try:
        point = Point.model_validate({"lat": lat, "lon": lon})
    except ValueError:
        return None
    found = await geocoder.address(point.lat, point.lon)
    # "street, house" only: a digit in the name of a street is not a house.
    return PIN + found if found and re.search(r", \d", found) else None


@router.post("/api/geo")
async def locate(point: Point, request: Request) -> dict[str, str]:
    state = request.app.state
    host = request.client.host if request.client else "unknown"
    state.rate_limit.check("geo:" + host, host)
    found = await state.geocoder.address(point.lat, point.lon)
    if not found:
        raise HTTPException(404, "Адрес не определился. Напишите его текстом.")
    return {"address": found}
