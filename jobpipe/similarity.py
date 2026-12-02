"""Corpus-aware profile/job similarity.

Keyword overlap ("does my skills list appear in the advert") misses the case
where a posting describes the same work in different words. This computes
TF-IDF vectors over the stored corpus and takes the cosine between the job and
your profile document.

Local, deterministic, no dependencies. It is a ranking signal, not a claim of
semantic understanding: it rewards shared vocabulary weighted by how rare that
vocabulary is across the corpus.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import Config
from . import resume as resume_module

_WORD = re.compile(r"[a-z][a-z0-9+#.]*")
_TRAILING = re.compile(r"\.+$")

STOPWORDS = frozenset(
    """a about after all also an and any are as at be been before being both but by
    can could did do does doing during each few for from further had has have having
    he her here hers him his how i if in into is it its itself just me more most my
    no nor not now of off on once only or other our out over own same she should so
    some such than that the their them then there these they this those through to
    too under until up very was we were what when where which while who whom why will
    with would you your yours""".split()
)


def tokens(text: str) -> List[str]:
    """Lowercase word tokens, stopwords and noise removed."""
    out: List[str] = []
    for raw in _WORD.findall((text or "").lower()):
        word = _TRAILING.sub("", raw)
        if len(word) < 2 or word in STOPWORDS or word.isdigit():
            continue
        out.append(word)
    return out


class Index:
    """Inverse document frequencies for one corpus snapshot."""

    def __init__(self, documents: Sequence[Sequence[str]]) -> None:
        self.size = len(documents)
        frequencies: Counter = Counter()
        for doc in documents:
            frequencies.update(set(doc))
        self.idf: Dict[str, float] = {
            term: math.log((self.size + 1) / (1 + count)) + 1.0
            for term, count in frequencies.items()
        }
        # Unknown terms are treated as maximally rare.
        self.default_idf = math.log(self.size + 1) + 1.0 if self.size else 1.0

    def vector(self, document: Sequence[str]) -> Dict[str, float]:
        counts = Counter(document)
        weights = {
            term: (1.0 + math.log(count)) * self.idf.get(term, self.default_idf)
            for term, count in counts.items()
        }
        norm = math.sqrt(sum(value * value for value in weights.values()))
        if norm <= 0:
            return {}
        return {term: value / norm for term, value in weights.items()}


def cosine(left: Dict[str, float], right: Dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    if len(left) > len(right):
        left, right = right, left
    return sum(value * right.get(term, 0.0) for term, value in left.items())


def profile_document(cfg: Config) -> str:
    """Headline + skills + the resume text, if one is configured."""
    profile = cfg.profile or {}
    parts: List[str] = [str(profile.get("headline") or "")]
    parts.extend(str(skill) for skill in (profile.get("skills") or []))
    resume_path = str(profile.get("resume") or "").strip()
    if resume_path:
        try:
            parts.append(resume_module.read_text(cfg.resolve(resume_path)))
        except resume_module.ResumeError:
            pass
    return "\n".join(part for part in parts if part)


#: Document frequency is estimated from a prefix of each row so the index can
#: cover the whole corpus without tokenising thousands of full descriptions.
IDF_PREFIX_CHARS = 400


def _prefix_document(row: Any) -> str:
    return "%s %s" % (row["title"] or "", (row["description"] or "")[:IDF_PREFIX_CHARS])


def scores_for(rows: Iterable[Any], cfg: Config, corpus: Optional[Iterable[Any]] = None) -> Dict[int, float]:
    """Cosine similarity between the profile and each job, keyed by job id.

    `corpus` supplies the document frequencies (defaults to `rows`). Passing the
    full job set keeps IDF stable even when only a handful of rows are scored.
    """
    rows = list(rows)
    if not rows:
        return {}
    profile_tokens = tokens(profile_document(cfg))
    if not profile_tokens:
        return {}
    idf_source = list(corpus) if corpus is not None else rows
    index = Index([tokens(_prefix_document(row)) for row in idf_source])
    profile_vector = index.vector(profile_tokens)
    if not profile_vector:
        return {}
    out: Dict[int, float] = {}
    for row in rows:
        out[int(row["id"])] = cosine(profile_vector, index.vector(tokens(row["description"] or "")))
    return out
