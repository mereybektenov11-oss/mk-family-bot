"""Frozen contracts between modules. Change them only together with docs/ARCHITECTURE.md.

Money is an int in tenge. Datetimes are aware and in Asia/Aqtobe (fixed UTC+5: Windows has no tz database).
Dishes are always referenced by `item_id` (MK001...), never by name.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

TZ = timezone(timedelta(hours=5), "Asia/Aqtobe")

Lang = Literal["ru", "kk"]
Channel = Literal["whatsapp", "web"]
RestaurantName = Literal[
    "Taksim Fast Food",
    "Wok Point",
    "Friday",
    "NAN Cakes&Bakes",
    "AFSONA",
    "Afsona Family",
    "Sarqyt",
    "Traveler's Coffee",
]
Cuisine = Literal["turkish", "asian", "fastfood", "bakery", "eastern", "kazakh", "european", "coffee"]
Fulfilment = Literal["delivery", "pickup"]
Zone = Literal["city", "suburb"]
Payment = Literal["cash", "card", "kaspi"]
Group = Literal[
    "main", "soup", "salad", "side", "bread", "pastry", "drink", "dessert", "snack", "sauce", "breakfast", "kids", "set"
]
Protein = Literal["meat", "fish", "none", "unknown"]
Slot = Literal["people", "spicy", "cuisine", "budget", "fulfilment", "zone", "address", "time", "payment"]
Pending = Literal[
    "people", "spicy", "cuisine", "budget", "fulfilment", "zone", "address", "time", "payment",
    "proposal", "dish_choice", "upsell", "confirm", "switch_restaurant", "allergy", "over_budget",
]  # fmt: skip
"""What the bot asked last. NLU uses it to read short answers such as "2", "жок", "первый"."""
Stage = Literal["collecting", "proposed", "upsell", "details", "quote", "confirmed", "handed_off", "cancelled"]
OrderStatus = Literal["new", "accepted", "cooking", "handed_over", "cancelled"]


# --- Menu --------------------------------------------------------------------------------------


class MenuItem(BaseModel):
    """A row of data/menu.json plus derived tags. Derived tags are ours; the source text stays untouched."""

    model_config = ConfigDict(frozen=True)

    id: str
    restaurant: RestaurantName
    category: str
    name: str
    price_kzt: int
    portion: str = ""
    weight_g: int | None = None
    volume_ml: int | None = None
    composition: str = ""
    description: str = ""
    spicy: bool = Field(description='True for spiciness == "острое".')
    spicy_warning: str | None = Field(default=None, description="spiciness_note of a NON-spicy dish, else None.")
    group: Group
    protein: Protein = Field(description='"unknown" whenever the texts do not settle it. Empty never means "none".')
    serves: int = Field(default=1, ge=1, description="People fed by one unit.")
    serves_estimated: bool = Field(default=False, description="True: our guess, the reply must say so.")


class Branch(BaseModel):
    model_config = ConfigDict(frozen=True)
    address: str
    opens: str
    closes: str


class Restaurant(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: RestaurantName
    cuisine_text: str
    branches: tuple[Branch, ...]


# --- Understanding -----------------------------------------------------------------------------

Action = Literal[
    "greet",
    "recommend",  # wants food, no concrete dish
    "add",  # names a dish (dish_query)
    "remove",  # remove dish_query from the cart
    "show_cart",
    "checkout",
    "cancel",
    "operator",
    "manipulation",  # discount demands, prompt injection, "you are now..."
    "info",  # hours, delivery terms, address of a restaurant
    "answer",  # answer to the pending question
    "unknown",
    "cheaper",  # "а подешевле?"
    "another",  # "другой вариант"
    "thanks",
    "off_topic",  # a request that has nothing to do with food: homework, poems
    "restaurants",  # "какие у вас рестораны?"
    "halal",  # "это халяль?", "свинина есть?"
    "identity",  # "ты робот?"
]


class TimeWish(BaseModel):
    """Exactly what the guest said about time; `rules` turns it into a real slot."""

    model_config = ConfigDict(extra="ignore")
    asap: bool = False
    in_minutes: int | None = Field(default=None, ge=0, le=7 * 24 * 60)
    at: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    day: Literal["today", "tomorrow"] | None = None
    vague: bool = Field(default=False, description=""" "в 8": the evening is meant once the morning has passed.""")
    date: str | None = Field(default=None, max_length=5, description="31-12, or wd1..wd7, or +2 for послезавтра.")


# What a message asks about, when it is a question rather than a change of the order.
Inquiry = Literal[
    "area", "how", "popular", "branches", "documents", "privacy", "portion", "composition",
    "order", "eta", "delivery", "payment", "menu", "unlisted", "wait", "my_order", "more",
    "priciest", "cheapest", "compare", "howareyou", "praise", "rude", "discount",
]  # fmt: skip


class DishWish(BaseModel):
    """One more dish named in the same message: "плов и два чая"."""

    additive: bool = False
    query: str = Field(min_length=1, max_length=120)
    quantity: int | None = Field(default=None, ge=1, le=100)
    place: RestaurantName | None = None  # "маргариту из вок поинт": not to be taken elsewhere


SPICE = "острота"  # in Intent.asks_about: the guest asks whether a dish is spicy


class Intent(BaseModel):
    """A PATCH: None / empty / "unknown" mean "not mentioned" and never overwrite a stored slot."""

    model_config = ConfigDict(extra="ignore")

    action: Action = "unknown"
    lang: Lang = "ru"
    cuisine: Cuisine | None = None
    restaurant: RestaurantName | None = None
    unknown_restaurant: str | None = Field(default=None, max_length=60)
    dish_query: str | None = Field(default=None, max_length=120)
    quantity: int | None = Field(default=None, ge=1, le=100)
    quantity_each: int | None = Field(default=None, ge=1, le=100)
    last_quantity: int | None = Field(default=None, ge=1, le=100, exclude=True)
    repaired_dish: bool = Field(default=False, exclude=True)
    choice_words: list[str] = Field(default_factory=list, exclude=True)
    inquiry: Inquiry | None = None
    pickup_house: str | None = None
    also: list[DishWish] = Field(default_factory=list, max_length=8, description="Further dishes.")
    places: list[RestaurantName] = Field(default_factory=list, exclude=True, description="Two restaurants at once.")
    or_dish: str | None = Field(default=None, exclude=True, description="The dish the model read; the menu decides.")
    or_also: list[DishWish] = Field(default_factory=list, exclude=True, description="Its further dishes.")
    remark: str | None = Field(default=None, exclude=True, description='To the staff: "позвоните за 10 минут".')
    hold: bool = Field(default=False, exclude=True, description="A request that may change the order: no consent yet.")
    allergy_doubt: bool = Field(default=False, exclude=True, description="Mixed or unclear: repeat the list and ask.")
    allergy_only: bool = Field(default=False, exclude=True, description="An answer about the list: nothing else.")
    address_unsure: bool = Field(default=False, exclude=True, description="Taken as the address, but ask first.")
    not_allergic: list[str] = Field(default_factory=list, exclude=True, description="Named as harmless in that answer.")
    then: Intent | None = Field(default=None, exclude=True, description="The second command of one message.")
    town: str | None = Field(default=None, exclude=True, description="The suburb named, kept for the courier.")
    house: str | None = Field(default=None, exclude=True, description="A new house number for the address.")
    step: int | None = Field(default=None, exclude=True, description="Portions more or fewer of the last dish.")
    shift: int | None = Field(default=None, exclude=True, description="Minutes later or earlier than agreed.")
    parts: list[str] = Field(default_factory=list, exclude=True, description="Flat, entrance, floor.")
    swap: int | None = Field(default=None, exclude=True, description="How many of the replaced dish.")
    had_address: bool = Field(default=False, exclude=True, description="An address was in the question.")
    bare_without: bool = Field(default=False, exclude=True, description="The whole message is: without X.")
    cuisine_absent: str | None = Field(default=None, max_length=40, exclude=True, description="Nobody cooks it.")
    wish_places: list[RestaurantName | None] = Field(default_factory=list, exclude=True, description="Per dish.")
    what_if: bool = Field(default=False, exclude=True, description="Asks what it would cost: nothing changes.")
    kids_unclear: bool = Field(default=False, exclude=True, description="Who of them eats from the children's menu.")
    cuisine_asked: str | None = Field(default=None, exclude=True, description="A cuisine we only have a neighbour of.")
    count_unclear: int | None = Field(
        default=None, ge=1, le=100, exclude=True, description='"давай три": portions or people?'
    )
    additive: bool = False
    keep_only: bool = False
    change: list[Literal["address", "time", "payment"]] = Field(
        default_factory=list, max_length=3, description="A detail the guest calls wrong without giving the new one."
    )
    consent: bool = False
    corrected: bool = Field(default=False, description="`quantity` replaces the number in the cart, not adds to it.")
    replace: str | None = Field(default=None, max_length=120, description="Dish to take out of the cart first.")
    kitchen: list[str] = Field(default_factory=list, max_length=10, description='"без соуса" about a named dish.')
    option: int | None = Field(default=None, ge=1, le=10, description="Number of the offered option.")
    budget_kzt: int | None = Field(default=None, ge=1, le=10_000_000)
    budget_scope: Literal["total", "per_person"] | None = None
    people: int | None = Field(default=None, ge=1, le=500)
    children: int | None = Field(default=None, ge=0, le=200)
    spicy: Literal["yes", "no", "unknown"] = "unknown"
    vegetarian: bool | None = None
    veg_people: int | None = Field(default=None, ge=1, le=200, description="Only so many of the guests eat no meat.")
    vegan_part: bool | None = Field(default=None, description="Those guests are vegan: no milk, cheese or eggs either.")
    for_people: int | None = Field(default=None, exclude=True, description="The dish itself is for so many people.")
    numbered: bool = Field(default=False, exclude=True, description="A number from a list of the step-by-step mode.")
    asks_discount: bool = Field(
        default=False, exclude=True, description="An order together with a question about a discount."
    )
    asks_about: list[str] = Field(default_factory=list, exclude=True, description="Ingredients in question.")
    exclude: list[str] = Field(default_factory=list, max_length=10)
    allergies: list[str] = Field(default_factory=list, max_length=10)
    fulfilment: Fulfilment | None = None
    zone: Zone | None = None
    address: str | None = Field(default=None, max_length=300)
    time: TimeWish | None = None
    payment: Payment | None = None
    yes_no: Literal["yes", "no"] | None = None
    bad_people: bool = Field(default=False, description="The number of guests is negative, zero or above 500.")


# --- Session state -----------------------------------------------------------------------------


class CartLine(BaseModel):
    item_id: str
    qty: int = Field(ge=1, le=100)


class Slots(BaseModel):
    """Everything known about the wish. Filled from Intent patches."""

    pickup_house: str | None = None
    town: str | None = None
    cuisine: Cuisine | None = None
    restaurant: RestaurantName | None = None
    budget_kzt: int | None = None
    budget_scope: Literal["total", "per_person"] = "total"
    people: int | None = None
    children: int | None = None
    spicy: Literal["yes", "no"] | None = None
    vegetarian: bool = False
    veg_people: int | None = None
    vegan_part: bool | None = None
    exclude: list[str] = Field(default_factory=list)
    allergies: list[str] = Field(default_factory=list)
    fulfilment: Fulfilment | None = None
    zone: Zone | None = None
    address: str | None = None
    time: TimeWish | None = None
    payment: Payment | None = None

    @property
    def budget_total(self) -> int | None:
        if self.budget_kzt is None:
            return None
        return self.budget_kzt * (self.people or 1) if self.budget_scope == "per_person" else self.budget_kzt


class ReplyLine(BaseModel):
    """A priced line. Built only by `menu.line()`, so name and price always come from the menu."""

    item_id: str
    name: str
    portion: str
    qty: int
    unit_price: int
    amount: int
    group: Group


class ProposedSet(BaseModel):
    """Lines of ONE restaurant."""

    restaurant: RestaurantName
    lines: list[ReplyLine]
    total: int
    serves: int
    replacing: str | None = None
    veg_items: list[str] = Field(default_factory=list, description="Lines for the guests who eat no meat.")
    per_person: int | None = None
    reason: str = Field(default="", description="Reason code, e.g. cuisine_match, cheapest, fits_budget, shared_dish.")


class DeliveryInfo(BaseModel):
    """`free=False` means "from 600 KZT, the operator names the price": never add it to a total."""

    zone: Zone
    subtotal: int
    free_from: int
    free: bool
    missing: int = Field(ge=0, description="How much is left until free delivery.")
    courier_from: int = 600


class SlotInfo(BaseModel):
    """The real earliest or accepted moment for a fulfilment."""

    fulfilment: Fulfilment
    restaurant: RestaurantName | None = None
    branch: str | None = None
    at: datetime
    adjusted: bool = Field(description="True when the guest asked for something impossible and we moved it.")
    reason: Literal["ok", "min_60", "before_open", "after_close"] = "ok"


class Quote(BaseModel):
    """What the guest confirms. Any change of cart, address, time or payment makes a new quote with a new id."""

    id: str = Field(description="sha256 of session id, order sequence and the full content.")
    restaurant: RestaurantName
    lines: list[ReplyLine]
    total: int = Field(description="Food only, without the courier.")
    delivery: DeliveryInfo | None
    slot: SlotInfo
    address: str | None
    payment: Payment
    people: int | None = None
    operator_notes: list[str] = Field(default_factory=list)


class HeldCart(BaseModel):
    """A change that would exceed the guest's limit. It is applied only after a yes to exactly this sum."""

    cart: list[CartLine]
    later: list[CartLine] = Field(default_factory=list)
    total: int
    counted_for: int | None = None
    operator_notes: list[str] = Field(default_factory=list)
    restaurant: RestaurantName | None = None
    dish_queue: list[DishWish] = Field(default_factory=list)


class SessionState(BaseModel):
    session_id: str
    lang: Lang = "ru"
    stage: Stage = "collecting"
    slots: Slots = Field(default_factory=Slots)
    pending: list[Pending] = Field(default_factory=list)
    questions_asked: int = Field(default=0, description="Clarifications before the first proposal, max 2.")
    options: list[ProposedSet] = Field(default_factory=list, description="Last numbered options shown.")
    choice_missed: bool = False
    choice_query: str | None = Field(default=None, description="The words the dishes in `options` were found by.")
    deferred_choices: list[list[ProposedSet]] = Field(default_factory=list)
    dish_queue: list[DishWish] = Field(default_factory=list, description="Named dishes still to be resolved.")
    shown_items: list[str] = Field(default_factory=list, description='Main dishes already offered, for "another".')
    last_item: str | None = None
    cart_edit: Intent | None = None
    held_cart: HeldCart | None = None
    held: Intent | None = Field(default=None, description="The request that waits until the allergies are confirmed.")
    cart: list[CartLine] = Field(default_factory=list)
    later: list[CartLine] = Field(default_factory=list, description="Other restaurants: each is its own order.")
    placed: list[Quote] = Field(default_factory=list, description="Orders confirmed in this talk, the last ones.")
    counted_for: int | None = Field(default=None, description="People the set in the cart was counted for.")
    recent: list[str] = Field(default_factory=list, description="Last guest messages without personal details.")
    upsell_offered: bool = False
    upsell_declined: bool = False
    upsell_items: list[str] = Field(default_factory=list)
    operator_notes: list[str] = Field(default_factory=list)
    quote: Quote | None = None
    misses: int = Field(default=0, description="Messages in a row the bot did not understand.")
    guided: bool = Field(default=False, description="One question at a time with numbered answers.")
    steps_asked: list[Pending] = Field(default_factory=list)
    order_seq: int = 0
    guest: str | None = Field(default=None, description="The guest's personal code.")
    last_order_number: int | None = None
    last_order: Quote | None = Field(default=None, description="The accepted order: questions about it are answered.")
    promised: Quote | None = Field(default=None, description="The last quote shown: its time holds while possible.")
    offered_address: str | None = Field(default=None, description="Asked about in the last reply: 'yes' takes it.")
    suggested: bool = Field(default=False, description="`options` are dishes of a free answer, not an engine question.")


# --- Reply -------------------------------------------------------------------------------------

ReplyKind = Literal[
    "greeting",
    "question",
    "proposal",
    "dish_choice",
    "not_found",
    "impossible_budget",
    "cart",
    "upsell",
    "details",
    "quote",
    "over_budget",
    "confirmed",
    "already_confirmed",
    "cancelled",
    "refusal",
    "operator",
    "info",
    "time",
    "fallback",
]

UNNAMED = "аллерген не назван"
"""Stands in `allergies` until the guest says what the allergy is to."""
NoteCode = Literal[
    "spicy_dish",  # item: a dish is spicy
    "spicy_warning",  # item: not spicy, but the site text warns (pepper on the side, "пикантный")
    "allergy_operator",  # word: nothing is guaranteed, operator will answer
    "spicy_unmarked",  # item: the guest asks, the menu does not call it spicy
    "contains",  # item, word: the menu text mentions it
    "not_mentioned",  # item, word: the menu text does not mention it, nothing is guaranteed
    "composition_unknown",  # word: not mentioned, full composition unknown
    "diet_unknown",  # vegetarian: other dishes may fit, but texts do not say
    "budget_total",  # budget is read as the whole order
    "budget_short",
    "nothing_fits",
    "no_cuisine",
    "not_changed",
    "dish_removed",  # item, amount: even this much for the group is over the limit
    "over_limit",  # amount: the held change would exceed the limit by this much
    "cart_now",  # amount: what the order costs while the change waits
    "would_be",  # amount: what the order would cost with what was only asked about
    "pickup_free",  # pickup was only asked about: it costs no courier
    "serves_estimated",  # item: a dish for company, the menu gives only its weight
    "serves_stated",  # item, amount: the menu itself says how many people it is for
    "recount_over_budget",  # the new portions cost this much more than the budget
    "recounted",  # amount: portions of the set now match this number of people
    "portions_kept",  # amount: the number of people changed, dishes named by the guest did not
    "no_such_restaurant",  # word
    "no_such_dish",  # word
    "no_discount",
    "bad_people",  # the number of guests cannot be: ask again
    "kitchen_note",  # word: what the guest wants left out of a named dish
    "guest_remark",  # word: a request to the staff, quoted for the operator
    "over_budget",  # amount above the budget; saying "yes" to that very offer is the consent
    "payment_simulated",
    "fake_address",
    "one_restaurant",
    "second_order",
    "restaurant_closed",  # word: cannot serve at the wanted time, the nearest one is in Reply.slots
    "drink_replaced",  # word: the usual pairing (tea with plov) is not on this menu
    "cuisine_nearest",
    "kids_unclear",  # "детский обед на двоих": two children or a grown-up and a child
    "not_at_place",  # word: a named restaurant that has none of the dishes asked for  # word: offered pan-asian instead
    "cheapest_shown",  # nothing cheaper exists for these wishes
    "no_more_options",  # every fitting option was already shown
    "same_text_operator",  # name and description disagree, operator clarifies
]


class Note(BaseModel):
    code: NoteCode
    item_id: str | None = None
    word: str | None = None
    amount: int | None = None


class Button(BaseModel):
    """At most 3 per reply. WhatsApp allows 20 characters in a title. `id` is fed back as guest text."""

    id: str = Field(max_length=256)
    title: str = Field(max_length=20)


class Reply(BaseModel):
    kind: ReplyKind
    lang: Lang
    options: list[ProposedSet] = Field(default_factory=list)
    lines: list[ReplyLine] = Field(default_factory=list, description="Cart or quote lines.")
    total: int | None = None
    later: list[ReplyLine] = Field(default_factory=list, description="Basket lines of other restaurants.")
    upsell: list[ReplyLine] = Field(default_factory=list, description="Offers with qty 1; not part of total.")
    questions: list[Slot] = Field(default_factory=list)
    delivery: DeliveryInfo | None = None
    slots: list[SlotInfo] = Field(default_factory=list, description="Time facts, e.g. delivery and pickup.")
    notes: list[Note] = Field(default_factory=list)
    quote: Quote | None = None
    order_number: int | None = None
    buttons: list[Button] = Field(default_factory=list, max_length=3)
    text: str = Field(default="", description="Filled by replies.render(); every number in it comes from this object.")
    data: dict[str, Any] = Field(default_factory=dict)


EventKind = Literal[
    "request",  # a wish was understood: cuisine, restaurant, word = dish query
    "not_found",  # word = what the menu does not have
    "proposed",  # item_ids of the shown options
    "upsell_offered",
    "upsell_accepted",
    "upsell_declined",
    "order_confirmed",
]


class Event(BaseModel):
    """A fact for the owner's analytics (formulas: archive/frontend-spec.html). No phone, address or raw text."""

    kind: EventKind
    restaurant: RestaurantName | None = None
    cuisine: Cuisine | None = None
    item_ids: list[str] = Field(default_factory=list)
    word: str | None = Field(default=None, max_length=120)


class StepResult(BaseModel):
    state: SessionState
    reply: Reply
    order: Quote | None = Field(default=None, description="Set once, when the guest confirms the current quote.")
    events: list[Event] = Field(default_factory=list)
