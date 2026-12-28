import asyncio

import httpx
from fastapi.testclient import TestClient

from app.channels import geo
from app.config import Settings
from app.main import create_app
from app.nlu import context, understand
from app.store import Store
from tests.helpers import Chat, cart_chat, menu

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
    assert text == "📍 Адрес: улица Менделеева, 18"
    assert asyncio.run(geo.from_pin(geocoder(AKTOBE), None, "x")) is None


def ordered(zone: str, address: str) -> Chat:
    chat = cart_chat(("MK001", 2), fulfilment="delivery", zone=zone, address=address)
    chat.say("как можно скорее, картой")
    assert chat.say("да").kind == "confirmed"
    chat.say("хочу донер из курицы")
    assert chat.state.slots.address is None and chat.state.slots.zone is None
    return chat


def test_next_order_offers_the_address_and_takes_it_only_on_yes() -> None:
    chat = ordered("city", "ул. Примерная 5")
    reply = chat.say("доставка по городу")
    while "address" not in reply.questions:
        reply = chat.say("нет")
    assert "ул. Примерная 5" in reply.text
    chat.say("да")
    assert chat.state.slots.address == "ул. Примерная 5"


def test_address_of_another_zone_is_not_offered() -> None:
    chat = ordered("suburb", "Заречный, ул. Садовая 3")
    reply = chat.say("доставка по городу")
    while "address" not in reply.questions:
        reply = chat.say("нет")
    assert "Садовая" not in reply.text


def test_pin_is_never_read_as_a_dish_or_an_option() -> None:
    ctx = context(menu(), cart_chat(("MK001", 1)).state)
    for place in ("квартал Самал, 4", "12-й микрорайон, 5", "Заречный, 3"):
        intent = asyncio.run(understand("📍 Адрес: " + place, ctx, None))
        assert (intent.address, intent.dish_query, intent.option) == (place, None, None)


def test_street_with_a_number_but_no_house_is_no_address() -> None:
    street = {"ISO3166-2-lvl4": "KZ-15", "road": "проспект 312 Стрелковой дивизии"}
    assert asyncio.run(geo.from_pin(geocoder(street), 50.28, 57.2)) is None


def test_yes_after_another_reply_does_not_take_the_old_address() -> None:
    chat = ordered("city", "ул. Примерная 5")
    reply = chat.say("доставка по городу")
    while "address" not in reply.questions:
        reply = chat.say("нет")
    chat.say("ыыыы")
    chat.say("да")
    assert chat.state.slots.address is None
