"""Application packet generation: cover letter, metadata, checklist."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from string import Template
from typing import Any, Dict, List, Optional

from .config import Config, Search
from .models import Job
from .resume import display_skill, profile_skills

DEFAULT_TEMPLATE = """Dear $hiring_team,

I am applying for the $title role at $company$location_phrase.

$hook

$skills_paragraph

$visa_paragraph

My CV is attached. I would welcome the chance to discuss how I could contribute to your team.

Best regards,
$profile_name
$profile_email
$profile_phone
$profile_links
"""

CHECKLIST = """# Application checklist — {title} @ {company}

- [ ] Read the full posting: {url}
- [ ] Tailor CV summary to this role (keywords: {keywords})
- [ ] Read cv_brief.md: move emphasised skills up, address the gaps
- [ ] Read the generated cover letter and edit the opening hook
- [ ] Verify location / hybrid expectations: {location}
- [ ] Verify sponsorship position: **{visa}**
- [ ] Check salary band against target
- [ ] Apply and note the reference number
- [ ] Log status: `python -m jobpipe mark {job_id} applied`

Notes:
"""

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(text: str, maxlen: int = 52) -> str:
    slug = _SLUG_RE.sub("-", (text or "").lower()).strip("-")
    return (slug[:maxlen].rstrip("-")) or "job"


def job_from_row(row: Any) -> Job:
    remote = row["remote"]
    gone = row["gone_at"] if "gone_at" in row.keys() else None
    return Job(
        source=row["source"],
        external_id="",
        company=row["company"],
        title=row["title"],
        location=row["location"],
        url=row["url"],
        description=row["description"],
        salary=row["salary"],
        posted_at=row["posted_at"],
        remote=None if remote is None else bool(remote),
        closed=bool(gone),
    )


def _load_template(cfg: Config) -> Template:
    path = cfg.templates_dir / "cover_letter.md"
    if path.exists():
        return Template(path.read_text(encoding="utf-8"))
    return Template(DEFAULT_TEMPLATE)


def _sorted_join(items: List[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return "%s and %s" % (items[0], items[1])
    return "%s and %s" % (", ".join(items[:-1]), items[-1])


def _squash_blank_lines(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def build_fields(
    job: Job,
    search: Search,
    cfg: Config,
    visa_label: str,
    hook_text: Optional[str] = None,
) -> Dict[str, str]:
    from . import hooks as hooks_module

    profile = cfg.profile or {}
    skills = profile_skills(cfg)
    hay = job.haystack
    matched = [s for s in skills if s.lower() in hay]
    top = (matched or skills)[:5]
    top = [display_skill(s) for s in top]

    if top:
        skills_paragraph = (
            "The parts of my background closest to this role are %s. "
            "I would be glad to go into detail on any of them." % _sorted_join(top)
        )
    else:
        skills_paragraph = ""

    if hook_text:
        hook = hook_text
    else:
        hook = hooks_module.resolve(job, search, cfg)[0]

    visa_paragraph = ""
    if search.visa.needs_sponsorship and visa_label == "sponsors":
        visa_paragraph = (
            "I would require visa sponsorship for this role and I note from the posting "
            "that sponsorship is available; I am happy to discuss the details."
        )

    links = profile.get("links") or []
    if isinstance(links, str):
        links = [links]

    return {
        "date": date.today().isoformat(),
        "company": job.company,
        "title": job.title,
        "hiring_team": profile.get("hiring_team") or "Hiring Team",
        "location_phrase": (" in %s" % job.location)
        if job.location and "remote" not in job.location.lower()
        else "",
        "location": job.location or "not stated",
        "hook": hook,
        "skills_paragraph": skills_paragraph,
        "visa_paragraph": visa_paragraph,
        "profile_name": profile.get("name") or "Your Name",
        "profile_email": profile.get("email") or "",
        "profile_phone": profile.get("phone") or "",
        "profile_links": " | ".join(str(l) for l in links),
        "url": job.url,
        "keywords": ", ".join(search.keywords[:6]) or "n/a",
        "visa": visa_label.replace("_", " "),
        "job_id": "0",
    }


def letter_text(
    cfg: Config,
    search: Search,
    job: Job,
    visa_label: str,
    hook_text: Optional[str] = None,
) -> str:
    """Render the cover letter without writing anything to disk."""
    template = _load_template(cfg)
    fields = build_fields(job, search, cfg, visa_label, hook_text=hook_text)
    return _squash_blank_lines(template.safe_substitute(fields))


def generate(
    cfg: Config,
    search: Search,
    rows: List[Any],
    top: Optional[int] = None,
    min_score: float = 0.0,
    hooks_map: Optional[Dict[int, str]] = None,
) -> List[Path]:
    out_root = cfg.out_dir / "packets" / search.name
    created: List[Path] = []
    for row in rows:
        if row["score"] < min_score:
            continue
        if top is not None and len(created) >= top:
            break
        job = job_from_row(row)
        folder = out_root / ("%04d-%s" % (row["job_id"], _slug("%s %s" % (job.company, job.title))))
        folder.mkdir(parents=True, exist_ok=True)

        letter = letter_text(cfg, search, job, row["visa_label"], hook_text=(hooks_map or {}).get(row["job_id"]))
        (folder / "cover_letter.md").write_text(letter, encoding="utf-8")

        from . import brief as brief_module

        (folder / "cv_brief.md").write_text(
            brief_module.build(job, search, cfg), encoding="utf-8"
        )

        meta = {
            "job_id": row["job_id"],
            "search": search.name,
            "score": row["score"],
            "company": job.company,
            "title": job.title,
            "location": job.location,
            "url": job.url,
            "source": job.source,
            "posted_at": job.posted_at,
            "visa_label": row["visa_label"],
            "reasons": json.loads(row["reasons"] or "[]"),
            "generated_at": date.today().isoformat(),
        }
        (folder / "application.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

        checklist = CHECKLIST.format(
            title=job.title,
            company=job.company,
            url=job.url or "(no link)",
            keywords=", ".join(search.keywords[:6]) or "n/a",
            location=job.location or "not stated",
            visa=row["visa_label"].replace("_", " "),
            job_id=row["job_id"],
        )
        (folder / "checklist.md").write_text(checklist, encoding="utf-8")
        created.append(folder)
    return created
