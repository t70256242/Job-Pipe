"""Regression tests for bugs found in review. Run: python -m pytest tests -q"""

import os
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

from jobpipe import assist, doctor, filters, resume, sources, sponsors, visa  # noqa: E402
from jobpipe.config import load_config  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml")


def _write(tmp_path: Path, body: str, name: str = "config.yaml") -> Path:
    """Write a test config. The loader needs a search, so add one if absent."""
    text = textwrap.dedent(body)
    if name == "config.yaml" and "searches:" not in text:
        text += "\nsearches:\n  - {name: default, keywords: [anything]}\n"
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# ---- visa ------------------------------------------------------------------
def test_repeated_refusal_is_not_mixed():
    text = (
        "We do not offer visa sponsorship for this role. "
        "Note: we do not offer visa sponsorship for any role."
    )
    assert visa.classify(text)[0] == "no_sponsorship"


def test_refusal_plus_genuine_offer_is_mixed():
    text = "We do not offer visa sponsorship. Elsewhere: visa sponsorship is available for senior hires."
    assert visa.classify(text)[0] == "mixed"


def test_logic_version_is_part_of_pattern_version():
    assert visa.LOGIC_VERSION
    assert visa.pattern_version([], [])


# ---- salary ----------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("£1,200 per day", None),
        ("£60/hr", None),
        ("£300 p/d", None),
        ("£50,000 - £60,000", (50000.0, 60000.0)),
        ("£4,000 per month", (48000.0, 48000.0)),
        ("£45,000 per annum", (45000.0, 45000.0)),
        ("$150k-$180k", (150000.0, 180000.0)),
        ("3 years experience", None),
    ],
)
def test_parse_salary_periods(text, expected):
    assert filters.parse_salary(text) == expected


# ---- sponsors --------------------------------------------------------------
def test_sponsor_normalise_is_strict():
    n = sponsors.normalise
    assert n("Acme Data Ltd.") == "acme data"
    assert n("ACME-DATA (UK) Limited") == "acme data"
    assert n("Acme Group") != n("Acme")  # not provably the same employer
    assert n("Acme Holdings") != n("Acme")
    assert n("Ltd") == "ltd"  # never normalise to nothing


# ---- assist ----------------------------------------------------------------
def test_assist_refuses_urlless_jobs():
    with pytest.raises(assist.AssistError):
        assist.match_pattern("")
    assert assist.match_pattern("https://boards.greenhouse.io/x/jobs/1") == "https://boards.greenhouse.io/*"


def test_assist_header_cannot_be_injected():
    safe = assist.header_safe("Acme - Dev\n// @grant GM_xmlhttpRequest")
    assert "\n" not in safe and "\r" not in safe


# ---- workday ---------------------------------------------------------------
def _workday_cfg(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        profile: {name: T, email: t@example.com}
        sources:
          workday:
            enabled: true
            pages: 10
            delay: 0
            detail_cap: 0
            companies:
              - {tenant: a, site: S, name: A}
              - {tenant: b, site: S, name: B}
        searches:
          - {name: s, keywords: ["data engineer"]}
        """,
    )
    return load_config(str(path))


def test_workday_pages_when_total_is_zero_after_first_page(tmp_path, monkeypatch):
    cfg = _workday_cfg(tmp_path)
    calls = {"a": 0}

    def fake(self, url, method="GET", json_body=None, **kw):
        if "/a/" in url:
            offset = json_body["offset"]
            calls["a"] += 1
            if offset >= 40:
                return {"total": 0, "jobPostings": []}
            postings = [{"title": "Data Engineer %d" % (offset + i), "externalPath": "/job/%d" % (offset + i)} for i in range(20)]
            return {"total": 40 if offset == 0 else 0, "jobPostings": postings}
        raise sources.SourceError("boom")

    monkeypatch.setattr(sources.Fetcher, "get_json", fake)
    fetcher = sources.Fetcher(cfg)
    jobs = sources.workday(fetcher, cfg.searches[0])
    assert len(jobs) == 40  # old code stopped at 20 when total came back as 0
    assert any("b/S" in w for w in fetcher.warnings)  # failed tenant is reported


def test_partial_source_is_reported_not_silent(tmp_path, monkeypatch):
    cfg = _workday_cfg(tmp_path)

    def fake(self, url, method="GET", json_body=None, **kw):
        if "/a/" in url:
            return {"total": 1, "jobPostings": [{"title": "Data Engineer", "externalPath": "/job/1"}]}
        raise sources.SourceError("boom")

    monkeypatch.setattr(sources.Fetcher, "get_json", fake)
    name, jobs, error = sources._run_source(cfg, "workday", cfg.searches[0])
    assert len(jobs) == 1 and error and error.startswith("partial:")


def test_role_hint_comes_from_config(tmp_path):
    cfg = load_config(str(_write(tmp_path, """
        searches:
          - {name: n, keywords: ["registered nurse"]}
        """)))
    hint = sources.role_hint(cfg, {})
    assert hint.search("Registered Nurse - Ward 4")
    assert not hint.search("Data Engineer")
    explicit = sources.role_hint(cfg, {"role_hint": ["pharmacist"]})
    assert explicit.search("Senior Pharmacist")


def test_user_agent_placeholder_uses_profile_email(tmp_path):
    cfg = load_config(str(_write(tmp_path, """
        profile: {email: me@mydomain.com}
        http: {user_agent: "jobpipe/0.1 (replace-with-your-email@example.com)"}
        """)))
    assert "me@mydomain.com" in sources.user_agent(cfg)


# ---- other roles via YAML ----------------------------------------------------
def test_vocabulary_can_replace_builtin_list(tmp_path):
    cfg = load_config(str(_write(tmp_path, """
        vocabulary: {replace_builtin: true, terms: ["Triage", "Cannulation"]}
        """)))
    vocab = resume.vocabulary(cfg)
    assert vocab == ("Triage", "Cannulation")
    assert resume.extract_skills("Strong triage and Python skills", vocab) == ["Triage"]


def test_generic_title_words_are_configurable(tmp_path):
    cfg = load_config(str(_write(tmp_path, """
        matching: {generic_title_words: ["ward"]}
        """)))
    generic = filters.generic_title_words(cfg)
    assert "ward" in generic and "senior" in generic
    assert not filters.title_matches("Ward Sister", ["ward sister nurse"], "domain", generic)
    assert filters.title_matches("Ward Sister", ["ward sister nurse"], "domain")


def test_disabled_searches_are_skipped(tmp_path):
    cfg = load_config(str(_write(tmp_path, """
        searches:
          - {name: "alpha", keywords: [a]}
          - {name: "beta", enabled: false, keywords: [b]}
        """)))
    assert [s.name for s in cfg.active_searches] == ["alpha"]
    assert cfg.search("beta").enabled is False


def test_single_config_file_no_overlay_merging(tmp_path, monkeypatch):
    """One file only: a sibling config.local.yaml must be ignored, not merged."""
    monkeypatch.delenv("JP_TEST_KEY", raising=False)
    _write(tmp_path, """
        profile: {name: Real Person, email: real@mydomain.com}
        sources: {adzuna: {app_id: "${JP_TEST_KEY}"}}
        """)
    _write(tmp_path, "profile: {name: Overlay Person}\n", name="config.local.yaml")
    (tmp_path / ".env").write_text("JP_TEST_KEY='secret-value'\n# comment\n", encoding="utf-8")
    cfg = load_config(str(tmp_path / "config.yaml"))
    assert cfg.profile["name"] == "Real Person"
    assert cfg.sources["adzuna"]["app_id"] == "secret-value"  # .env still feeds ${VARS}


def test_init_creates_config_from_example(tmp_path):
    from jobpipe.config import init_config

    (tmp_path / "config.example.yaml").write_text(
        "searches:\n  - {name: a, keywords: [x]}\n", encoding="utf-8"
    )
    target = init_config(str(tmp_path / "config.yaml"))
    assert target.is_file()
    target.write_text("edited: true\n", encoding="utf-8")
    init_config(str(tmp_path / "config.yaml"))  # never clobbers without force
    assert target.read_text(encoding="utf-8") == "edited: true\n"


def test_doctor_flags_skills_the_resume_does_not_back(tmp_path):
    (tmp_path / "cv.md").write_text("Nurse. Triage and Cannulation.", encoding="utf-8")
    cfg = load_config(str(_write(tmp_path, """
        profile: {name: Real Person, email: real@mydomain.com, resume: cv.md, skills: [triage, kubernetes]}
        """)))
    messages = [m for level, m in doctor.profile_checks(cfg) if level == doctor.WARN]
    assert any("kubernetes" in m for m in messages)
    assert not any("triage" in m.lower() and "not found" in m for m in messages)


def test_shipped_example_has_no_personal_data():
    root = Path(__file__).resolve().parent.parent
    text = (root / "config.example.yaml").read_text(encoding="utf-8")
    cfg = load_config(str(root / "config.example.yaml"))
    assert cfg.profile["name"] == "Your Name"
    assert "@gmail" not in text and cfg.profile.get("phone") in ("", None)
