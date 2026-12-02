"""Resume generator: structured data in, Markdown / HTML / plain text out.

Standalone (standard library only; YAML input works if PyYAML is installed).

    python -m docgen.resume init  my_resume.json
    python -m docgen.resume build my_resume.json --format html --template modern -o resume.html
    python -m docgen.resume tailor my_resume.json --job job_ad.txt --format html -o tailored.html
    python -m docgen.resume import old_resume.md -o my_resume.json

As a library:

    from docgen import resume
    data = resume.normalize(raw)
    html_doc = resume.render(data, "html", template="classic")
    tailored, report = resume.tailor(data, job_advert_text)

Honesty rule: nothing here invents content. `tailor` only re-orders what you
wrote and tells you which advert terms your resume does not mention.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from . import _text as T

TEMPLATES = ("classic", "modern", "compact")
FORMATS = ("html", "md", "txt", "json")

# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #

SAMPLE: Dict[str, Any] = {
    "basics": {
        "name": "Alex Example",
        "headline": "Backend developer",
        "email": "alex@example.com",
        "phone": "+44 7700 900123",
        "location": "London, UK",
        "links": [
            {"label": "GitHub", "url": "https://github.com/alex-example"},
            {"label": "LinkedIn", "url": "https://linkedin.com/in/alex-example"},
        ],
    },
    "summary": "Backend developer with five years of experience building reliable APIs and data pipelines.",
    "skills": [
        {"group": "Languages", "items": ["Python", "SQL", "TypeScript"]},
        {"group": "Tools", "items": ["PostgreSQL", "Docker", "Git"]},
    ],
    "experience": [
        {
            "title": "Backend Developer",
            "company": "Example Ltd",
            "location": "London",
            "start": "2021-03",
            "end": "Present",
            "bullets": [
                "Built a payments API handling 2M requests a day with 99.95% uptime.",
                "Cut nightly batch time from 4 hours to 40 minutes by redesigning the load step.",
            ],
        }
    ],
    "education": [
        {
            "degree": "BSc Computer Science",
            "school": "University of Example",
            "location": "",
            "start": "2016",
            "end": "2019",
            "details": [],
        }
    ],
    "projects": [],
    "certifications": [],
}

LIMITS = {"bullets": 12, "experience": 15, "education": 8, "projects": 10, "certs": 15, "skill_groups": 12, "skills": 40}


def _s(value: Any, limit: int = 300) -> str:
    return T.clean_line(value, limit)


def normalize(raw: Any) -> Dict[str, Any]:
    """Coerce arbitrary input into the canonical shape; drop empties; cap sizes."""
    raw = raw if isinstance(raw, dict) else {}
    basics_in = raw.get("basics") if isinstance(raw.get("basics"), dict) else {}
    links: List[Dict[str, str]] = []
    for link in basics_in.get("links") or []:
        if isinstance(link, str):
            link = {"label": "", "url": link}
        if isinstance(link, dict):
            url = T.safe_url(link.get("url"))
            if url and not url.startswith("mailto:"):
                links.append({"label": _s(link.get("label"), 40), "url": url})
    basics = {
        "name": _s(basics_in.get("name"), 100),
        "headline": _s(basics_in.get("headline"), 160),
        "email": _s(basics_in.get("email"), 120),
        "phone": _s(basics_in.get("phone"), 40),
        "location": _s(basics_in.get("location"), 100),
        "links": links[:8],
    }

    skills: List[Dict[str, Any]] = []
    for group in (raw.get("skills") or [])[: LIMITS["skill_groups"]]:
        if isinstance(group, dict):
            items = T.as_list(group.get("items"))[: LIMITS["skills"]]
            if items:
                skills.append({"group": _s(group.get("group"), 60), "items": items})
        elif isinstance(group, str) and group.strip():
            skills.append({"group": "", "items": T.as_list(group)[: LIMITS["skills"]]})

    def bullets(value: Any) -> List[str]:
        return [_s(b, 400) for b in (value or []) if _s(b, 400)][: LIMITS["bullets"]] if isinstance(value, list) else T.as_list(value)[: LIMITS["bullets"]]

    experience = []
    for item in (raw.get("experience") or [])[: LIMITS["experience"]]:
        if not isinstance(item, dict):
            continue
        entry = {
            "title": _s(item.get("title"), 120),
            "company": _s(item.get("company"), 120),
            "location": _s(item.get("location"), 100),
            "start": _s(item.get("start"), 30),
            "end": _s(item.get("end"), 30),
            "bullets": bullets(item.get("bullets")),
        }
        if entry["title"] or entry["company"]:
            experience.append(entry)

    education = []
    for item in (raw.get("education") or [])[: LIMITS["education"]]:
        if not isinstance(item, dict):
            continue
        entry = {
            "degree": _s(item.get("degree"), 140),
            "school": _s(item.get("school"), 140),
            "location": _s(item.get("location"), 100),
            "start": _s(item.get("start"), 30),
            "end": _s(item.get("end"), 30),
            "details": bullets(item.get("details")),
        }
        if entry["degree"] or entry["school"]:
            education.append(entry)

    projects = []
    for item in (raw.get("projects") or [])[: LIMITS["projects"]]:
        if not isinstance(item, dict):
            continue
        entry = {
            "name": _s(item.get("name"), 120),
            "url": T.safe_url(item.get("url")),
            "description": _s(item.get("description"), 400),
            "bullets": bullets(item.get("bullets")),
        }
        if entry["name"]:
            projects.append(entry)

    certs = []
    for item in (raw.get("certifications") or [])[: LIMITS["certs"]]:
        if isinstance(item, str):
            item = {"name": item}
        if isinstance(item, dict) and _s(item.get("name")):
            certs.append({"name": _s(item.get("name"), 140), "issuer": _s(item.get("issuer"), 100), "date": _s(item.get("date"), 30)})

    return {
        "basics": basics,
        "summary": T.clean_block(raw.get("summary"), 1500),
        "skills": skills,
        "experience": experience,
        "education": education,
        "projects": projects,
        "certifications": certs,
    }


def validate(data: Dict[str, Any]) -> List[str]:
    """Human-readable gaps. Empty list means it is ready to send."""
    problems: List[str] = []
    b = data.get("basics", {})
    if not b.get("name"):
        problems.append("Add your name.")
    if not b.get("email") and not b.get("phone"):
        problems.append("Add an email address or phone number.")
    if not data.get("summary"):
        problems.append("A two-line summary helps recruiters and ranking tools.")
    if not data.get("experience") and not data.get("education"):
        problems.append("Add at least one experience or education entry.")
    for e in data.get("experience", []):
        if not e["bullets"]:
            problems.append("'%s' has no bullet points." % (e["title"] or e["company"]))
        elif not any(re.search(r"\d", bl) for bl in e["bullets"]):
            problems.append("'%s': none of the bullets contain a number (scale, time saved, %%)." % (e["title"] or e["company"]))
        if not e["start"]:
            problems.append("'%s' is missing a start date." % (e["title"] or e["company"]))
    if not data.get("skills"):
        problems.append("Add a skills section.")
    return problems


def all_text(data: Dict[str, Any]) -> str:
    """Everything the resume says, for matching against adverts."""
    parts = [data.get("summary", ""), data.get("basics", {}).get("headline", "")]
    for g in data.get("skills", []):
        parts.append(" ".join(g["items"]))
    for e in data.get("experience", []):
        parts.extend([e["title"], e["company"]] + e["bullets"])
    for p in data.get("projects", []):
        parts.extend([p["name"], p["description"]] + p["bullets"])
    for e in data.get("education", []):
        parts.extend([e["degree"], e["school"]] + e["details"])
    for c in data.get("certifications", []):
        parts.append(c["name"])
    return "\n".join(x for x in parts if x)


# --------------------------------------------------------------------------- #
# Tailoring (re-order only; never invent)
# --------------------------------------------------------------------------- #


def tailor(data: Dict[str, Any], job_text: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Put the most relevant skills and bullets first for one advert.

    Returns (new_data, report). Roles keep their chronological order; only the
    order of skill groups, skills within a group, and bullets within a role
    changes. `report["missing_terms"]` lists advert terms your resume never
    mentions: add them only if they are true.
    """
    data = copy.deepcopy(data)
    job_text = T.clean_block(job_text, 20000)
    resume_text = all_text(data)

    skill_hits: List[str] = []
    for group in data["skills"]:
        group["items"].sort(key=lambda s: 0 if T.contains_term(job_text, s) else 1)
        skill_hits.extend(s for s in group["items"] if T.contains_term(job_text, s))
    data["skills"].sort(key=lambda g: -sum(1 for s in g["items"] if T.contains_term(job_text, s)))

    advert_terms = T.top_terms(job_text, 30)
    for entry in data["experience"]:
        entry["bullets"].sort(key=lambda b: -sum(1 for t in advert_terms if T.contains_term(b, t)))

    lowered_resume = resume_text.lower()
    def seen(term: str) -> bool:
        return term in lowered_resume or (term.endswith("s") and term[:-1] in lowered_resume)

    missing = [t for t in advert_terms if not seen(t)][:15]
    covered = [t for t in advert_terms if seen(t)]
    report = {
        "matched_skills": sorted(set(skill_hits), key=str.lower),
        "advert_terms": advert_terms,
        "covered_terms": covered,
        "missing_terms": missing,
        "coverage": round(100 * len(covered) / len(advert_terms)) if advert_terms else 0,
    }
    return data, report


# --------------------------------------------------------------------------- #
# Import from plain text / markdown (best effort)
# --------------------------------------------------------------------------- #

_SECTION_ALIASES = {
    "summary": "summary", "profile": "summary", "about": "summary", "about me": "summary", "objective": "summary",
    "professional summary": "summary", "personal statement": "summary",
    "skills": "skills", "technical skills": "skills", "key skills": "skills", "core skills": "skills",
    "experience": "experience", "work experience": "experience", "professional experience": "experience",
    "employment": "experience", "employment history": "experience", "work history": "experience",
    "education": "education", "education and training": "education", "qualifications": "education",
    "projects": "projects", "selected projects": "projects", "personal projects": "projects",
    "certifications": "certifications", "certificates": "certifications", "licenses": "certifications",
}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s().-]{7,}\d)")
_URL = re.compile(r"(?:https?://|www\.)[^\s|·,;)>\]]+|(?:linkedin\.com|github\.com)/[^\s|·,;)>\]]+", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = r"(?:%s\s+)?(?:19|20)\d{2}(?:-\d{2})?|present|current|now" % _MONTH
_RANGE = re.compile(r"(%s)\s*(?:-|–|—|to)\s*(%s)" % (_DATE, _DATE), re.I)


def from_text(text: str) -> Dict[str, Any]:
    """Turn a Markdown/plain resume into the structured form. Review the result."""
    lines = [ln.rstrip() for ln in T.clean_block(text, 60000).split("\n")]
    out: Dict[str, Any] = {"basics": {"links": []}, "summary": "", "skills": [], "experience": [], "education": [], "projects": [], "certifications": []}

    def heading_of(line: str) -> Optional[str]:
        stripped = re.sub(r"^#{1,4}\s*", "", line.strip()).strip(" :*_").lower()
        if re.match(r"^#{1,4}\s", line.strip()) or (line.strip().isupper() and len(line.strip()) < 40):
            return _SECTION_ALIASES.get(stripped)
        return None

    sections: List[Tuple[str, List[str]]] = [("header", [])]
    for line in lines:
        key = heading_of(line)
        if key:
            sections.append((key, []))
        else:
            sections[-1][1].append(line)

    header = [ln for ln in sections[0][1] if ln.strip()]
    if header:
        out["basics"]["name"] = re.sub(r"^#+\s*", "", header[0]).strip(" *_")
        rest = " ".join(header[1:])
        email = _EMAIL.search(rest)
        out["basics"]["email"] = email.group(0) if email else ""
        phone = _PHONE.search(_EMAIL.sub("", _URL.sub("", rest)))
        out["basics"]["phone"] = phone.group(1).strip() if phone else ""
        out["basics"]["links"] = [{"label": "", "url": m.group(0)} for m in _URL.finditer(rest)]
        leftovers = [ln for ln in header[1:] if not (_EMAIL.search(ln) or _URL.search(ln))]
        if leftovers:
            out["basics"]["headline"] = re.sub(r"[*_#]", "", leftovers[0]).strip()

    for key, body in sections[1:]:
        content = [ln for ln in body]
        if key == "summary":
            out["summary"] = " ".join(ln.strip() for ln in content if ln.strip())
        elif key == "skills":
            groups: List[Dict[str, Any]] = []
            loose: List[str] = []
            for ln in content:
                s = re.sub(r"^[-*•]\s*", "", ln.strip())
                if not s:
                    continue
                m = re.match(r"^\*{0,2}([^:*]{2,40}?)\*{0,2}\s*:\s*\*{0,2}\s*(.+)$", s)
                if m:
                    groups.append({"group": m.group(1).strip(), "items": T.as_list(m.group(2))})
                else:
                    loose.extend(T.as_list(s))
            if loose:
                groups.append({"group": "", "items": loose})
            out["skills"] = groups
        elif key in ("experience", "education", "projects"):
            out[key] = _entries(key, content)
        elif key == "certifications":
            out["certifications"] = [{"name": re.sub(r"^[-*•]\s*", "", ln.strip())} for ln in content if ln.strip()]
    return normalize(out)


def _entries(kind: str, body: List[str]) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for ln in body:
        raw = ln.strip()
        if not raw:
            continue
        is_bullet = bool(re.match(r"^[-*•]\s+", raw))
        text = re.sub(r"^[-*•]\s+", "", raw)
        text = re.sub(r"^#{1,6}\s*", "", text).strip()
        if is_bullet and current is not None:
            current["_b"].append(text)
            continue
        plain = re.sub(r"[*_]", "", text)
        if current is not None and not current["_b"] and not current["_dates"] and _RANGE.search(plain) and len(plain) < 70:
            m = _RANGE.search(plain)
            current["start"], current["end"] = m.group(1), m.group(2)
            current["_dates"] = True
            rest = (plain[: m.start()] + plain[m.end():]).strip(" ·|,-–—()")
            if rest:
                current["location"] = rest
            continue
        # A new entry header.
        current = {"_b": [], "_dates": False, "start": "", "end": "", "location": "", "head": plain}
        m = _RANGE.search(plain)
        if m:
            current["start"], current["end"] = m.group(1), m.group(2)
            current["_dates"] = True
            current["head"] = (plain[: m.start()] + plain[m.end():]).strip(" ·|,-–—()")
        entries.append(current)

    result: List[Dict[str, Any]] = []
    for e in entries:
        parts = [p.strip() for p in re.split(r"\s+[—–|@]\s+|\s+-\s+|\s+at\s+|,\s+", e["head"], maxsplit=1) if p.strip()]
        first = parts[0] if parts else ""
        second = parts[1] if len(parts) > 1 else ""
        if kind == "experience":
            result.append({"title": first, "company": second, "location": e["location"], "start": e["start"], "end": e["end"], "bullets": e["_b"]})
        elif kind == "education":
            result.append({"degree": first, "school": second, "location": e["location"], "start": e["start"], "end": e["end"], "details": e["_b"]})
        else:
            result.append({"name": first, "description": second, "bullets": e["_b"]})
    return result


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _dates(e: Dict[str, Any]) -> str:
    start, end = e.get("start", ""), e.get("end", "")
    if start and end:
        return "%s – %s" % (start, end)
    return start or end


def _contact_bits(b: Dict[str, Any]) -> List[str]:
    return [x for x in (b.get("email"), b.get("phone"), b.get("location")) if x]


def render_markdown(data: Dict[str, Any]) -> str:
    b = data["basics"]
    out: List[str] = ["# %s" % (b.get("name") or "Your Name")]
    if b.get("headline"):
        out.append(b["headline"])
    bits = _contact_bits(b) + [(l["label"] + ": " if l["label"] else "") + l["url"] for l in b.get("links", [])]
    if bits:
        out.append(" · ".join(bits))
    if data.get("summary"):
        out += ["", "## Summary", data["summary"]]
    if data.get("skills"):
        out += ["", "## Skills"]
        for g in data["skills"]:
            out.append("- **%s:** %s" % (g["group"], ", ".join(g["items"])) if g["group"] else "- " + ", ".join(g["items"]))
    if data.get("experience"):
        out += ["", "## Experience"]
        for e in data["experience"]:
            out += ["", "### %s — %s" % (e["title"], e["company"]) if e["title"] and e["company"] else "### " + (e["title"] or e["company"])]
            meta = " · ".join(x for x in (_dates(e), e["location"]) if x)
            if meta:
                out.append("*%s*" % meta)
            out += ["- " + bl for bl in e["bullets"]]
    if data.get("projects"):
        out += ["", "## Projects"]
        for p in data["projects"]:
            out += ["", "### " + p["name"] + (" (%s)" % p["url"] if p["url"] else "")]
            if p["description"]:
                out.append(p["description"])
            out += ["- " + bl for bl in p["bullets"]]
    if data.get("education"):
        out += ["", "## Education"]
        for e in data["education"]:
            out += ["", "### %s — %s" % (e["degree"], e["school"]) if e["degree"] and e["school"] else "### " + (e["degree"] or e["school"])]
            meta = " · ".join(x for x in (_dates(e), e["location"]) if x)
            if meta:
                out.append("*%s*" % meta)
            out += ["- " + d for d in e["details"]]
    if data.get("certifications"):
        out += ["", "## Certifications"]
        out += ["- " + " — ".join(x for x in (c["name"], c["issuer"], c["date"]) if x) for c in data["certifications"]]
    return "\n".join(out).strip() + "\n"


def render_text(data: Dict[str, Any]) -> str:
    md = render_markdown(data)
    md = re.sub(r"^#{1,3}\s*", "", md, flags=re.M)
    md = md.replace("**", "").replace("*", "")
    return md


_CSS_BASE = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:#1b1f24;font:11pt/1.45 %(font)s}
.page{max-width:820px;margin:0 auto;padding:%(pad)s}
h1{font-size:%(h1)s;margin:0;letter-spacing:%(ls)s;color:%(accent)s}
.headline{font-size:12pt;color:#4a5560;margin-top:2px}
.contact{margin-top:8px;font-size:10pt;color:#4a5560}
.contact a{color:inherit;text-decoration:none;border-bottom:1px solid #c8d0d8}
h2{font-size:10.5pt;text-transform:uppercase;letter-spacing:.12em;color:%(accent)s;margin:%(h2m)s 0 6px;padding-bottom:3px;border-bottom:%(rule)s}
.entry{margin:0 0 %(gap)s}
.row{display:flex;justify-content:space-between;gap:12px;align-items:baseline}
.role{font-weight:650}.org{color:#364049}
.meta{font-size:10pt;color:#5d6873;white-space:nowrap}
ul{margin:4px 0 0 18px;padding:0}li{margin:2px 0}
.skills p{margin:3px 0}.skills b{color:#26303a}
p{margin:4px 0}
@page{size:A4;margin:14mm}
@media print{body{font-size:10.5pt}.page{padding:0;max-width:none}a{color:inherit}}
"""
_STYLES = {
    "classic": {"font": "Georgia,'Times New Roman',serif", "pad": "36px 40px", "h1": "26pt", "ls": "0", "accent": "#1b1f24", "h2m": "16px", "rule": "1px solid #1b1f24", "gap": "10px"},
    "modern": {"font": "'Segoe UI',Roboto,Helvetica,Arial,sans-serif", "pad": "36px 40px", "h1": "27pt", "ls": "-.01em", "accent": "#1f5eff", "h2m": "18px", "rule": "2px solid #dbe4ff", "gap": "11px"},
    "compact": {"font": "Calibri,'Segoe UI',Arial,sans-serif", "pad": "24px 30px", "h1": "21pt", "ls": "0", "accent": "#0b6b57", "h2m": "11px", "rule": "1px solid #cfe5df", "gap": "6px"},
}


def render_html(data: Dict[str, Any], template: str = "classic") -> str:
    style = _STYLES.get(template, _STYLES["classic"])
    e = T.esc
    b = data["basics"]

    def link(url: str, label: str) -> str:
        return '<a href="%s" rel="noopener noreferrer">%s</a>' % (e(url, quote=True), e(label or url))

    contact: List[str] = [e(x) for x in _contact_bits(b)]
    contact += [link(l["url"], l["label"] or l["url"].split("://", 1)[-1]) for l in b.get("links", [])]
    parts: List[str] = ['<div class="page"><header>', "<h1>%s</h1>" % e(b.get("name") or "Your Name")]
    if b.get("headline"):
        parts.append('<div class="headline">%s</div>' % e(b["headline"]))
    if contact:
        parts.append('<div class="contact">%s</div>' % " &nbsp;·&nbsp; ".join(contact))
    parts.append("</header>")

    def bullets(items: List[str]) -> str:
        return "<ul>%s</ul>" % "".join("<li>%s</li>" % e(i) for i in items) if items else ""

    if data.get("summary"):
        parts.append("<section><h2>Summary</h2><p>%s</p></section>" % e(data["summary"]).replace("\n", "<br>"))
    if data.get("skills"):
        rows = "".join(
            "<p>%s%s</p>" % ("<b>%s:</b> " % e(g["group"]) if g["group"] else "", e(", ".join(g["items"]))) for g in data["skills"]
        )
        parts.append('<section class="skills"><h2>Skills</h2>%s</section>' % rows)
    if data.get("experience"):
        items = []
        for x in data["experience"]:
            head = '<span class="role">%s</span>%s' % (e(x["title"]), (' <span class="org">· %s</span>' % e(x["company"])) if x["company"] else "")
            meta = " · ".join(v for v in (_dates(x), x["location"]) if v)
            items.append('<div class="entry"><div class="row"><div>%s</div><div class="meta">%s</div></div>%s</div>' % (head, e(meta), bullets(x["bullets"])))
        parts.append("<section><h2>Experience</h2>%s</section>" % "".join(items))
    if data.get("projects"):
        items = []
        for p in data["projects"]:
            title = e(p["name"]) if not p["url"] else link(p["url"], p["name"])
            items.append('<div class="entry"><div class="role">%s</div>%s%s</div>' % (title, ("<p>%s</p>" % e(p["description"])) if p["description"] else "", bullets(p["bullets"])))
        parts.append("<section><h2>Projects</h2>%s</section>" % "".join(items))
    if data.get("education"):
        items = []
        for x in data["education"]:
            head = '<span class="role">%s</span>%s' % (e(x["degree"]), (' <span class="org">· %s</span>' % e(x["school"])) if x["school"] else "")
            meta = " · ".join(v for v in (_dates(x), x["location"]) if v)
            items.append('<div class="entry"><div class="row"><div>%s</div><div class="meta">%s</div></div>%s</div>' % (head, e(meta), bullets(x["details"])))
        parts.append("<section><h2>Education</h2>%s</section>" % "".join(items))
    if data.get("certifications"):
        parts.append("<section><h2>Certifications</h2>%s</section>" % bullets([" — ".join(v for v in (c["name"], c["issuer"], c["date"]) if v) for c in data["certifications"]]))
    parts.append("</div>")

    title = "%s — Resume" % (b.get("name") or "Resume")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title><style>%s</style></head><body>%s</body></html>" % (e(title), _CSS_BASE % style, "".join(parts))
    )


def render(data: Dict[str, Any], fmt: str = "html", template: str = "classic") -> str:
    data = normalize(data)
    if fmt == "html":
        return render_html(data, template)
    if fmt == "md":
        return render_markdown(data)
    if fmt == "txt":
        return render_text(data)
    if fmt == "json":
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    raise ValueError("format must be one of: %s" % ", ".join(FORMATS))


# --------------------------------------------------------------------------- #
# File helpers + CLI
# --------------------------------------------------------------------------- #


def load(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if path.lower().endswith((".yaml", ".yml")):
        try:
            import yaml  # type: ignore
        except ImportError:
            raise SystemExit("PyYAML is needed to read YAML (pip install pyyaml), or use JSON.")
        return normalize(yaml.safe_load(text))
    return normalize(json.loads(text))


def _write(path: Optional[str], content: str) -> None:
    if path in (None, "-"):
        sys.stdout.write(content)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        print("wrote %s" % path, file=sys.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docgen.resume", description="Standalone resume generator.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="write a sample resume file to edit")
    p.add_argument("path")

    p = sub.add_parser("build", help="render a resume file")
    p.add_argument("path")
    p.add_argument("--format", choices=FORMATS, default="html")
    p.add_argument("--template", choices=TEMPLATES, default="classic")
    p.add_argument("-o", "--output")

    p = sub.add_parser("tailor", help="re-order a resume for one job advert and report gaps")
    p.add_argument("path")
    p.add_argument("--job", required=True, help="text file containing the job advert")
    p.add_argument("--format", choices=FORMATS, default="html")
    p.add_argument("--template", choices=TEMPLATES, default="classic")
    p.add_argument("-o", "--output")

    p = sub.add_parser("import", help="convert a .md/.txt resume into the editable JSON form")
    p.add_argument("path")
    p.add_argument("-o", "--output")

    p = sub.add_parser("check", help="list what is missing from a resume file")
    p.add_argument("path")

    args = parser.parse_args(argv)
    if args.cmd == "init":
        _write(args.path, json.dumps(SAMPLE, indent=2, ensure_ascii=False) + "\n")
        return 0
    if args.cmd == "import":
        with open(args.path, "r", encoding="utf-8") as fh:
            data = from_text(fh.read())
        _write(args.output, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        print("imported best-effort: open the JSON and check every section.", file=sys.stderr)
        return 0
    data = load(args.path)
    if args.cmd == "check":
        problems = validate(data)
        print("\n".join("- " + p for p in problems) if problems else "looks complete")
        return 1 if problems else 0
    if args.cmd == "tailor":
        with open(args.job, "r", encoding="utf-8") as fh:
            data, report = tailor(data, fh.read())
        print("advert coverage: %d%%" % report["coverage"], file=sys.stderr)
        if report["missing_terms"]:
            print("not mentioned in your resume (add only if true): " + ", ".join(report["missing_terms"]), file=sys.stderr)
    _write(args.output, render(data, args.format, args.template))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
