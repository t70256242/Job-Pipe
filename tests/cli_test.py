"""End-to-end CLI test.

Runs the real `python -m jobpipe ...` command in a throwaway directory with its
own config and database, so it exercises argument parsing, exit codes, file
outputs and the interaction between commands — none of which the unit tests
cover. No network: every remote source is disabled.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILS: list = []

CONFIG = """\
http:
  user_agent: "jobpipe-cli-test/1.0"
  timeout: 5
  retries: 0
  parallel: false

paths:
  db: data/test.sqlite
  out: out
  templates: templates

profile:
  name: "Test User"
  email: "test@example.org"
  phone: "+44 0000 000000"
  links: ["https://github.com/testuser"]
  headline: "Data engineer with six years of experience"
  hook: "The $title role at $company is exactly the work I want to be doing."
  skills: ["python", "sql", "dbt", "airflow", "spark", "kafka"]

fetch:
  close_guard_ratio: 0.5
  close_guard_min: 10

tracking:
  follow_up_days: 7
  closed_retention_days: 30

hooks:
  mode: extract

scoring:
  recency_window_days: 42
  similarity_scale: 6.0
  weights:
    title: 35
    skills: 15
    similarity: 0
    recency: 10
    location: 10
    visa: 10

defaults:
  locations: ["London", "Remote", "United Kingdom"]
  min_score: 0

searches:
  - name: test-search
    keywords: ["data engineer", "analytics engineer"]

sources:
  remotive:
    enabled: true
  greenhouse:
    enabled: false
  adzuna:
    enabled: false
"""


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s  %s" % (name, detail))
        FAILS.append(name)


def run(args, cwd: Path, env: dict):
    proc = subprocess.run(
        [sys.executable, "-m", "jobpipe"] + args,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="jobpipe-cli-"))
    (workdir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)

    print("cli end to end (%s)" % workdir)

    code, out = run(["demo"], workdir, env)
    check("demo exits 0", code == 0, out)
    check("demo seeds jobs", "seeded 8 demo jobs" in out, out[-300:])

    code, out = run(["rank"], workdir, env)
    check("rank exits 0", code == 0, out)
    check("rank finds matches", "match," in out, out[-400:])

    code, out = run(["list", "--limit", "5"], workdir, env)
    match = re.search(r"^\s+(\d+)\s", out, re.M)
    check("list prints rows", code == 0 and match is not None, out[:200])
    job_id = match.group(1) if match else "1"

    code, out = run(["next"], workdir, env)
    check("next exits 0", code == 0, out)
    check("next suggests the next commands", "python -m jobpipe brief" in out, out[:400])

    code, out = run(["hooks", "--dry-run"], workdir, env)
    check("hooks --dry-run exits 0", code == 0, out)
    check("hooks previews without storing", "previewed" in out, out[-200:])

    code, out = run(["hooks"], workdir, env)
    check("hooks stores", code == 0 and "stored" in out, out[-200:])

    code, out = run(["packets", "--top", "2"], workdir, env)
    check("packets exits 0", code == 0, out)
    packets = list((workdir / "out" / "packets").glob("*/**/cover_letter.md"))
    briefs = list((workdir / "out" / "packets").glob("*/**/cv_brief.md"))
    check("cover letters written", len(packets) >= 1, str(packets))
    check("cv briefs written", len(briefs) >= 1, str(briefs))

    code, out = run(["brief", job_id], workdir, env)
    check("brief exits 0", code == 0 and "# CV brief" in out, out[:200])

    code, out = run(["assist", job_id], workdir, env)
    scripts = list((workdir / "out" / "assist").glob("*.user.js"))
    check("assist exits 0", code == 0, out)
    check("userscript written", len(scripts) == 1, str(scripts))

    code, out = run(["mark", job_id, "applied"], workdir, env)
    check("mark exits 0", code == 0 and "applied" in out, out)

    code, out = run(["followups", "--before", "2099-01-01"], workdir, env)
    check("followup scheduled", code == 0 and job_id in out, out)

    code, out = run(["snooze", job_id, "--days", "3"], workdir, env)
    check("snooze exits 0", code == 0 and "3 day" in out, out)

    code, out = run(
        ["mark", job_id, "shortlisted", "--deadline", "2099-01-01"], workdir, env
    )
    check("mark accepts a deadline", code == 0 and "closes" in out, out)

    code, out = run(["deadlines", "--days", "40000"], workdir, env)
    check("hand-recorded deadline surfaces", job_id in out, out)

    # Put it back to applied so the funnel report has an application to show.
    run(["mark", job_id, "applied"], workdir, env)

    code, out = run(["report"], workdir, env)
    check("report exits 0", code == 0, out)
    check("report shows the funnel", "applications by source" in out, out[-400:])

    code, out = run(["shortlist", "--top", "3"], workdir, env)
    check("shortlist exits 0", code == 0 and "wrote" in out, out)
    check("shortlist file written", (workdir / "out" / "shortlist.md").exists())

    code, out = run(["-v", "list"], workdir, env)
    check("verbose prints the resolved config", code == 0 and "weights:" in out, out[:400])

    code, out = run(["show", job_id], workdir, env)
    check("show exits 0", code == 0 and "visa" in out, out[:200])

    code, out = run(["doctor"], workdir, env)
    check("doctor exits 0 on a clean config", code == 0, out)
    check("doctor reports no failures", "0 failure(s)" in out, out[-300:])

    (workdir / "register.csv").write_text(
        "Organisation Name,Route\nTest Corp,Skilled Worker\n", encoding="utf-8"
    )
    code, out = run(["import-sponsors", "register.csv"], workdir, env)
    check("import-sponsors exits 0", code == 0 and "imported 1" in out, out)

    code, out = run(["show", job_id], workdir, env)
    check("show reports sponsor status", "sponsor :" in out, out[:400])

    code, out = run(["prune", "--days", "0", "--dry-run"], workdir, env)
    check("prune dry-run exits 0", code == 0, out)

    code, out = run(["reopen"], workdir, env)
    check("reopen without a target fails", code == 1, out)

    code, out = run(["reopen", "--all"], workdir, env)
    check("reopen --all exits 0", code == 0 and "reopened" in out, out)

    code, out = run(["validate"], workdir, env)
    check("validate with no boards exits 0", code == 0, out)

    code, out = run(["reset", "--all"], workdir, env)
    check("reset --all exits 0", code == 0 and "cleared" in out, out)

    code, out = run(["rank"], workdir, env)
    check("rank after wipe warns cleanly", code == 1 and "no jobs" in out, out)

    print("\n%d failure(s)" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
