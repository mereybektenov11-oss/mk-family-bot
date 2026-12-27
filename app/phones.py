"""WhatsApp recipient formatting. Session identifiers stay unchanged."""

import re


def _digits(value: str) -> str:
    return re.sub("[^0-9]", "", value)


def mask_phone(value: str) -> str:
    digits = _digits(value)
    return "••• •• " + digits[-2:] if len(digits) >= 5 else "••• ••"


def outbound_number(wa_id: str) -> str:
    return "+" + _digits(wa_id)


def alternate_kz_form(wa_id: str) -> str | None:
    digits = _digits(wa_id)
    if re.fullmatch(r"77[0-9]{9}", digits):
        return "78" + digits[1:]
    if re.fullmatch(r"787[0-9]{9}", digits):
        return "7" + digits[2:]
    return None
