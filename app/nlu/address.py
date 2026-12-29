"""Flat, entrance, floor: labelled numbers of an address. They are never dishes or guests."""

import re

_LABELS = {
    "кв": r"квартир[а-я]*|кв\.?|п[әа]тер[а-яі]*",
    "подъезд": r"подъезд[а-я]*|подьезд[а-я]*",
    "этаж": r"этаж[а-я]*",
    "домофон": r"(?:код )?домофон[а-я]*|код(?![а-я])",
    "офис": r"офис[а-я]*",
    "корпус": r"корпус[а-я]*",
}
_WORD = "(?:" + "|".join(_LABELS.values()) + ")"
_NUMBER = r"\d{1,4}[а-я]?(?![\w:.])"
_CHANGE = r"(?: поменя[а-я]+| измени[а-я]+| исправь[а-я]+)?"
_PART = re.compile(
    rf"(?<![\w-])(?:"
    rf"(?P<after>{_WORD}){_CHANGE}(?: не {_NUMBER},? а| на| {_NUMBER} емес)? ?(?P<new>{_NUMBER})(?:,? (?:а )?не {_NUMBER})?"
    rf"|(?P<before>{_NUMBER})(?:[- ]?(?:й|ый|ой|ий|ши|шы))? (?P<label>{_WORD}))",
    re.IGNORECASE,
)
# Words that may stand around a part when nothing else is said.
_FILLER = re.compile(
    r"(?<!\w)(?:нет|да|ой|а|и|еще|ещё|тогда|там|у меня|номер|пожалуйста|поменяйте|измените|исправьте|жок|жоқ|в|везите|вези|везти|перепутал[а-я]*|опечатал[а-я]*|цифры|ошиб[а-я]+|забыл[а-я]*|указать)(?!\w)|[\W_]",
    re.IGNORECASE,
)


def split(text: str) -> tuple[str, list[str]]:
    """The message without the labelled parts, and the parts as "кв 15"."""
    parts: dict[str, str] = {}

    def take(match: re.Match[str]) -> str:
        word = (match["after"] or match["label"]).lower()
        label = next(name for name, pattern in _LABELS.items() if re.fullmatch(pattern, word))
        parts[label] = match["new"] or match["before"]
        return " "

    rest = _PART.sub(take, text)
    if not parts:
        return text, []
    rest = re.sub(r"(?: ?,){2,}", ",", re.sub(r"\s+", " ", rest)).strip(" ,.;")
    return "" if not _FILLER.sub("", rest) else rest, [f"{label} {value}" for label, value in parts.items()]


def merge(address: str, parts: list[str]) -> str:
    """The parts written into the address: a known label is replaced, a new one is added at the end."""
    for part in parts:
        label, value = part.split(" ", 1)
        known = rf"(?<![\w-])(?:{_LABELS[label]}) ?{_NUMBER}|(?<![\w-]){_NUMBER} (?:{_LABELS[label]})"
        address, found = re.subn(known, part, address, count=1, flags=re.IGNORECASE)
        if not found:
            address = f"{address.rstrip(' ,.;')}, {label} {value}"
    return address[:300]
