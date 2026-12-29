"""An address outside Aktobe is refused politely; dishes, streets and words that only look like a town are not."""

import json

import pytest

from app.config import ROOT
from app.nlu import NluContext
from app.nlu.rules import parse
from tests.helpers import Chat, cart_chat, raw

REFUSAL = "не в Актобе"
ADDRESS = "ул. Тестовая, 1"

OUTSIDE = [
    "Астана, Кабанбай батыра 10",
    "г. Петропавловск, ул. Мира 5",
    "Хромтау, Абая 3",
    "Кандыагаш, 2 мкр 5",
    "Бишкек, Киевская 10",
    "Оренбург, проспект Победы 1",
    "Усть-Каменогорск, Казахстан 1",
    "Усть Каменогорске, Мира 4",
    "в Алгу, Есет батыра 4",
    "город Шалкар, Жибек жолы 2",
    "Талдыкорган, Жансугурова 7",
    "пос. Мартук, Мира 1",
    "Ташкент, Навои 12",
    "Алматинская область, село Жибек, дом 1",
    "Россия, Орск, Ленина 5",
    "в Конаев, Индустриальная 2",
]
IN_TOWN = [
    "ул. Абая 5",
    "пр. Алии Молдагуловой 46",
    "Актобе, 11 мкр, дом 5",
    "проспект Астана 5",
    "Алматы 15",
    "мкр Астана, дом 4",
    "жк Москва, дом 3",
    "Тараз улица 3",
    "Сатпаева, дом 5",
    "Конаева, дом 5",
    "Актюбинская область, Актобе, Мира 2",
]
NOT_A_TOWN = [
    "алга, оформляйте",
    "сосед орал, хочу плов",
    "ужин для двух семей",
    "мангал сет Ташкент",
    "мангал сет «Ташкент»",
    "казан кебаб по-узбекски",
    "айс-ти ташкентский",
]


def asked_for_address() -> Chat:
    chat = cart_chat(("MK009", 1), fulfilment="delivery", zone="city")
    assert chat.say("дальше").questions == ["address"]
    return chat


def quoted() -> Chat:
    chat = cart_chat(
        ("MK009", 1), fulfilment="delivery", zone="city", address=ADDRESS, payment="cash", time={"asap": True}
    )
    assert chat.say("дальше").kind == "quote"
    return chat


@pytest.mark.parametrize("address", OUTSIDE)
def test_an_address_outside_aktobe_is_refused_politely(address: str) -> None:
    chat = asked_for_address()
    reply = chat.say(address)
    assert REFUSAL in reply.text and "Извините" in reply.text
    assert chat.state.slots.address is None
    assert chat.say("ул. Тестовая, 1").questions != ["address"], "an address in town is accepted afterwards"


@pytest.mark.parametrize("address", IN_TOWN)
def test_an_address_in_aktobe_is_taken(address: str) -> None:
    chat = asked_for_address()
    assert REFUSAL not in chat.say(address).text
    assert chat.state.slots.address


@pytest.mark.parametrize("text", NOT_A_TOWN)
def test_words_that_only_look_like_a_town(text: str) -> None:
    assert parse(text, NluContext()).intent.inquiry != "area"


def test_no_dish_and_no_branch_is_read_as_another_town() -> None:
    data = json.loads((ROOT / "data" / "menu.json").read_text(encoding="utf-8"))
    branches = [branch["address"] for place in data["restaurants"] for branch in place["branches"]]
    texts = [row["name"] for row in raw().values()] + branches
    assert [text for text in texts if parse(text, NluContext()).intent.inquiry == "area"] == []


@pytest.mark.parametrize("text", ["а в Хромтау доставляете?", "привезите в Бишкек, Киевская 10"])
def test_another_town_at_the_quote_changes_nothing(text: str) -> None:
    chat = quoted()
    before = chat.state.quote
    assert REFUSAL in chat.say(text).text
    assert chat.state.quote == before
    assert chat.say("да").kind == "confirmed"


def test_another_town_after_the_order() -> None:
    chat = quoted()
    chat.say("да")
    assert REFUSAL in chat.say("а в Кандыагаш доставите?").text
    assert len(chat.orders) == 1


def test_the_refusal_in_kazakh() -> None:
    reply = asked_for_address().say("Қандыағаш, Абай көшесі 5")
    assert "Ақтөбеде емес" in reply.text and "Кешіріңіз" in reply.text
