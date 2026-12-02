"""Logic tests that need no network. Run: python tests/smoke_test.py"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobpipe import filters, scoring, visa  # noqa: E402
from jobpipe.config import load_config  # noqa: E402
from jobpipe.models import Job  # noqa: E402

FAILS = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILS.append(name)


def make_job(**kwargs) -> Job:
    base = dict(
        source="test",
        external_id="1",
        company="Acme",
        title="Data Engineer",
        location="London, United Kingdom",
        description="Python, SQL, dbt and Airflow. Build pipelines on AWS.",
        posted_at="2026-01-01",
    )
    base.update(kwargs)
    return Job(**base)


def test_visa() -> None:
    print("\nvisa classification")
    cases = [
        ("We are able to offer visa sponsorship.", "sponsors"),
        ("Visa sponsorship is available for this role.", "sponsors"),
        ("We sponsor skilled worker visas.", "sponsors"),
        ("We cannot sponsor visas at this time.", "no_sponsorship"),
        ("This role does not offer visa sponsorship.", "no_sponsorship"),
        ("Unfortunately we are unable to sponsor.", "no_sponsorship"),
        ("No visa sponsorship available.", "no_sponsorship"),
        ("Applicants must have unrestricted right to work in the UK.", "no_sponsorship"),
        ("This role requires active SC clearance.", "no_sponsorship"),
        ("Sponsorship is not required for this role.", "unknown"),
        ("We build data pipelines.", "unknown"),
        ("Sponsorship available. We do not sponsor remote candidates.", "mixed"),
    ]
    for text, expected in cases:
        label, _ = visa.classify(text)
        check("%-62s -> %s" % (text[:60], expected), label == expected, "got %r" % label)

    label, _ = visa.classify("We are not able to sponsor. Blue card not offered.")
    check("negation beats embedded positive", label == "no_sponsorship", "got %r" % label)

    check("pattern version is stable", visa.pattern_version() == visa.pattern_version())
    check(
        "pattern version tracks extras",
        visa.pattern_version() != visa.pattern_version(["extra"]),
    )


def test_salary() -> None:
    print("\nsalary parsing")
    check("range", filters.parse_salary("GBP 75,000 - 95,000") == (75000.0, 95000.0))
    check("k suffix", filters.parse_salary("$120k-$150k") == (120000.0, 150000.0))
    check("no numbers", filters.parse_salary("competitive") is None)
    check("ignores days", filters.parse_salary("30 days holiday") is None)


def test_filters() -> None:
    print("\nhard filters")
    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")

    ok, _ = filters.evaluate(make_job(), search, "sponsors", cfg)
    check("keeps sponsored uk role", ok)

    ok, reasons = filters.evaluate(make_job(description="No sponsorship."), search, "no_sponsorship", cfg)
    check("drops explicit refusal", not ok, str(reasons))

    ok, _ = filters.evaluate(make_job(location="Austin, Texas"), search, "sponsors", cfg)
    check("drops wrong location", not ok)

    ok, _ = filters.evaluate(make_job(location="", remote=True), search, "sponsors", cfg)
    check("drops blank location in a located search", not ok)

    ok, _ = filters.evaluate(
        make_job(location="Malaga", remote=True), search, "sponsors", cfg
    )
    check("a remote flag does not override a foreign city", not ok)

    ok, _ = filters.evaluate(
        make_job(location="", remote=True),
        cfg.search("remote-no-sponsorship-needed"),
        "unknown",
        cfg,
    )
    check("blank location ok for remote-only search", ok)

    ok, _ = filters.evaluate(make_job(title="Data Engineering Intern"), search, "sponsors", cfg)
    check("drops excluded seniority", not ok)

    ok, _ = filters.evaluate(make_job(company="BadCorp"), search, "sponsors", cfg)
    check("keeps non-excluded company", ok)

    remote_search = cfg.search("remote-no-sponsorship-needed")
    ok, _ = filters.evaluate(
        make_job(location="Remote", description="No sponsorship.", remote=True),
        remote_search,
        "no_sponsorship",
        cfg,
    )
    check("no-sponsorship search ignores refusals", ok)


def test_scoring() -> None:
    print("\nscoring")
    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")
    strong = make_job(title="Senior Data Engineer")
    weak = make_job(title="Account Manager", description="Sales role.")
    s_strong, r1 = scoring.score_job(strong, search, "sponsors", cfg)
    s_weak, r2 = scoring.score_job(weak, search, "unknown", cfg)
    check("strong role outranks weak one", s_strong > s_weak, "%s vs %s" % (s_strong, s_weak))
    check("score in 0..100", 0 <= s_strong <= 100 and 0 <= s_weak <= 100)
    check("reasons produced", bool(r1) and bool(r2))


def test_config() -> None:
    print("\nconfig")
    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    check("six searches loaded", len(cfg.searches) == 6, str([s.name for s in cfg.searches]))
    check("defaults inherited", "London" in cfg.search("uk-data-engineering").locations)
    check(
        "internship search clears the intern exclusion",
        cfg.search("internships").seniority_exclude == [],
    )
    check(
        "internship search keeps the intern filter elsewhere",
        "intern" in cfg.search("uk-data-engineering").seniority_exclude,
    )
    check(
        "per-search visa override",
        cfg.search("remote-no-sponsorship-needed").visa.needs_sponsorship is False,
    )
    check("uk search needs sponsorship", cfg.search("uk-data-engineering").visa.needs_sponsorship is True)
    check("anywhere search has no location filter", cfg.search("sponsored-anywhere").locations == [])
    check(
        "anywhere search clears exclusions",
        cfg.search("sponsored-anywhere").location_exclude == [],
    )
    check("enabled sources", "remotive" in cfg.enabled_sources())
    check("disabled sources excluded", "adzuna" not in cfg.enabled_sources())


def test_tracking() -> None:
    print("\napplication tracking")
    import pathlib
    import tempfile
    from datetime import date, timedelta

    from jobpipe.store import Store

    tmp = pathlib.Path(tempfile.mkdtemp()) / "tracking.sqlite"
    with Store(tmp) as store:
        job_id = store.upsert_job(make_job(), "sponsors", [])
        store.record_match(job_id, "s", 50.0, ["test match"])
        store.set_status(job_id, "applied", "s", follow_up_days=7)

        row = store.matches(search="s")[0]
        check("applied_at stamped", row["applied_at"] is not None)
        expected = (date.today() + timedelta(days=7)).isoformat()
        check("follow-up scheduled", row["follow_up_at"] == expected, repr(row["follow_up_at"]))

        check("not due yet", store.followups("2026-01-01") == [])
        future = (date.today() + timedelta(days=8)).isoformat()
        check("due later", len(store.followups(future)) == 1)

        store.set_status(job_id, "rejected", "s")
        long_future = (date.today() + timedelta(days=60)).isoformat()
        check("rejection clears follow-up", store.followups(long_future) == [])

        # Re-marking applied must not move the original application date.
        store.record_match(job_id, "s", 50.0, ["test match"], status="applied")
        store.set_status(job_id, "applied", "s", follow_up_days=14)
        again = store.matches(search="s")[0]
        check("first applied_at preserved", again["applied_at"] == row["applied_at"])

        store.snooze(job_id, 3)
        snoozed = store.matches(search="s")[0]
        check(
            "snooze moves the follow-up",
            snoozed["follow_up_at"] == (date.today() + timedelta(days=3)).isoformat(),
            str(snoozed["follow_up_at"]),
        )
        check("snooze keeps the status", snoozed["status"] == "applied")


def test_resume() -> None:
    print("\nresume parsing")
    from jobpipe import resume

    text = (
        "Alex Example\n"
        "alex@example.com | https://github.com/alexexample\n"
        "6 years building data platforms with Python, SQL, dbt and Airflow; ready to go deep.\n"
        "Snowflake, Kubernetes and Terraform in production. Led a team of four.\n"
    )
    skills = resume.extract_skills(text)
    for expected in ("Python", "SQL", "dbt", "Airflow", "Snowflake", "Kubernetes", "Terraform"):
        check("detects %s" % expected, expected in skills, str(skills))
    check("ignores the verb 'go'", "Go" not in skills)
    check("does not split SQL out of Postgres", "SQL" in skills)

    facts = resume.extract_facts(text)
    check("email extracted", facts["email"] == "alex@example.com", facts["email"])
    check("link extracted", any("github.com" in link for link in facts["links"]))
    check("years extracted", facts["years_experience"] == 6, str(facts["years_experience"]))

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    cfg.profile = dict(cfg.profile)
    cfg.profile["resume"] = "../../profiles/example_resume.md"
    merged = resume.profile_skills(cfg)
    check("resume skills merged into profile", "Looker" in merged, str(merged[:8]))
    check("configured skills still present", "python" in merged)
    check("canonical spelling helper", resume.display_skill("sql") == "SQL")


def test_hooks() -> None:
    print("\nhooks")
    from jobpipe import hooks

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")
    job = make_job(
        company="Acme",
        title="Senior Data Engineer",
        description=(
            "Acme is building a real-time fraud detection platform on Kafka and Flink. "
            "You will own the streaming ingestion layer end to end. "
            "We offer 25 days holiday and a pension."
        ),
    )
    text, source = hooks.resolve(job, search, cfg)
    check("hook produced", bool(text))
    check("extract mode used", source == "extract", source)
    check("hook quotes the advert", "What stands out" in text or "emphasis on" in text, text)
    check("skips the benefits sentence", "25 days" not in text, text)
    check("hook stays short", len(text) <= 320, str(len(text)))
    again, _ = hooks.resolve(job, search, cfg)
    check("hook is deterministic", text == again)

    heading_job = make_job(
        description=(
            "An Overview of this role As a Data Engineer you will build streaming "
            "pipelines on Kafka for the fraud team."
        )
    )
    heading_hook = hooks.extract_hook(heading_job, search, cfg)
    check("section heading stripped", "An Overview" not in heading_hook, heading_hook)

    cfg.hooks = {"mode": "bank", "bank": [{"match": ["data engineer"], "text": "Banked: $company."}]}
    banked, source = hooks.resolve(job, search, cfg)
    check("bank mode matches", source == "bank" and "Acme" in banked, banked)

    cfg.hooks = {"mode": "off"}
    plain, source = hooks.resolve(job, search, cfg)
    check("off mode uses template", source == "template" and "Acme" in plain, plain)


def test_assist() -> None:
    print("\nassist script")
    from jobpipe import assist

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    job = make_job(
        company="Acme",
        title="Data Engineer",
        url="https://boards.greenhouse.io/acme/jobs/1",
    )
    script = assist.render(cfg, job, "Dear Hiring Team,\n\nHello.")
    check("userscript header", script.startswith("// ==UserScript=="))
    check(
        "matches the job host",
        "// @match        https://boards.greenhouse.io/*" in script,
        assist.match_pattern(job.url),
    )
    check("carries the letter", "Dear Hiring Team" in script)
    check("offers a fill action", "Fill fields" in script)
    check("reminds about the CV upload", "Attach your CV yourself" in script)
    check("never auto-submits", ".submit(" not in script and "requestSubmit" not in script)
    check("embeds the profile", '"company": "Acme"' in script and '"email"' in script)


def test_closed() -> None:
    print("\nclosed listings")
    import pathlib
    import tempfile

    from jobpipe import filters, packets
    from jobpipe.store import Store

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")
    tmp = pathlib.Path(tempfile.mkdtemp()) / "closed.sqlite"
    with Store(tmp) as store:
        job_a = make_job(company="Alpha", title="Data Engineer")
        job_b = make_job(company="Beta", title="Data Engineer")
        store.upsert_job(job_a)
        bid = store.upsert_job(job_b)

        gone = store.mark_gone("test", [job_a.fingerprint])
        check("only the unseen job is flagged", gone == 1, str(gone))
        check("closed count", store.closed_count() == 1, str(store.closed_count()))

        store.upsert_job(job_b)
        check("re-seen job is reopened", store.get_job(bid)["gone_at"] is None)

        store.mark_gone("test", [job_a.fingerprint])
        job = packets.job_from_row(dict(store.get_job(bid)))
        check("closed flag reaches Job", job.closed is True)
        ok, reasons = filters.evaluate(job, search, "unknown", cfg)
        check(
            "closed job is filtered out",
            (not ok) and "no longer" in reasons[0],
            str(reasons),
        )

    from jobpipe import sources

    check("a company board is a full feed", sources.is_full_feed("greenhouse", cfg))
    check("arbeitnow is not a full feed", not sources.is_full_feed("arbeitnow", cfg))
    check("remoteok is not a full feed", not sources.is_full_feed("remoteok", cfg))


def test_prune() -> None:
    print("\nprune")
    import pathlib
    import tempfile

    from jobpipe.store import Store

    tmp = pathlib.Path(tempfile.mkdtemp()) / "prune.sqlite"
    with Store(tmp) as store:
        old = make_job(company="Old", title="Data Engineer")
        acted = make_job(company="Acted", title="Data Engineer")
        recent = make_job(company="Recent", title="Data Engineer")
        old_id = store.upsert_job(old)
        acted_id = store.upsert_job(acted)
        recent_id = store.upsert_job(recent)

        store.record_match(old_id, "s", 10.0, ["x"])
        store.record_match(acted_id, "s", 10.0, ["x"], status="applied")
        store.record_match(recent_id, "s", 10.0, ["x"])
        store.set_hook(old_id, "a hook", "extract")

        store.mark_gone("test", [], when="2020-01-01T09:30:00Z")  # full timestamp
        store.upsert_job(recent)                                 # ...then one is re-seen

        ids = store.closed_before("2021-01-01")
        check("old closed job selected", old_id in ids, str(ids))
        check("acted-on job excluded by default", acted_id not in ids, str(ids))
        check("reopened job not selected", recent_id not in ids, str(ids))

        ids_all = store.closed_before("2021-01-01", include_acted=True)
        check("include_acted adds it", acted_id in ids_all, str(ids_all))

        counts = store.delete_jobs(ids)
        check("job deleted", store.get_job(old_id) is None)
        check(
            "dependent rows removed",
            counts["hooks"] == 1 and counts["matches"] == 1,
            str(counts),
        )
        check(
            "other jobs survive",
            store.get_job(acted_id) is not None and store.get_job(recent_id) is not None,
        )


def test_brief() -> None:
    print("\nCV brief")
    from jobpipe import brief

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")
    job = make_job(
        description=(
            "You will build streaming pipelines with Python, SQL, dbt, Airflow, Kafka "
            "and Flink on AWS. Terraform and Kubernetes experience is expected. "
            "The team owns its platform end to end."
        )
    )
    text = brief.build(job, search, cfg)
    check("has emphasis section", "## What the advert emphasises" in text)
    check("has covered section", "## You already cover" in text)
    check("has gaps section", "## Gaps named in the advert" in text)
    check("lists covered skills", "`Python`" in text and "`dbt`" in text, text[:200])
    check("lists a real gap", "`Flink`" in text)
    check("does not invent gaps for covered skills", "`Terraform`" in text)
    check("warns before claiming gaps", "Only add these to your CV if you genuinely have them" in text)
    check("has a checklist", "- [ ]" in text)


def test_doctor() -> None:
    print("\ndoctor")
    import pathlib
    import tempfile

    from jobpipe import doctor
    from jobpipe.config import Config, Search

    tmp = pathlib.Path(tempfile.mkdtemp())
    cfg = Config(
        path=tmp / "config.yaml",
        raw={},
        searches=[Search(name="s", keywords=["data engineer"], locations=["UK"])],
        sources={"adzuna": {"enabled": True}, "remotive": {"enabled": True}},
        scoring={},
        profile={"name": "Alex Example", "email": "alex@example.com", "skills": ["python"]},
        paths={"out": str(tmp / "out"), "templates": str(tmp / "tpl")},
    )
    results = doctor.run(cfg, None)
    check(
        "flags a placeholder name",
        any(level == doctor.WARN and "profile.name" in msg for level, msg in results),
    )
    check(
        "flags a keyed source without credentials",
        any(level == doctor.FAIL and "adzuna" in msg for level, msg in results),
    )
    check(
        "skips data checks without a store",
        not any("database is empty" in msg for _, msg in results),
    )

    real = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    real_results = doctor.run(real, None)
    failures = [msg for level, msg in real_results if level == doctor.FAIL]
    check("shipped config has no failures", not failures, " | ".join(failures))

    cfg.raw = {"searches": [{"name": "s", "keywords": ["x"], "senority_exclude": ["intern"]}]}
    schema = doctor.schema_checks(cfg)
    check(
        "flags a misspelled search key",
        any(level == doctor.WARN and "senority_exclude" in msg for level, msg in schema),
        str(schema),
    )

    from jobpipe.store import Store as _Store

    stale_db = pathlib.Path(tempfile.mkdtemp()) / "stale.sqlite"
    with _Store(stale_db) as store:
        store.upsert_job(make_job())
        store.set_meta("last_fetch_at", "2020-01-01T00:00:00Z")
        store.conn.execute("UPDATE jobs SET last_seen = '2020-01-01T00:00:00Z'")
        store.conn.commit()
        findings = doctor.data_checks(cfg, store)
        check(
            "warns about a stale fetch",
            any(level == doctor.WARN and "last fetch" in msg for level, msg in findings),
            str(findings),
        )
        check(
            "reports database integrity",
            any("integrity ok" in msg for _, msg in findings),
            str(findings),
        )
        check(
            "warns about a stale source",
            any(level == doctor.WARN and "not returning listings" in msg for level, msg in findings),
            str(findings),
        )


def test_report() -> None:
    print("\nreport by source")
    import pathlib
    import tempfile

    from jobpipe.store import Store

    tmp = pathlib.Path(tempfile.mkdtemp()) / "report.sqlite"
    with Store(tmp) as store:
        a = store.upsert_job(make_job(company="A", title="Data Engineer", source="greenhouse"))
        b = store.upsert_job(make_job(company="B", title="Data Engineer", source="greenhouse"))
        c = store.upsert_job(make_job(company="C", title="Data Engineer", source="remotive"))
        for job_id in (a, b, c):
            store.record_match(job_id, "s", 50.0, ["x"])
        store.set_status(a, "applied", "s")
        store.set_status(b, "replied", "s")
        store.set_status(c, "rejected", "s")

        rows = {row["source"]: row for row in store.funnel_by_source()}
        check("greenhouse counted", int(rows["greenhouse"]["applied"]) == 2, str(dict(rows.get("greenhouse") or {})))
        check("greenhouse reply counted", int(rows["greenhouse"]["replies"]) == 1)
        check(
            "rejection counts as applied, not replied",
            int(rows["remotive"]["applied"]) == 1 and int(rows["remotive"]["replies"]) == 0,
        )
        check("funnel scopes to a search", store.funnel_by_source("s") and not store.funnel_by_source("other"))


def test_similarity() -> None:
    print("\nsimilarity")
    from jobpipe import similarity

    tokens = similarity.tokens("We are building data pipelines with Python and dbt for the team")
    check("stopwords removed", "the" not in tokens and "with" not in tokens, str(tokens))
    check("content words kept", "python" in tokens and "pipelines" in tokens)

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    relevant = {
        "id": 1,
        "title": "Data Engineer",
        "description": "Build data pipelines with Python, dbt and Airflow on Snowflake.",
    }
    irrelevant = {
        "id": 2,
        "title": "Account Executive",
        "description": "Own a quota, run discovery calls and close enterprise deals.",
    }
    corpus = [relevant, irrelevant]
    scores = similarity.scores_for(corpus, cfg, corpus=corpus)
    check("relevant job scores higher", scores[1] > scores[2], str(scores))
    check("scores stay in range", all(0.0 <= v <= 1.0 for v in scores.values()))
    again = similarity.scores_for(corpus, cfg, corpus=corpus)
    check("deterministic", scores == again)

    search = cfg.search("uk-data-engineering")
    job = make_job(description="Build data pipelines with Python, dbt and Airflow on Snowflake.")
    low, _ = scoring.score_job(job, search, "sponsors", cfg, similarity=0.0)
    high, reasons = scoring.score_job(job, search, "sponsors", cfg, similarity=0.15)
    check("similarity raises the score", high > low, "%s vs %s" % (low, high))
    check(
        "similarity appears in reasons",
        any("profile similarity" in reason for reason in reasons),
        str(reasons),
    )


def test_close_guard() -> None:
    print("\nclosure guard")
    import pathlib
    import tempfile

    from jobpipe import cli
    from jobpipe.store import Store

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    tmp = pathlib.Path(tempfile.mkdtemp()) / "guard.sqlite"
    with Store(tmp) as store:
        for index in range(20):
            store.upsert_job(make_job(company="Company %d" % index, source="test"))
        check("20 listings known", store.active_count("test") == 20)

        short = [make_job(company="Company %d" % index, source="test") for index in range(3)]
        closed = cli._mark_closed_with_guard(store, cfg, "test", short)
        check(
            "suspiciously short response closes nothing",
            closed == 0 and store.closed_count() == 0,
            "%d closed" % store.closed_count(),
        )

        healthy = [make_job(company="Company %d" % index, source="test") for index in range(15)]
        closed = cli._mark_closed_with_guard(store, cfg, "test", healthy)
        check("healthy response closes the missing five", closed == 5, str(closed))


def test_salary_extraction() -> None:
    print("\nsalary extraction")
    from jobpipe import salary

    check(
        "range with symbol",
        salary.extract("Salary: £70,000 - £85,000 per annum.") == "£70,000 - £85,000",
        str(salary.extract("Salary: £70,000 - £85,000 per annum.")),
    )
    check("k suffixes", salary.extract("We pay £70k-£85k.") == "£70,000 - £85,000")
    check("dollar range", salary.extract("The band is $120,000 – $150,000.") == "$120,000 - $150,000")
    check("single figure", salary.extract("Up to £90,000.") == "£90,000")
    check("bare k range", salary.extract("70k-85k depending on level") == "70,000 - 85,000")
    check("rejects day rates", salary.extract("Day rate £500 per day, outside IR35.") is None)
    check("rejects years and counts", salary.extract("3 years of SQL, 2020-2023, 5000 users") is None)
    check("rejects plain numbers", salary.extract("We have 25 people.") is None)

    band = salary.extract("£70,000 - £85,000")
    check(
        "filter can parse the extracted band",
        filters.parse_salary(band or "") == (70000.0, 85000.0),
        str(filters.parse_salary(band or "")),
    )


def test_salary_currency() -> None:
    print("\nsalary currency")
    from dataclasses import replace

    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = replace(cfg.search("uk-data-engineering"), salary_min=60000)

    ok, reasons = filters.evaluate(
        make_job(salary="€60,000 - €70,000"), search, "sponsors", cfg
    )
    check("euro band under a GBP floor is dropped", not ok, str(reasons))

    ok, _ = filters.evaluate(make_job(salary="£65,000 - £75,000"), search, "sponsors", cfg)
    check("GBP band above the floor is kept", ok)

    ok, _ = filters.evaluate(
        make_job(salary="$120,000 - $150,000"), search, "sponsors", cfg
    )
    check("USD band converts and passes", ok)

    ok, _ = filters.evaluate(make_job(salary=""), search, "sponsors", cfg)
    check("unstated salary never fails the floor", ok)


def test_sponsors() -> None:
    print("\nsponsor register")
    import pathlib
    import tempfile

    from jobpipe import sponsors
    from jobpipe.store import Store

    check("strips legal suffixes", sponsors.normalise("Acme Data Ltd.") == "acme data")
    check(
        "strips punctuation and UK",
        sponsors.normalise("ACME-DATA (UK) Limited") == "acme data",
        sponsors.normalise("ACME-DATA (UK) Limited"),
    )

    tmp = pathlib.Path(tempfile.mkdtemp())
    csv_path = tmp / "register.csv"
    csv_path.write_text(
        "Organisation Name,Town/City,Route\n"
        "Acme Data Ltd,London,Skilled Worker\n"
        "Globex PLC,Leeds,Skilled Worker\n",
        encoding="utf-8",
    )
    entries = sponsors.parse_register(csv_path)
    check("parses register rows", len(entries) == 2, str(entries))

    with Store(tmp / "sponsors.sqlite") as store:
        check("no register before import", store.sponsor_status("Acme Data") == "no register")
        loaded = store.load_sponsors(entries)
        check("loads register", loaded == 2, str(loaded))
        check(
            "matches despite a different suffix",
            store.sponsor_status("Acme Data Limited") == "licensed",
        )
        check("unlisted company is not found", store.sponsor_status("Initech") == "not found")


def test_deadlines() -> None:
    print("\ndeadline extraction")
    from datetime import date

    from jobpipe import deadline

    today = date(2026, 11, 29)
    check(
        "long date after a cue",
        deadline.extract("Closing date: 15 January 2027.", today) == "2027-01-15",
        str(deadline.extract("Closing date: 15 January 2027.", today)),
    )
    check("numeric UK date", deadline.extract("Please apply by 31/12/2026.", today) == "2026-12-31")
    check("ISO date", deadline.extract("Applications close on 2026-12-20.", today) == "2026-12-20")
    check("month-first date", deadline.extract("Deadline: January 5, 2027", today) == "2027-01-05")
    check(
        "day and month assume the next occurrence",
        deadline.extract("Applications close 3 February.", today) == "2027-02-03",
        str(deadline.extract("Applications close 3 February.", today)),
    )
    check(
        "bare dates are ignored",
        deadline.extract("Founded in 2019, with offices in London and Berlin.", today) is None,
    )
    check("past dates are ignored", deadline.extract("Closing date: 1 January 2020.", today) is None)


def test_workday_dates() -> None:
    print("\nworkday posting dates")
    from datetime import date, timedelta

    from jobpipe.sources import _workday_posted

    today = date.today()
    check("today", _workday_posted("Posted Today") == today.isoformat())
    check(
        "yesterday",
        _workday_posted("Posted Yesterday") == (today - timedelta(days=1)).isoformat(),
    )
    check(
        "days ago",
        _workday_posted("Posted 4 Days Ago") == (today - timedelta(days=4)).isoformat(),
        _workday_posted("Posted 4 Days Ago"),
    )
    check(
        "30+ days ago",
        _workday_posted("Posted 30+ Days Ago") == (today - timedelta(days=30)).isoformat(),
    )
    check("unparseable", _workday_posted("") == "")


def test_location_priority() -> None:
    print("\nlocation priority")
    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")
    check(
        "priority configured",
        search.location_priority == ["London", "Manchester", "Canary Wharf"],
        str(search.location_priority),
    )

    london = make_job(location="London, United Kingdom")
    manchester = make_job(location="Manchester")
    leeds = make_job(location="Leeds, United Kingdom")

    london_score, _ = scoring.location_component(london, search)
    manchester_score, _ = scoring.location_component(manchester, search)
    leeds_score, _ = scoring.location_component(leeds, search)

    check("london is preferred", london_score == 1.0, str(london_score))
    check("manchester is preferred", manchester_score == 1.0, str(manchester_score))
    check("other city accepted but lower", leeds_score < london_score, str(leeds_score))

    for city, job in (("london", london), ("leeds", leeds)):
        ok, _ = filters.evaluate(job, search, "sponsors", cfg)
        check("%s still passes the filter" % city, ok)


def test_workday_discovery() -> None:
    print("\nworkday discovery")
    from jobpipe.sources import extract_workday_refs

    html = (
        '<a href="https://pwc.wd3.myworkdayjobs.com/en-US/CRM_Experienced_Careers_Site/job/London/x_1">x</a>'
        '<a href="https://gsk.wd5.myworkdayjobs.com/GSKCareers/job/y_2">y</a>'
    )
    refs = extract_workday_refs(html)
    check("extracts both references", len(refs) == 2, str(refs))
    check(
        "reads tenant, wd and site",
        any(
            r["tenant"] == "pwc"
            and r["wd"] == "wd3"
            and r["site"] == "CRM_Experienced_Careers_Site"
            for r in refs
        ),
        str(refs),
    )
    check("handles a non-wd3 tenant", any(r["tenant"] == "gsk" and r["wd"] == "wd5" for r in refs))
    check("deduplicates", len(extract_workday_refs(html + html)) == 2)
    check("ignores pages without Workday links", extract_workday_refs("<p>no jobs</p>") == [])


def test_workday_parts() -> None:
    print("\nworkday url parsing")
    from jobpipe.sources import workday_parts

    companies = [
        {"tenant": "pwc", "wd": "wd3", "site": "CRM_Experienced_Careers_Site"},
        {"tenant": "gsk", "wd": "wd5", "site": "GSKCareers"},
    ]
    pwc = workday_parts(
        "https://pwc.wd3.myworkdayjobs.com/CRM_Experienced_Careers_Site/job/London/x_1",
        companies,
    )
    check("parses pwc path", bool(pwc) and pwc["path"] == "/job/London/x_1", str(pwc))
    check("keeps the site", bool(pwc) and pwc["site"] == "CRM_Experienced_Careers_Site")

    gsk = workday_parts(
        "https://gsk.wd5.myworkdayjobs.com/GSKCareers/job/Korea/x_2", companies
    )
    check("handles wd5", bool(gsk) and gsk["wd"] == "wd5", str(gsk))

    check(
        "rejects an unknown host",
        workday_parts("https://evil.example.com/job/1", companies) is None,
    )
    check(
        "rejects a mismatched site",
        workday_parts("https://pwc.wd3.myworkdayjobs.com/OtherSite/job/x", companies) is None,
    )


def test_sponsor_scoring() -> None:
    print("\nsponsor scoring")
    cfg = load_config(os.path.join(os.path.dirname(__file__), "fixtures", "config.test.yaml"))
    search = cfg.search("uk-data-engineering")
    job = make_job(title="Senior Data Engineer", location="London")

    licensed, reasons = scoring.score_job(job, search, "sponsors", cfg, sponsor=True)
    unknown, _ = scoring.score_job(job, search, "sponsors", cfg, sponsor=None)
    unlisted, _ = scoring.score_job(job, search, "sponsors", cfg, sponsor=False)

    check("licensed beats unknown", licensed > unknown, "%s vs %s" % (licensed, unknown))
    check("unknown beats unlisted", unknown > unlisted, "%s vs %s" % (unknown, unlisted))
    check("reason mentions the register", any("licensed sponsor" in r for r in reasons), str(reasons))
    check("weight is configured", float(cfg.scoring["weights"]["sponsor"]) > 0)


if __name__ == "__main__":
    test_visa()
    test_salary()
    test_salary_extraction()
    test_salary_currency()
    test_sponsors()
    test_deadlines()
    test_workday_dates()
    test_workday_discovery()
    test_workday_parts()
    test_location_priority()
    test_sponsor_scoring()
    test_filters()
    test_scoring()
    test_config()
    test_tracking()
    test_resume()
    test_hooks()
    test_assist()
    test_closed()
    test_prune()
    test_brief()
    test_doctor()
    test_report()
    test_similarity()
    test_close_guard()
    print("\n%d failure(s)" % len(FAILS))
    sys.exit(1 if FAILS else 0)
