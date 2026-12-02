"""Tests for the standalone docgen package (no jobpipe imports allowed)."""

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from docgen import _text, letter, resume  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_docgen_does_not_import_jobpipe():
    code = "import sys, docgen.resume, docgen.letter; sys.exit(1 if any(m.startswith('jobpipe') for m in sys.modules) else 0)"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode == 0


def test_resume_renders_all_formats_and_escapes_html():
    hostile = {
        "basics": {"name": "<img src=x onerror=alert(1)>", "links": [{"label": "x", "url": "javascript:alert(1)"}, {"label": "ok", "url": "https://example.com"}]},
        "experience": [{"title": "<script>alert(1)</script>", "company": "A&B", "bullets": ["<b>x</b>"]}],
    }
    html = resume.render(hostile, "html", "modern")
    assert "<script>" not in html and "<img src=x" not in html and "javascript:" not in html
    assert "https://example.com" in html and "A&amp;B" in html
    for fmt in ("md", "txt", "json"):
        assert resume.render(resume.SAMPLE, fmt)
    assert json.loads(resume.render(resume.SAMPLE, "json"))["basics"]["name"] == "Alex Example"


def test_resume_normalize_caps_and_drops_junk():
    data = resume.normalize({"basics": {"name": "A" * 500}, "experience": [{"title": ""}, "nope", {"title": "T", "bullets": ["x"] * 99}], "skills": ["Python, SQL"]})
    assert len(data["basics"]["name"]) <= 100
    assert len(data["experience"]) == 1 and len(data["experience"][0]["bullets"]) <= 12
    assert data["skills"][0]["items"] == ["Python", "SQL"]


def test_tailor_reorders_but_never_invents():
    data = resume.normalize(resume.SAMPLE)
    tailored, report = resume.tailor(data, "We need TypeScript and Kubernetes. Kubernetes experience, TypeScript.")
    assert tailored["skills"][0]["items"][0] == "TypeScript"  # matched skill moved first
    assert "kubernetes" in report["missing_terms"]
    assert resume.all_text(tailored).lower().count("kubernetes") == 0  # nothing added
    assert sorted(b for e in tailored["experience"] for b in e["bullets"]) == sorted(b for e in data["experience"] for b in e["bullets"])


def test_import_from_markdown_roundtrip():
    md = resume.render(resume.SAMPLE, "md")
    back = resume.from_text(md)
    assert back["basics"]["name"] == "Alex Example"
    assert back["basics"]["email"] == "alex@example.com"
    assert back["experience"][0]["title"] == "Backend Developer"
    assert len(back["experience"][0]["bullets"]) == 2
    assert {s for g in back["skills"] for s in g["items"]} >= {"Python", "SQL", "Docker"}


def test_validate_flags_gaps():
    assert resume.validate(resume.normalize({})) 
    assert resume.validate(resume.normalize(resume.SAMPLE)) == []


def test_letter_only_claims_listed_skills_and_flags_gaps():
    base = json.loads(json.dumps(letter.SAMPLE))
    base["skills"] = ["Python", "Docker"]
    r = letter.generate(base)
    assert "Python" in r["text"] and "Kubernetes" not in r["text"]
    assert r["matched_skills"] == ["Python", "Docker"] or set(r["matched_skills"]) == {"Python", "Docker"}
    empty = letter.generate({"sender": {"name": "A"}, "recipient": {"company": "Acme"}})
    assert "the the" not in empty["text"] and "role role" not in empty["text"]
    assert any("[" in p for p in empty["paragraphs"]) and empty["warnings"]  # placeholders, loudly flagged


def test_letter_no_overlap_makes_no_claim():
    r = letter.generate({"sender": {"name": "A"}, "recipient": {"company": "X"}, "job": {"title": "Chef", "description": "knife skills and sauces"}, "skills": ["Python"]})
    assert r["matched_skills"] == []
    assert any("None of your listed skills" in w for w in r["warnings"])


def test_letter_escapes_html_and_tones_differ():
    r = letter.generate({"sender": {"name": "<b>A</b>"}, "recipient": {"company": "Acme <i>Ltd</i>"}, "job": {"title": "Dev"}})
    assert "<b>A</b>" not in r["html"] and "<i>Ltd</i>" not in r["html"]
    openings = {t: letter.generate({"sender": {"name": "A"}, "recipient": {"company": "Acme"}, "job": {"title": "Dev"}, "tone": t})["paragraphs"][0] for t in letter.TONES}
    assert len(set(openings.values())) == 3


def test_cli_entry_points(tmp_path):
    env = dict(os.environ, PYTHONPATH=ROOT)
    r = str(tmp_path / "r.json")
    l = str(tmp_path / "l.json")
    for args in (["docgen.resume", "init", r], ["docgen.letter", "init", l]):
        assert subprocess.run([sys.executable, "-m", *args], env=env, cwd=str(tmp_path)).returncode == 0
    out = subprocess.run([sys.executable, "-m", "docgen.resume", "build", r, "--format", "md"], env=env, capture_output=True, text=True, cwd=str(tmp_path))
    assert out.returncode == 0 and out.stdout.startswith("# Alex Example")
    out = subprocess.run([sys.executable, "-m", "docgen.letter", "build", l], env=env, capture_output=True, text=True, cwd=str(tmp_path))
    assert out.returncode == 0 and "Dear Hiring Team," in out.stdout


def test_text_helpers():
    assert _text.safe_url("javascript:alert(1)") == ""
    assert _text.safe_url("github.com/x") == "https://github.com/x"
    assert _text.contains_term("I know C++ and .NET", "C++") and not _text.contains_term("I know C++", "C")
