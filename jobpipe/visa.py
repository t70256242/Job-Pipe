"""Visa-sponsorship classification.

The job description is scanned for explicit statements either way. Anything
ambiguous stays "unknown" -- guessing here is worse than admitting ignorance,
because a wrong "no" throws away a real opportunity and a wrong "yes" wastes
an application.
"""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Sequence, Tuple

# Ordered from most to least specific; every pattern is case-insensitive.
POSITIVE = [
    r"\bvisa\s+sponsor(?:ship|ing)?\b",
    r"\bsponsorship\s+(?:is\s+|are\s+)?(?:available|provided|offered|possible|supported|on\s+offer)\b",
    r"\b(?:we|company|employer|client)\s+(?:do\s+|can\s+|will\s+|are\s+able\s+to\s+)?(?:provide|offer|support|consider)\s+(?:visa\s+)?sponsorship\b",
    r"\b(?:willing|able|happy|open|ready)\s+to\s+sponsor\b",
    r"\bwe\s+sponsor\b",
    r"\bsponsors?\s+visa\b",
    r"\bvisa\s+(?:support|assistance)\b",
    r"\bimmigration\s+support\b",
    # A named visa type only counts as positive when something affirmative is
    # said about it; "must hold an H-1B" is not an offer of sponsorship.
    r"\b(?:h-?1-?b|tier\s*2|(?:eu\s+)?blue\s+card|skilled\s+worker)\s+(?:visa\s+)?(?:sponsorship|transfer|transferable|supported|available|provided|offered|eligible)\b",
    r"\b(?:sponsor\w*|support\w*|provid\w*|offer\w*)\s+(?:an?\s+|the\s+)?(?:eu\s+)?(?:h-?1-?b|tier\s*2|blue\s+card|skilled\s+worker\s+visa)\b",
    r"\bwork\s+permit\s+(?:sponsorship|provided|supported|available)\b",
    r"\brelocation\s+(?:and|&|\+)\s+visa\b",
]

NEGATIVE = [
    r"\bno\s+(?:visa\s+)?sponsorship\b",
    r"\bsponsorship\s+(?:is\s+)?(?:not\s+available|unavailable)\b",
    r"\b(?:we\s+|the\s+company\s+)?(?:are\s+|is\s+)?not\s+(?:able|in\s+a\s+position)\s+to\s+(?:offer\s+|provide\s+|support\s+)?(?:visa\s+)?sponsor",
    r"\bunable\s+to\s+(?:offer\s+|provide\s+|support\s+)?sponsor",
    r"\b(?:cannot|can\s*not|can't|won't|will\s+not)\s+(?:offer\s+|provide\s+|support\s+)?sponsor",
    r"\b(?:do|does|did)\s+not\s+(?:offer\s+|provide\s+|support\s+)?sponsor(?:ship|ing)?\b",
    r"\b(?:do|does)\s+not\s+(?:offer|provide|support)\s+(?:visa\s+)?sponsorship\b",
    r"\bnot\s+(?:open|able|willing)\s+to\s+sponsor\b",
    r"\bwithout\s+(?:the\s+need\s+for\s+|requiring\s+)?sponsorship\b",
    r"\bunrestricted\s+right\s+to\s+work\b",
    r"\bmust\s+(?:have|hold|possess)\s+(?:the\s+)?(?:unrestricted\s+)?right\s+to\s+work\b",
    r"\bmust\s+be\s+(?:legally\s+)?(?:authori[sz]ed|eligible)\s+to\s+work\b",
    r"\bno\s+(?:c2c|corp\s*[- ]?to\s*[- ]?corp)\b",
    r"\b(?:us|uk|eu)\s+citizen(?:ship)?\s+(?:is\s+)?required\b",
    r"\bonly\s+(?:us|uk|eu)\s+(?:citizens|nationals|residents)\b",
    r"\bsecurity\s+clearance\s+(?:is\s+)?required\b",
    r"\b(?:sc|dv|ctc|nppv)\s+clearance\b",
    r"\b(?:active|current|valid)\s+(?:sc|dv)\s+clearance\b",
    r"\b(?:no|not|unable\s+to\s+(?:offer|provide|support)|cannot\s+(?:offer|provide|support))\s+(?:an?\s+)?(?:eu\s+)?(?:h-?1-?b|tier\s*2|blue\s+card)\b",
    r"\b(?:eu\s+)?(?:h-?1-?b|tier\s*2|blue\s+card|skilled\s+worker\s+visa)\s+(?:is\s+)?not\s+(?:offered|provided|supported|available|possible)\b",
]

# Statements that look like refusals but are not.
NEUTRAL = [
    r"\bsponsorship\s+(?:is\s+)?not\s+required\b",
    r"\bno\s+sponsorship\s+(?:is\s+)?required\b",
]

_SPACE = re.compile(r"\s+")


def _combine(patterns: Sequence[str]) -> "re.Pattern":
    """One alternation for a whole polarity: a single scan per description."""
    return re.compile("|".join("(?:%s)" % p for p in patterns), re.IGNORECASE)


_POS_RE = _combine(POSITIVE)
_NEG_RE = _combine(NEGATIVE)
_NEU_RE = _combine(NEUTRAL)

_EXTRA_RE: Dict[Tuple[Tuple[str, ...], Tuple[str, ...]], "re.Pattern"] = {}


def _with_extras(
    base: Sequence[str], compiled: "re.Pattern", extra: Sequence[str]
) -> "re.Pattern":
    if not extra:
        return compiled
    key = (tuple(base), tuple(extra))
    if key not in _EXTRA_RE:
        _EXTRA_RE[key] = _combine(list(base) + list(extra))
    return _EXTRA_RE[key]


def _evidence(text: str, start: int, end: int, width: int = 70) -> str:
    snippet = text[max(0, start - width) : end + width]
    return _SPACE.sub(" ", snippet).strip()


def _collect(
    pattern: "re.Pattern",
    search_text: str,
    polarity: str,
    evidence_text: str = "",
) -> Tuple[List[Tuple[int, int, Dict[str, str]]], List[Tuple[int, int]]]:
    """Distinct hits for one polarity, plus *every* matched span.

    Hits are de-duplicated by wording (and bounded) so evidence stays readable,
    but the span list covers every occurrence. The spans are what get masked
    before the positive pass: if only the first copy of a repeated refusal
    ("we do not offer visa sponsorship ... we do not offer visa sponsorship")
    were masked, the second copy would leak into the positive scan and flip
    the label to "mixed".
    """
    evidence_text = evidence_text or search_text
    found: List[Tuple[int, int, Dict[str, str]]] = []
    spans: List[Tuple[int, int]] = []
    seen = set()
    for m in pattern.finditer(search_text):
        spans.append((m.start(), m.end()))
        snippet = m.group(0).lower()
        if snippet in seen or len(found) >= 12:
            continue
        seen.add(snippet)
        found.append(
            (
                m.start(),
                m.end(),
                {
                    "polarity": polarity,
                    "match": m.group(0),
                    "evidence": _evidence(evidence_text, m.start(), m.end()),
                },
            )
        )
    return found, spans


def _mask(text: str, spans: List[Tuple[int, int]]) -> str:
    """Blank out spans, preserving length so offsets stay valid."""
    if not spans:
        return text
    spans = sorted(spans)
    parts: List[str] = []
    cursor = 0
    for start, end in spans:
        if start < cursor:      # overlapping match, already blanked
            start = cursor
        if start >= end:
            continue
        parts.append(text[cursor:start])
        parts.append(" " * (end - start))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


#: Bump when the classification *logic* changes without the pattern lists
#: changing, so stored labels are recomputed on the next `rank`.
LOGIC_VERSION = "2"


def pattern_version(extra_positive: Sequence[str] = (), extra_negative: Sequence[str] = ()) -> str:
    """Stable hash of the pattern set, used to decide when to re-classify."""
    payload = "\n".join(
        [LOGIC_VERSION, "--"]
        + list(POSITIVE)
        + ["--"]
        + list(NEGATIVE)
        + ["--"]
        + list(extra_positive)
        + ["--"]
        + list(extra_negative)
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def classify(
    text: str,
    extra_positive: Sequence[str] = (),
    extra_negative: Sequence[str] = (),
) -> Tuple[str, List[Dict[str, str]]]:
    """Return (label, hits).

    label is one of: sponsors | no_sponsorship | mixed | unknown
    """
    text = text or ""
    pos_pattern = _with_extras(POSITIVE, _POS_RE, extra_positive)
    neg_pattern = _with_extras(NEGATIVE, _NEG_RE, extra_negative)

    neg, neg_spans = _collect(neg_pattern, text, "negative")
    neu, neu_spans = _collect(_NEU_RE, text, "neutral")

    # A phrase like "does not offer visa sponsorship" would otherwise satisfy
    # both a negative pattern and a positive one, so anything already claimed
    # by a negative/neutral match is blanked before the positive pass.
    masked = _mask(text, neg_spans + neu_spans)

    pos, _ = _collect(pos_pattern, masked, "positive", evidence_text=text)

    pos_hits = [hit for _, _, hit in pos]
    neg_hits = [hit for _, _, hit in neg]
    neu_hits = [hit for _, _, hit in neu]

    if neu_hits and not pos_hits and not neg_hits:
        return "unknown", neu_hits
    if pos_hits and neg_hits:
        return "mixed", pos_hits + neg_hits
    if pos_hits:
        return "sponsors", pos_hits
    if neg_hits:
        return "no_sponsorship", neg_hits
    return "unknown", []
