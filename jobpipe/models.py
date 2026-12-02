from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

_WS = re.compile(r"\s+")


def norm_text(value: str) -> str:
    return _WS.sub(" ", (value or "")).strip()


@dataclass
class Job:
    """A single listing, normalised across every source."""

    source: str
    external_id: str
    company: str
    title: str
    location: str = ""
    url: str = ""
    description: str = ""
    salary: str = ""
    posted_at: str = ""          # ISO-8601 date, best effort
    remote: Optional[bool] = None
    closed: bool = False         # no longer present in its source's feed
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        """Stable identity used to dedupe the same job across sources."""
        key = "|".join(
            [
                norm_text(self.company).lower(),
                norm_text(self.title).lower(),
                norm_text(self.location).lower(),
            ]
        )
        return hashlib.sha1(key.encode("utf-8")).hexdigest()

    @property
    def haystack(self) -> str:
        return " ".join(
            [self.title or "", self.description or "", self.location or ""]
        ).lower()

    def is_remote(self) -> bool:
        if self.remote is not None:
            return bool(self.remote)
        loc = (self.location or "").lower()
        return any(word in loc for word in ("remote", "anywhere", "distributed"))
