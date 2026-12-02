"""Small text helpers shared by the generators (standard library only)."""

from __future__ import annotations

import html
import re
from collections import Counter
from typing import Iterable, List, Sequence, Set
from urllib.parse import urlsplit

esc = html.escape

# Words that appear in nearly every advert and say nothing about the role.
STOPWORDS: Set[str] = set(
    """a about above across after again all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each either else etc few for from further
had has have having he her here hers him his how i if in into is it its just may me might more most must
my no nor not of off on once only or other our out over own per same she should so some such than that
the their them then there these they this those through to too under until up us very was we were what
when where which while who whom why will with within without would you your yours
role team work working works worked join company candidate candidates ideal looking experience
experienced skills skill ability able strong excellent good great demonstrated proven plus bonus nice
required requirements preferred responsibilities responsibility position opportunity opportunities
including include includes etc year years month months day days full time part new help helping
within across using use used well environment business based across build building support
apply applying application salary benefits equal employer employment""".split()
)

_NON_WORD = re.compile(r"[^a-z0-9+#.]+")
_SPACE = re.compile(r"\s+")


def clean_line(value: object, limit: int = 500) -> str:
    """One tidy line of text: no control characters, collapsed whitespace."""
    text = "" if value is None else str(value)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return _SPACE.sub(" ", text).strip()[:limit]


def clean_block(value: object, limit: int = 6000) -> str:
    """Multi-line text with control characters removed, newlines kept."""
    text = "" if value is None else str(value)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text.replace("\r\n", "\n").replace("\r", "\n"))
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()[:limit]


def as_list(value: object) -> List[str]:
    """Accept a list, or a comma/newline separated string; return clean strings."""
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[\n,;]+", value)
    elif isinstance(value, (list, tuple, set)):
        parts = [str(v) for v in value]
    else:
        parts = [str(value)]
    seen: Set[str] = set()
    out: List[str] = []
    for part in parts:
        item = clean_line(part, 120)
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out


def safe_url(value: object) -> str:
    """Only http(s) and mailto links survive; everything else becomes ''."""
    text = clean_line(value, 300)
    if not text:
        return ""
    if "@" in text and "://" not in text and " " not in text:
        return "mailto:" + text
    if "://" not in text and "." in text and " " not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme in ("http", "https") and parts.netloc:
        return text
    return ""


def term_pattern(term: str) -> "re.Pattern[str]":
    """Whole-term, case-insensitive match that copes with 'C++', 'C#' and '.NET'."""
    return re.compile(r"(?<![A-Za-z0-9+#])" + re.escape(term.strip()) + r"(?![A-Za-z0-9+#])", re.IGNORECASE)


def contains_term(text: str, term: str) -> bool:
    return bool(term.strip()) and bool(term_pattern(term).search(text or ""))


def tokens(text: str) -> List[str]:
    out = []
    for raw in _NON_WORD.split((text or "").lower()):
        word = raw.strip(".")
        if len(word) >= 3 and word not in STOPWORDS and not word.isdigit():
            out.append(word)
    return out


def top_terms(text: str, limit: int = 25, exclude: Iterable[str] = ()) -> List[str]:
    """Most telling words in a job advert: frequent, non-generic, deduplicated."""
    skip = {e.lower() for e in exclude}
    counts = Counter(t for t in tokens(text) if t not in skip)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [word for word, n in ranked if n >= 2 or len(word) >= 5][:limit]


def join_natural(items: Sequence[str], conj: str = "and") -> str:
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " %s %s" % (conj, items[-1])


def slug(value: str, fallback: str = "document") -> str:
    text = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return text[:60] or fallback
