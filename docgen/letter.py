"""Cover-letter generator: your facts + the job advert in, a finished letter out.

Standalone (standard library only).

    python -m docgen.letter init  letter.json
    python -m docgen.letter build letter.json --format md -o letter.md

As a library:

    from docgen import letter
    result = letter.generate({...})
    print(result["text"])        # also result["markdown"], result["html"]
    print(result["warnings"])    # anything you still need to fill in

Honesty rule: the letter only claims skills you list and achievements you
write. It never invents experience. Where it has nothing to say it leaves a
clearly marked [placeholder] and tells you, rather than bluffing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from typing import Any, Dict, List, Optional

from . import _text as T

TONES = ("formal", "warm", "direct")
LENGTHS = ("short", "standard")
FORMATS = ("txt", "md", "html", "json")

SAMPLE: Dict[str, Any] = {
    "sender": {
        "name": "Alex Example",
        "email": "alex@example.com",
        "phone": "+44 7700 900123",
        "location": "London, UK",
        "links": ["https://github.com/alex-example"],
    },
    "recipient": {"name": "", "company": "Northwind Analytics", "address": ""},
    "job": {
        "title": "Backend Developer",
        "location": "London",
        "description": "We are looking for a backend developer with Python, PostgreSQL and Docker experience to build reliable APIs.",
    },
    "tone": "warm",
    "length": "standard",
    "years": "5",
    "skills": ["Python", "PostgreSQL", "Docker", "REST APIs", "Git"],
    "achievements": [
        "I built a payments API handling two million requests a day with 99.95% uptime",
        "I cut a nightly batch job from four hours to forty minutes by redesigning the load step",
    ],
    "motivation": "Northwind's focus on making data reliable for small retailers is the kind of problem I enjoy working on.",
    "availability": "",
    "visa": {"include": False, "needs_sponsorship": False, "statement": ""},
    "date": "",
}


def _s(value: Any, limit: int = 200) -> str:
    return T.clean_line(value, limit)


def normalize(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    sender_in = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}
    recip_in = raw.get("recipient") if isinstance(raw.get("recipient"), dict) else {}
    job_in = raw.get("job") if isinstance(raw.get("job"), dict) else {}
    visa_in = raw.get("visa") if isinstance(raw.get("visa"), dict) else {}
    tone = _s(raw.get("tone"), 20).lower()
    length = _s(raw.get("length"), 20).lower()
    return {
        "sender": {
            "name": _s(sender_in.get("name"), 100),
            "email": _s(sender_in.get("email"), 120),
            "phone": _s(sender_in.get("phone"), 40),
            "location": _s(sender_in.get("location"), 100),
            "links": [u for u in (T.safe_url(x) for x in T.as_list(sender_in.get("links"))) if u and not u.startswith("mailto:")][:4],
        },
        "recipient": {
            "name": _s(recip_in.get("name"), 100),
            "company": _s(recip_in.get("company"), 120) or _s(job_in.get("company"), 120),
            "address": T.clean_block(recip_in.get("address"), 300),
        },
        "job": {
            "title": _s(job_in.get("title"), 140),
            "location": _s(job_in.get("location"), 100),
            "description": T.clean_block(job_in.get("description"), 20000),
        },
        "tone": tone if tone in TONES else "warm",
        "length": length if length in LENGTHS else "standard",
        "years": _s(raw.get("years"), 10),
        "skills": T.as_list(raw.get("skills"))[:40],
        "achievements": [_s(a, 400) for a in (raw.get("achievements") if isinstance(raw.get("achievements"), list) else T.as_list(raw.get("achievements"))) if _s(a, 400)][:6],
        "motivation": T.clean_block(raw.get("motivation"), 700),
        "availability": _s(raw.get("availability"), 120),
        "visa": {
            "include": bool(visa_in.get("include")),
            "needs_sponsorship": bool(visa_in.get("needs_sponsorship")),
            "statement": T.clean_block(visa_in.get("statement"), 500),
        },
        "date": _s(raw.get("date"), 40),
    }


def _sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" else text + "."


def _relevance(text: str, terms: List[str]) -> int:
    return sum(1 for t in terms if T.contains_term(text, t))


def generate(raw: Any, placeholders: bool = True) -> Dict[str, Any]:
    d = normalize(raw)
    s, r, job = d["sender"], d["recipient"], d["job"]
    company = r["company"] or "your company"
    title = job["title"]
    role_noun = "%s role" % title if title else "open role"
    position_noun = "%s position" % title if title else "open position"
    advert = job["description"]
    warnings: List[str] = []
    tone = d["tone"]
    short = d["length"] == "short"

    if not s["name"]:
        warnings.append("Add your name so the letter can be signed.")
    if not job["title"]:
        warnings.append("Add the job title.")
    if not r["company"]:
        warnings.append("Add the company name.")

    # --- greeting ---------------------------------------------------------
    greeting = "Dear %s," % r["name"] if r["name"] else "Dear Hiring Team,"

    # --- opening ----------------------------------------------------------
    where = " in %s" % job["location"] if job["location"] and tone == "formal" else ""
    opening = {
        "formal": "I am writing to apply for the %s at %s%s." % (position_noun, company, where),
        "warm": "I was glad to see the %s at %s and would love to be considered for it." % (role_noun, company),
        "direct": "I am applying for the %s at %s." % (role_noun, company),
    }[tone]
    paragraphs: List[str] = [opening]

    # --- fit: only skills you listed, ranked by how much the advert stresses them
    matched: List[str] = []
    if advert and d["skills"]:
        low = advert.lower()
        matched = sorted((k for k in d["skills"] if T.contains_term(advert, k)), key=lambda k: (-low.count(k.lower()), k.lower()))
    years = "%s years of" % d["years"] if d["years"] and re.fullmatch(r"\d{1,2}(\.\d)?\+?", d["years"]) else ""
    top = matched[:5]
    if top:
        paragraphs.append(_fit_sentence(tone, top, years, short))
    elif d["skills"]:
        skills = d["skills"][:4]
        paragraphs.append("My background includes %s%s." % ((years + " experience with ") if years else "", T.join_natural(skills)))
        if advert:
            warnings.append("None of your listed skills appear in the advert, so the letter does not claim a match. Check the skills list or the advert text.")
    else:
        warnings.append("Add your key skills so the letter can say what you bring.")

    # --- achievements: your words, most relevant to the advert first ------------
    terms = T.top_terms(advert, 30) if advert else []
    achievements = sorted(d["achievements"], key=lambda a: -_relevance(a, terms))
    take = 1 if short else 2
    if achievements:
        chosen = [_sentence(a) for a in achievements[:take]]
        lead_in = {"formal": "For example, ", "warm": "For instance, ", "direct": ""}[tone]
        first = chosen[0]
        if lead_in and first.startswith("I "):
            first = lead_in + first
        paragraphs.append(" ".join([first] + chosen[1:]))
    elif placeholders:
        paragraphs.append("[Add one concrete achievement with a number, for example what you built and its result.]")
        warnings.append("Add at least one achievement; a letter without evidence is easy to ignore.")

    # --- why this company (your words only) -----------------------------------
    if d["motivation"]:
        paragraphs.append(_sentence(d["motivation"]) if "\n" not in d["motivation"] and len(d["motivation"]) < 260 else d["motivation"])
    elif placeholders and not short:
        paragraphs.append("[Add one or two sentences on why you want to work at %s specifically.]" % company)
        warnings.append("Say why this company: it is the part recruiters remember.")

    # --- visa / right to work (only if you ask for it) ----------------------------
    if d["visa"]["include"]:
        if d["visa"]["statement"]:
            paragraphs.append(d["visa"]["statement"])
        elif d["visa"]["needs_sponsorship"]:
            paragraphs.append("I would require visa sponsorship for this role, and I am happy to share any details that help your team assess that.")
        else:
            paragraphs.append("I have the right to work in the country where this role is based and do not require sponsorship.")
    if d["availability"]:
        paragraphs.append("I am available to start %s." % d["availability"].rstrip("."))

    # --- close --------------------------------------------------------------
    closing = {
        "formal": "Thank you for considering my application. I would welcome the opportunity to discuss how I can contribute to %s." % company,
        "warm": "Thank you for taking the time to read this. I would enjoy talking about how I could help the team at %s." % company,
        "direct": "I would welcome a conversation about the role. Thank you for your time.",
    }[tone]
    paragraphs.append(closing)

    signoff = {"formal": "Yours sincerely," if r["name"] else "Yours faithfully,", "warm": "Warm regards,", "direct": "Best regards,"}[tone]

    # --- analysis -----------------------------------------------------------
    own_text = " ".join(d["skills"] + d["achievements"] + [d["motivation"]]).lower()
    missing = [t for t in terms if t not in own_text][:12]
    body_words = sum(len(p.split()) for p in paragraphs)
    limit = 230 if short else 380
    if body_words > limit:
        warnings.append("The letter is %d words; aim for under %d so it fits one page." % (body_words, limit))
    if any(p.startswith("[") for p in paragraphs):
        warnings.append("Replace the [bracketed] text before you send it.")

    contact = [x for x in (s["email"], s["phone"], s["location"]) + tuple(s["links"]) if x]
    today = d["date"] or date.today().strftime("%d %B %Y").lstrip("0")
    subject = "Application: %s%s" % (title or "open role", (" — " + s["name"]) if s["name"] else "")

    text_parts = [s["name"]] if s["name"] else []
    text_parts += contact + ["", today, ""]
    if r["name"] or r["company"]:
        text_parts += [x for x in (r["name"], r["company"]) if x] + ([r["address"]] if r["address"] else []) + [""]
    text_parts += [greeting, ""]
    for p in paragraphs:
        text_parts += [p, ""]
    text_parts += [signoff, s["name"] or "[Your name]"]
    text = "\n".join(text_parts).strip() + "\n"

    md_parts = ["**%s**  " % s["name"]] if s["name"] else []
    md_parts += [" · ".join(contact), "", today, ""]
    md_parts += [greeting, ""]
    for p in paragraphs:
        md_parts += [p, ""]
    md_parts += [signoff + "  ", s["name"] or "[Your name]"]
    markdown = "\n".join(md_parts).strip() + "\n"

    return {
        "subject": subject,
        "greeting": greeting,
        "paragraphs": paragraphs,
        "signoff": signoff,
        "text": text,
        "markdown": markdown,
        "html": _html(s, contact, today, r, greeting, paragraphs, signoff, subject),
        "matched_skills": matched,
        "job_terms_missing": missing,
        "word_count": body_words,
        "warnings": warnings,
    }


def _fit_sentence(tone: str, top: List[str], years: str, short: bool) -> str:
    listed = T.join_natural(top[:3] if short else top)
    exp = "%s hands-on experience" % years if years else "hands-on experience"
    if tone == "formal":
        return "Your advert highlights %s. I bring %s with each." % (listed, exp)
    if tone == "warm":
        return "Your advert mentions %s, which is where I am strongest: I have %s with each." % (listed, exp)
    return "The advert asks for %s. I have %s with each." % (listed, exp)


_LETTER_CSS = (
    "body{margin:0;background:#fff;color:#1b1f24;font:11.5pt/1.55 Georgia,'Times New Roman',serif}"
    ".page{max-width:720px;margin:0 auto;padding:44px 48px}"
    ".from{margin-bottom:22px;color:#364049;font-size:10.5pt}.from b{font-size:13pt;color:#1b1f24}"
    "p{margin:0 0 12px}.to{margin:18px 0}"
    "@page{size:A4;margin:18mm}@media print{.page{padding:0}}"
)


def _html(s: Dict[str, Any], contact: List[str], today: str, r: Dict[str, Any], greeting: str, paragraphs: List[str], signoff: str, subject: str) -> str:
    e = T.esc
    head = ""
    if s["name"] or contact:
        head = '<div class="from">%s%s</div>' % ("<b>%s</b><br>" % e(s["name"]) if s["name"] else "", e(" · ".join(contact)))
    to = ""
    if r["name"] or r["company"]:
        to = '<div class="to">%s</div>' % "<br>".join(e(x) for x in (r["name"], r["company"]) if x)
    body = "".join("<p>%s</p>" % e(p).replace("\n", "<br>") for p in paragraphs)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title><style>%s</style></head><body><div class=\"page\">%s<p>%s</p>%s<p>%s</p>%s<p>%s<br>%s</p></div></body></html>"
        % (e(subject), _LETTER_CSS, head, e(today), to, e(greeting), body, e(signoff), e(s["name"] or "[Your name]"))
    )


def render(result: Dict[str, Any], fmt: str = "txt") -> str:
    if fmt == "txt":
        return result["text"]
    if fmt == "md":
        return result["markdown"]
    if fmt == "html":
        return result["html"]
    if fmt == "json":
        return json.dumps({k: v for k, v in result.items() if k not in ("html",)}, indent=2, ensure_ascii=False) + "\n"
    raise ValueError("format must be one of: %s" % ", ".join(FORMATS))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docgen.letter", description="Standalone cover-letter generator.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="write a sample input file to edit")
    p.add_argument("path")
    p = sub.add_parser("build", help="generate a letter from an input file")
    p.add_argument("path")
    p.add_argument("--format", choices=FORMATS, default="txt")
    p.add_argument("--tone", choices=TONES)
    p.add_argument("--no-placeholders", action="store_true", help="omit [bracketed] gaps instead of marking them")
    p.add_argument("-o", "--output")
    args = parser.parse_args(argv)

    if args.cmd == "init":
        with open(args.path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(SAMPLE, indent=2, ensure_ascii=False) + "\n")
        print("wrote %s" % args.path, file=sys.stderr)
        return 0
    with open(args.path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if args.tone:
        raw["tone"] = args.tone
    result = generate(raw, placeholders=not args.no_placeholders)
    for w in result["warnings"]:
        print("note: " + w, file=sys.stderr)
    out = render(result, args.format)
    if args.output and args.output != "-":
        with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(out)
        print("wrote %s" % args.output, file=sys.stderr)
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
