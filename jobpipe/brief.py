"""CV tailoring brief for one application.

Deterministic and factual: every skill listed either appears in the advert, in
your profile, or both. Nothing is inferred about what you "probably" know.
"""

from __future__ import annotations

import re
from typing import List, Sequence, Tuple

from .config import Config, Search
from .hooks import _strip_heading
from .models import Job
from .resume import display_skill, extract_skills, profile_skills
from .resume import vocabulary as _vocabulary

_WS = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_CLIP = 240


def _clip(text: str) -> str:
    text = _WS.sub(" ", text or "").strip()
    if len(text) <= _CLIP:
        return text
    return text[: _CLIP].rsplit(" ", 1)[0].rstrip(" ,;:") + "..."


def _sentences(text: str) -> List[str]:
    cleaned = _WS.sub(" ", text or "")
    out = []
    for part in _SENTENCE_SPLIT.split(cleaned):
        sentence = _strip_heading(part.strip())
        if 25 <= len(sentence) <= 400:
            out.append(sentence)
    return out


def emphasis(job: Job, demanded: Sequence[str], limit: int = 4) -> List[str]:
    """Sentences that mention the most demanded skills."""
    scored: List[Tuple[int, str]] = []
    for sentence in _sentences(job.description):
        lowered = sentence.lower()
        hits = sum(1 for skill in demanded if skill.lower() in lowered)
        if hits >= 2:
            scored.append((hits, sentence))
    scored.sort(key=lambda item: -item[0])
    return [_clip(sentence) for _, sentence in scored[:limit]]


def vocabulary(cfg: Config) -> Tuple[str, ...]:
    return _vocabulary(cfg)


def build(job: Job, search: Search, cfg: Config, sponsor: str = "") -> str:
    vocab = vocabulary(cfg)
    demanded = extract_skills(job.description, vocab)
    mine = profile_skills(cfg)
    mine_lower = {skill.lower() for skill in mine}

    covered = [display_skill(s) for s in demanded if s.lower() in mine_lower]
    gaps = [display_skill(s) for s in demanded if s.lower() not in mine_lower]

    lines: List[str] = []
    lines.append("# CV brief — %s" % job.title)
    lines.append("")
    lines.append("- **Company:** %s" % (job.company or "-"))
    lines.append("- **Location:** %s" % (job.location or "-"))
    lines.append("- **Posting:** %s" % (job.url or "-"))
    lines.append("- **Search:** %s" % search.name)
    salary = str(job.salary or "").strip()
    lines.append("- **Salary:** %s" % (salary or "not stated in the advert"))
    if sponsor:
        lines.append("- **Licensed sponsor:** %s" % sponsor)
    lines.append("")

    lines.append("## What the advert emphasises")
    quoted = emphasis(job, demanded)
    if quoted:
        for sentence in quoted:
            lines.append('> %s' % sentence)
            lines.append("")
    else:
        lines.append("_No requirement sentences detected._")
        lines.append("")

    lines.append("## You already cover (%d of %d named)" % (len(covered), len(demanded)))
    lines.append("")
    lines.append(" ".join("`%s`" % skill for skill in covered[:16]) or "_None detected._")
    lines.append("")

    lines.append("## Gaps named in the advert")
    lines.append("")
    if gaps:
        lines.append(" ".join("`%s`" % skill for skill in gaps[:16]))
        lines.append("")
        lines.append("Only add these to your CV if you genuinely have them.")
    else:
        lines.append("_None — the advert names nothing outside your profile._")
    lines.append("")

    headline = str((cfg.profile or {}).get("headline") or "").strip()
    opener = headline or "Experienced professional"
    top = ", ".join(covered[:5]) if covered else "the areas above"
    lines.append("## Suggested summary line")
    lines.append("")
    lines.append(
        "%s, with hands-on work across %s — matching this role's emphasis on %s."
        % (
            opener.rstrip("."),
            top,
            ", ".join(covered[:3]) if covered else "the same problems",
        )
    )
    lines.append("")

    lines.append("## Checklist")
    lines.append("")
    if not salary:
        lines.append("- [ ] Salary is not advertised - ask for the band before the first call")
    else:
        lines.append("- [ ] Confirm the advertised band (%s) matches your minimum" % salary)
    lines.append("- [ ] Move the emphasised skills into your CV's top third")
    lines.append("- [ ] Rewrite one bullet to mirror a quoted sentence (without copying it)")
    lines.append("- [ ] Remove or downplay skills the advert never mentions")
    lines.append("- [ ] Confirm the gaps above are real before claiming them")
    lines.append("")
    return "\n".join(lines)
