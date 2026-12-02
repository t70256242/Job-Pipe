"""Pull an advertised salary out of free text.

Structured salary fields are rare (Lever has one, Greenhouse usually does not),
but UK adverts very often state a band in the description. This extracts a
conservative annual figure:

* only amounts carrying a currency symbol/code **or** a "k" suffix count, so
  "3 years", "5000 users" and "2020-2023" are ignored;
* hourly/daily/monthly rates are rejected rather than annualised;
* anything under 10,000 is treated as noise.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

_AMOUNT = re.compile(
    r"(?P<cur>£|\$|€|GBP|USD|EUR|CHF)?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<k>[kK])?",
)

#: Only whitespace and a range separator may sit between two amounts.
_GAP = re.compile(r"\s*(?:-|–|—|to)\s*", re.IGNORECASE)

_NON_ANNUAL = re.compile(r"^\s*(?:/|per\s*)(?:day|hour|week|month|pcm)\b", re.IGNORECASE)

_SYMBOL = {"GBP": "£", "USD": "$", "EUR": "€", "CHF": "CHF"}

_CODE = {"£": "GBP", "$": "USD", "€": "EUR", "CHF": "CHF"}


def currency_of(text: str) -> str:
    """Currency code implied by a salary string, or '' if unclear."""
    stripped = (text or "").strip()
    if not stripped:
        return ""
    upper = stripped.upper()
    if upper.startswith("CHF"):
        return "CHF"
    for symbol in ("£", "$", "€"):
        if stripped.startswith(symbol) or symbol in stripped:
            return _CODE[symbol]
    return ""

MIN_ANNUAL = 10_000
MAX_ANNUAL = 2_000_000


def _symbol(currency: str) -> str:
    if not currency:
        return ""
    key = currency.upper()
    return _SYMBOL.get(key, currency)


def _value(number: str, thousands: bool) -> Optional[float]:
    cleaned = number.replace(",", "")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if thousands:
        value *= 1000
    return value


def _amounts(text: str) -> List[Tuple[int, int, float, str]]:
    out: List[Tuple[int, int, float, str]] = []
    for match in _AMOUNT.finditer(text):
        currency = match.group("cur") or ""
        thousands = bool(match.group("k"))
        if not currency and not thousands:
            continue
        if _NON_ANNUAL.match(text[match.end() : match.end() + 12]):
            continue
        value = _value(match.group("num"), thousands)
        if value is None or value < MIN_ANNUAL or value > MAX_ANNUAL:
            continue
        out.append((match.start(), match.end(), value, currency))
    return out


def _label(value: float, currency: str) -> str:
    return "%s%s" % (_symbol(currency), "{:,}".format(int(round(value))))


def extract(text: str) -> Optional[str]:
    """Return a human-readable band like '£70,000 - £85,000', or None."""
    if not text:
        return None
    amounts = _amounts(text)
    best: Optional[Tuple[float, str]] = None

    for index, (start, end, value, currency) in enumerate(amounts):
        if index + 1 < len(amounts):
            next_start, next_end, next_value, next_currency = amounts[index + 1]
            gap = text[end:next_start]
            if _GAP.fullmatch(gap) and next_value >= value:
                label = "%s - %s" % (
                    _label(value, currency or next_currency),
                    _label(next_value, next_currency or currency),
                )
                if best is None or next_value > best[0]:
                    best = (next_value, label)
                continue
        # A lone figure is only meaningful with a currency ("Up to £90,000").
        if currency:
            label = _label(value, currency)
            if best is None or value > best[0]:
                best = (value, label)
    return best[1] if best else None
