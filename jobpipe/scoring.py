"""Relevance scoring.

Each component produces 0..1, the weights come from config.yaml, and the final
score is rescaled to 0..100 so it reads like a percentage.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from .config import Config, Search
from .models import Job
from .resume import profile_skills

DEFAULT_WEIGHTS = {
    "title": 40.0,
    "skills": 25.0,
    "similarity": 0.0,
    "recency": 10.0,
    "location": 10.0,
    "visa": 15.0,
    "sponsor": 0.0,
}


def _boundary(haystack: str, needle: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", haystack) is not None


def _parse_date(value: str):
    if not value:
        return None
    raw = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[: len(fmt) + 2], fmt).date()
        except (ValueError, TypeError):
            continue
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def title_component(job: Job, keywords: List[str]) -> Tuple[float, List[str]]:
    if not keywords:
        return 0.5, []
    title = (job.title or "").lower()
    best, best_kw = 0.0, None
    for kw in keywords:
        k = kw.lower().strip()
        if not k:
            continue
        if _boundary(title, k):
            candidate = 1.0
        else:
            tokens = [t for t in re.split(r"[^a-z0-9+#]+", k) if t]
            if not tokens:
                continue
            hit = sum(1 for t in tokens if _boundary(title, t))
            candidate = 0.8 * (hit / len(tokens))
        if candidate > best:
            best, best_kw = candidate, kw
    if best_kw and best >= 0.99:
        return 1.0, ["title matches %r" % best_kw]
    if best_kw and best > 0:
        return best, ["title partially matches %r" % best_kw]
    return 0.0, []


def skills_component(job: Job, skills: List[str]) -> Tuple[float, List[str]]:
    if not skills:
        return 0.5, []
    hay = job.haystack
    found = [s for s in skills if s and _boundary(hay, s.lower())]
    if not found:
        return 0.0, []
    ratio = min(1.0, len(found) / max(1, min(len(skills), 10)))
    preview = ", ".join(found[:6])
    return ratio, ["skills found: %s" % preview]


def recency_component(job: Job, window_days: int = 42) -> Tuple[float, List[str]]:
    posted = _parse_date(job.posted_at)
    if not posted:
        return 0.5, ["posting date unknown"]
    age = (date.today() - posted).days
    if age < 0:
        age = 0
    score = max(0.0, 1.0 - (age / max(1, window_days)))
    note = "posted %dd ago" % age
    return score, [note]


def location_component(job: Job, search: Search) -> Tuple[float, List[str]]:
    if not search.locations:
        return 0.5, []
    location = (job.location or "").lower()
    locs = [l.lower() for l in search.locations]
    priority = [p.lower() for p in (search.location_priority or [])]

    # Preferred cities outrank merely-accepted ones: London and Manchester are
    # worth more than a role in a city the user would relocate to.
    if location and priority and any(p in location for p in priority):
        return 1.0, ["preferred location"]
    if location and any(l in location for l in locs):
        return 0.7, ["accepted location"]
    if job.is_remote() and any("remote" in l for l in locs):
        return 0.8 if priority else 1.0, ["remote role"]
    if job.is_remote():
        return 0.6, ["remote, location unconfirmed"]
    return 0.2, []


def visa_component(visa_label: str, search: Search) -> Tuple[float, List[str]]:
    if not search.visa.needs_sponsorship:
        return 0.6, []
    if visa_label == "sponsors":
        return 1.0, ["sponsorship confirmed"]
    if visa_label == "no_sponsorship":
        return 0.0, ["sponsorship refused"]
    if visa_label == "mixed":
        return 0.4, ["sponsorship statements conflict"]
    return 0.5, ["sponsorship unstated"]


def similarity_component(value: Optional[float], cfg: Config) -> Tuple[float, List[str]]:
    """Map a raw cosine (typically 0.05-0.4) onto 0..1 for weighting."""
    if value is None:
        return 0.5, []
    scale = float(cfg.scoring.get("similarity_scale", 6.0) or 6.0)
    scaled = max(0.0, min(1.0, value * scale))
    return scaled, ["profile similarity %.2f" % value]


def sponsor_component(value: Optional[bool]) -> Tuple[float, List[str]]:
    """1.0 for a licensed sponsor, 0.4 for unknown, 0.0 for not on the register.

    `None` means no register was imported, so the signal is neutral.
    """
    if value is None:
        return 0.5, []
    if value:
        return 1.0, ["employer is a licensed sponsor"]
    return 0.0, ["employer not on the sponsor register"]


def score_job(
    job: Job,
    search: Search,
    visa_label: str,
    cfg: Config,
    similarity: Optional[float] = None,
    sponsor: Optional[bool] = None,
) -> Tuple[float, List[str]]:
    weights: Dict[str, float] = dict(DEFAULT_WEIGHTS)
    weights.update({k: float(v) for k, v in (cfg.scoring.get("weights") or {}).items()})
    weights["visa"] *= max(0.0, search.visa.boost)

    skills = profile_skills(cfg)
    window = int(cfg.scoring.get("recency_window_days") or 42)

    reasons: List[str] = []
    components: Dict[str, float] = {}

    components["title"], notes = title_component(job, search.keywords)
    reasons.extend(notes)
    components["skills"], notes = skills_component(job, skills)
    reasons.extend(notes)
    components["similarity"], notes = similarity_component(similarity, cfg)
    reasons.extend(notes)
    components["recency"], notes = recency_component(job, window)
    reasons.extend(notes)
    components["location"], notes = location_component(job, search)
    reasons.extend(notes)
    components["visa"], notes = visa_component(visa_label, search)
    reasons.extend(notes)
    components["sponsor"], notes = sponsor_component(sponsor)
    reasons.extend(notes)

    total_weight = sum(w for w in weights.values() if w > 0)
    if total_weight <= 0:
        return 0.0, reasons
    weighted = sum(components[k] * weights.get(k, 0.0) for k in components)
    score = 100.0 * weighted / total_weight
    return round(score, 1), reasons
