"""Extract an application closing date from advert text.

Only dates sitting next to an explicit deadline cue are accepted ("closing
date", "applications close", "apply by", "deadline"). A bare date in a job
description is far more often a start date, a founding year or a pay period.

Parsing is deliberately narrow: UK-style day-first dates, ISO dates and month
names. Ambiguous numeric formats are read day-first, matching the UK corpus.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Optional

_CUE = re.compile(
    r"(?:closing\s+date|applications?\s+(?:close|closes|deadline)|"
    r"application\s+deadline|\bdeadline\b|apply\s+by|"
    r"closes?\s+on|closing\s+on)",
    re.IGNORECASE,
)

_DATE = re.compile(
    r"(?P<iso>\d{4}-\d{2}-\d{2})"
    r"|(?P<num>\d{1,2}/\d{1,2}/\d{2,4})"
    r"|(?P<dmy>\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4})"
    r"|(?P<mdy>[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"
    r"|(?P<dm>\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9})\b",
)

_WINDOW = 60  # characters after the cue to look for a date

MIN_LEAD_DAYS = -7
MAX_LEAD_DAYS = 400


def _clean(token: str) -> str:
    return re.sub(r"(\d)(st|nd|rd|th)", r"\1", token.strip().rstrip("."))


def _parse_fragment(fragment: str, today: date) -> Optional[date]:
    text = _clean(fragment)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y"):
        try:
            parsed = datetime.strptime(text, fmt).date()
            return parsed
        except ValueError:
            continue
    # Day + month with no year: assume the next occurrence.
    for fmt in ("%d %B", "%d %b"):
        try:
            partial = datetime.strptime(text, fmt)
            candidate = partial.replace(year=today.year).date()
            if candidate < today - timedelta(days=MIN_LEAD_DAYS):
                candidate = partial.replace(year=today.year + 1).date()
            return candidate
        except ValueError:
            continue
    return None


def extract(text: str, today: Optional[date] = None) -> Optional[str]:
    """Return an ISO closing date, or None."""
    if not text:
        return None
    today = today or date.today()
    lowered = text
    for cue in _CUE.finditer(lowered):
        window = lowered[cue.end() : cue.end() + _WINDOW]
        match = _DATE.search(window)
        if not match:
            continue
        fragment = match.group(0)
        parsed = _parse_fragment(fragment, today)
        if parsed is None:
            continue
        lead = (parsed - today).days
        if lead < MIN_LEAD_DAYS or lead > MAX_LEAD_DAYS:
            continue
        return parsed.isoformat()
    return None
