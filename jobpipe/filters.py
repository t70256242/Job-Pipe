"""Hard filters. Anything rejected here never reaches the ranking stage."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import List, Optional, Tuple

from .config import Config, Search
from .models import Job

_NUM_RE = re.compile(r"(\d[\d,\.]*)\s*([kKmM])?")

#: Words that describe seniority or the generic shape of a role rather than its
#: domain. "Senior Data Engineer" should match the keyword "data engineer"
#: because of "data", not because of "senior" or "engineer".
_DOMAIN_STOPWORDS = {
    "senior",
    "staff",
    "lead",
    "principal",
    "junior",
    "mid",
    "middle",
    "level",
    "engineer",
    "engineering",
    "developer",
    "analyst",
    "manager",
    "consultant",
    "specialist",
    "architect",
    "scientist",
    "intern",
    "graduate",
}


def _words(text: str) -> List[str]:
    return [w for w in re.split(r"[^a-z0-9+#]+", (text or "").lower()) if w]


def generic_title_words(cfg: Optional[Config]) -> set:
    """Words that describe seniority/shape of a role, not its field.

    Defaults suit most fields; tune them in config.yaml:

        matching:
          generic_title_words: ["nurse"]        # added to the defaults
          replace_generic_title_words: false    # true = use only your list
    """
    block = (getattr(cfg, "matching", None) or {}) if cfg is not None else {}
    extra = {str(w).strip().lower() for w in (block.get("generic_title_words") or []) if str(w).strip()}
    replace = str(block.get("replace_generic_title_words", False)).strip().lower() in ("1", "true", "yes", "on")
    return extra if replace else set(_DOMAIN_STOPWORDS) | extra


def title_matches(
    title: str,
    keywords: List[str],
    mode: str = "domain",
    generic: Optional[set] = None,
) -> bool:
    """Does the job title relate to any search keyword?

    off    - always true
    token  - any word from any keyword appears in the title (loose)
    domain - a full keyword phrase appears, or at least two non-generic
             keyword words do (so "platform security engineer" no longer
             passes for "data platform engineer", but "platform data
             engineer" still does)
    """
    if mode == "off" or not keywords:
        return True
    lowered = (title or "").lower()
    # Word boundaries, not substrings: "intern" must not match "internal".
    if any(_has_word(lowered, kw.lower()) for kw in keywords):
        return True
    tokens = set()
    for kw in keywords:
        tokens.update(_words(kw))
    if mode == "token":
        return any(_has_word(lowered, token) for token in tokens)
    stop = _DOMAIN_STOPWORDS if generic is None else generic
    candidates = {t for t in tokens if t not in stop} or tokens
    matched = [t for t in candidates if _has_word(lowered, t)]
    return len(matched) >= 2


_YEARLY_RE = re.compile(r"(per\s+(?:year|annum)|a\s+year|/\s*(?:yr|year|annum)|\bp\.?\s?a\b|annual|yearly)", re.I)
_MONTHLY_RE = re.compile(r"(per\s+month|a\s+month|/\s*(?:mo|month)\b|\bp\.?\s?m\b|monthly)", re.I)
_WEEKLY_RE = re.compile(r"(per\s+week|a\s+week|/\s*(?:wk|week)\b|\bp\.?\s?w\b|weekly)", re.I)
_DAILY_RE = re.compile(r"(per\s+day|a\s+day|/\s*day\b|\bp\.?\s?d\b|daily|day\s+rate)", re.I)
_HOURLY_RE = re.compile(r"(per\s+hour|an?\s+hour|/\s*(?:hr|hour)\b|\bp\.?\s?h\b|hourly)", re.I)


def salary_period(text: str) -> str:
    """'year' (also the default), 'month', 'week', 'day' or 'hour'."""
    raw = text or ""
    if _YEARLY_RE.search(raw):
        return "year"
    for name, pattern in (
        ("hour", _HOURLY_RE),
        ("day", _DAILY_RE),
        ("week", _WEEKLY_RE),
        ("month", _MONTHLY_RE),
    ):
        if pattern.search(raw):
            return name
    return "year"


def parse_salary(text: str) -> Optional[Tuple[float, float]]:
    """Best-effort annual (low, high) extraction from a salary string.

    Monthly and weekly figures are annualised. Hourly and daily rates return
    None: converting them needs working-day assumptions, and guessing wrong
    would silently drop good jobs. "Unknown" is kept, never filtered on.
    """
    values: List[float] = []
    for m in _NUM_RE.finditer(text or ""):
        raw = m.group(1).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        suffix = (m.group(2) or "").lower()
        if suffix == "k":
            val *= 1_000
        elif suffix == "m":
            val *= 1_000_000
        values.append(val)
    if not values:
        return None
    period = salary_period(text)
    if period in ("day", "hour"):
        return None
    factor = {"year": 1, "month": 12, "week": 52}[period]
    # Ignore "3 years", "30 days", "24/7": anything implausible as a pay figure.
    floor = 1_000 / factor if factor > 1 else 1_000
    values = [v * factor for v in values if v >= floor]
    if not values:
        return None
    return min(values), max(values)


@lru_cache(maxsize=4096)
def _word_re(needle: str) -> "re.Pattern":
    return re.compile(r"(?<!\w)" + re.escape(needle) + r"(?!\w)")


def _has_word(haystack: str, needle: str) -> bool:
    return _word_re(needle).search(haystack) is not None


@lru_cache(maxsize=256)
def _exclusion_re(patterns: Tuple[str, ...]) -> Optional["re.Pattern"]:
    """One alternation for the whole exclusion list.

    Single-word entries need word boundaries ("us" must not fire inside
    "Australia"); multi-word entries are matched as plain substrings. Compiling
    them together turns ~30 regex scans per row into one.
    """
    words = [p for p in patterns if p and " " not in p]
    phrases = [p for p in patterns if p and " " in p]
    parts = []
    if words:
        parts.append(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(w) for w in words))
    if phrases:
        parts.append(r"(?:%s)" % "|".join(re.escape(p) for p in phrases))
    return re.compile("|".join(parts)) if parts else None


def location_excluded(location: str, patterns: List[str]) -> Optional[str]:
    """Return the matched exclusion pattern, or None."""
    if not location or not patterns:
        return None
    regex = _exclusion_re(tuple(patterns))
    if regex is None:
        return None
    found = regex.search(location)
    return found.group(0) if found else None


def salary_bounds(
    text: str,
    target: str = "",
    rates: Optional[dict] = None,
) -> Optional[Tuple[float, float]]:
    """Parsed band, converted into `target` currency when both are known.

    A listing that is clearly in another currency must not be compared
    numerically against a floor in yours: EUR 60k is not GBP 60k.
    """
    bounds = parse_salary(text)
    if bounds is None:
        return None
    target = (target or "").upper()
    if not target or not rates:
        return bounds
    from .salary import currency_of

    code = currency_of(text)
    if not code or code == target:
        return bounds
    rate = rates.get(code)
    if rate is None:
        return None  # unknown rate: refuse to compare rather than guess
    try:
        factor = float(rate)
    except (TypeError, ValueError):
        return None
    return bounds[0] * factor, bounds[1] * factor


def evaluate(
    job: Job,
    search: Search,
    visa_label: str,
    cfg: Config,
) -> Tuple[bool, List[str]]:
    """Return (keep, reasons). Reasons explain both drops and passes."""
    title = (job.title or "").lower()
    company = (job.company or "").lower()
    location = (job.location or "").lower()
    remote = job.is_remote()

    if job.closed:
        return False, ["no longer listed by its source"]

    for bad in search.exclude_companies:
        if bad and bad in company:
            return False, ["excluded company: %s" % job.company]

    for kw in search.exclude_title_keywords:
        if kw and kw in title:
            return False, ["excluded title keyword: %s" % kw]

    for kw in search.seniority_exclude:
        if kw and _has_word(title, kw.lower()):
            return False, ["seniority excluded: %s" % kw]

    if search.seniority_include:
        if not any(_has_word(title, kw.lower()) for kw in search.seniority_include):
            return False, ["seniority not in %s" % ", ".join(search.seniority_include)]

    if search.remote == "only" and not remote:
        return False, ["not a remote role"]
    if search.remote == "exclude" and remote:
        return False, ["remote role excluded by config"]

    if location:
        bad = location_excluded(location, search.location_exclude)
        if bad:
            return False, ["excluded location: %s" % bad]

    if not title_matches(title, search.keywords, search.title_filter, generic_title_words(cfg)):
        return False, ["title unrelated to keywords: %s" % job.title]

    if search.locations:
        locs = [l.lower() for l in search.locations]
        if location:
            matched = any(l in location for l in locs)
        elif search.remote == "only":
            # A remote-only search accepts unknown locations; a location-
            # constrained one does not treat "blank" as evidence.
            matched = True
        else:
            matched = False
        if not matched and remote and location and any("remote" in l for l in locs):
            # A remote flag only reaches across an unmatched location when the
            # location itself says remote/anywhere: a remote role in Malaga is
            # not a UK role, and a blank location is not evidence either.
            if any(word in location for word in ("remote", "anywhere", "worldwide")):
                matched = True
        if not matched:
            return False, ["location %r not in %s" % (job.location, search.locations)]

    if search.salary_min:
        salary_cfg = cfg.salary or {}
        target = str(salary_cfg.get("currency") or "").upper()
        rates = salary_cfg.get("fx_rates") or {}
        parsed = salary_bounds(job.salary, target, rates)
        if parsed and parsed[1] < search.salary_min:
            return False, [
                "salary ceiling %s below minimum %s"
                % (int(parsed[1]), search.salary_min)
            ]

    for pattern in search.extra_exclusions:
        try:
            if re.search(pattern, job.haystack, re.IGNORECASE):
                return False, ["matched exclusion pattern: %s" % pattern]
        except re.error:
            continue

    visa = search.visa
    if visa.needs_sponsorship:
        if visa_label == "no_sponsorship" and visa.drop_explicit_refusals:
            return False, ["employer states no visa sponsorship"]
        if visa_label in ("unknown", "mixed") and not visa.allow_unknown:
            return False, ["sponsorship status %s and unknown not allowed" % visa_label]

    reasons = []
    if visa_label == "sponsors":
        reasons.append("visa: explicit sponsorship")
    elif visa_label == "no_sponsorship":
        reasons.append("visa: explicit refusal")
    elif visa_label == "mixed":
        reasons.append("visa: conflicting statements")
    else:
        reasons.append("visa: not stated")
    if remote:
        reasons.append("remote: yes")
    return True, reasons
