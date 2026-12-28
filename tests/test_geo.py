import asyncio

import httpx
from fastapi.testclient import TestClient

from app.channels import geo
from app.config import Settings
from app.main import create_app
from app.store import Store
from tests.helpers import cart_chat

AKTOBE = {"ISO3166-2-lvl4": "KZ-15", "road": "улица Менделеева", "house_number": "18"}


def geocoder(address: dict[str, str], status: int = 200) -> geo.Geocoder:
    return geo.Geocoder(httpx.MockTransport(lambda _: httpx.Response(status, json={"address": address})))


def client(found: geo.Geocoder) -> TestClient:
    app = create_app(Settings(_env_file=None, llm_provider="none"), store=Store("sqlite://"))
    test = TestClient(app)
    test.__enter__()
    app.state.geocoder = found
    return test


def test_point_becomes_street_and_house() -> None:
    response = client(geocoder(AKTOBE)).post("/api/geo", json={"lat": 50.28, "lon": 57.2})
    assert response.json() == {"address": "улица Менделеева, 18"}


def test_outside_the_region_or_failure_gives_no_address() -> None:
    for found in (geocoder(AKTOBE | {"ISO3166-2-lvl4": "KZ-75"}), geocoder(AKTOBE, 503), geocoder({})):
        assert client(found).post("/api/geo", json={"lat": 50.28, "lon": 57.2}).status_code == 404
    assert client(geocoder(AKTOBE)).post("/api/geo", json={"lat": 500, "lon": 0}).status_code == 422


def test_pin_reads_as_a_typed_address() -> None:
    text = asyncio.run(geo.from_pin(geocoder(AKTOBE), "50.28", "57.2"))
    assert text == "Мой адрес: улица Менделеева, 18"
    assert asyncio.run(geo.from_pin(geocoder(AKTOBE), None, "x")) is None


def test_next_order_keeps_the_address_and_shows_it_for_confirmation() -> None:
    chat = cart_chat(("MK001", 2), fulfilment="delivery", zone="city", address="ул. Примерная 5")
    chat.say("как можно скорее, картой")
    assert chat.say("да").kind == "confirmed"
    chat.say("хочу донер из курицы")
    assert chat.state.slots.address == "ул. Примерная 5"
    assert chat.state.stage != "handed_off" and len(chat.orders) == 1
