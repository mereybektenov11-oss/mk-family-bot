"""Phone numbers are masked before they are logged or shown."""

import re


def _digits(value: str) -> str:
    return re.sub("[^0-9]", "", value)


def mask_phone(value: str) -> str:
    digits = _digits(value)
    return "••• •• " + digits[-2:] if len(digits) >= 5 else "••• ••"


def mask_numbers(text: str) -> str:
    """Hide phone and card numbers that a guest typed into an address or a message."""
    long = r"(?<!\d)\+?\d(?:[\s().\u2010-\u2015-]*\d){9,18}(?!\d)"
    return re.sub(long, lambda m: mask_phone(m[0]), text)
