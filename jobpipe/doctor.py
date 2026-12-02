"""Health checks for a jobpipe installation.

Everything here is something that has actually gone wrong at least once:
placeholder profile details, a keyed source enabled without credentials, a
board with no companies, descriptions arriving as stubs, hooks never generated,
or stale visa classifications after a pattern edit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple

from . import visa
from .config import Config
from .resume import ResumeError, _term_present, read_text
from .store import Store

OK = "ok"
INFO = "info"
WARN = "warn"
FAIL = "fail"

_PLACEHOLDER_NAMES = {"alex example", "your name", "your name here", "jane doe", "john doe"}
_PLACEHOLDER_EMAILS = {"alex@example.com", "you@example.com", "you@email.com", "name@example.com"}
_PLACEHOLDER_AGENT = ("replace-with-your-email", "you@example.com")

_BOARD_SOURCES = ("greenhouse", "lever", "workable", "smartrecruiters", "workday")

#: Sources where descriptions are deliberately capped, so a high share of
#: postings without text is expected rather than a fault.
_DETAIL_CAPPED_SOURCES = {"workday"}
_CREDENTIALS = {
    "adzuna": ("app_id", "app_key"),
    "jooble": ("api_key",),
    "usajobs": ("api_key", "email"),
}

#: Keys the loader actually reads. Anything else is silently ignored, which is
#: how a typo like `senority_exclude` turns into a search that quietly does the
#: wrong thing.
KNOWN_TOP_LEVEL = {
    "http",
    "paths",
    "profile",
    "visa",
    "fetch",
    "tracking",
    "salary",
    "defaults",
    "searches",
    "scoring",
    "hooks",
    "sources",
    "vocabulary",
    "matching",
}
KNOWN_SEARCH_KEYS = {
    "name",
    "enabled",
    "keywords",
    "locations",
    "location_priority",
    "location_exclude",
    "remote",
    "salary_min",
    "seniority_include",
    "seniority_exclude",
    "exclude_companies",
    "exclude_title_keywords",
    "title_filter",
    "sources",
    "visa",
    "min_score",
    "max_results",
    "extra_exclusions",
}


def schema_checks(cfg: Config) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    unknown_top = sorted(set(cfg.raw) - KNOWN_TOP_LEVEL)
    if unknown_top:
        out.append(
            (
                WARN,
                "unknown top-level config key(s) ignored: %s" % ", ".join(unknown_top),
            )
        )

    defaults = cfg.raw.get("defaults") or {}
    unknown_defaults = sorted(set(defaults) - KNOWN_SEARCH_KEYS)
    if unknown_defaults:
        out.append(
            (WARN, "unknown key(s) in defaults ignored: %s" % ", ".join(unknown_defaults))
        )

    for block in cfg.raw.get("searches") or []:
        if not isinstance(block, dict):
            continue
        unknown = sorted(set(block) - KNOWN_SEARCH_KEYS)
        if unknown:
            out.append(
                (
                    WARN,
                    "search %r has unknown key(s) ignored: %s"
                    % (block.get("name"), ", ".join(unknown)),
                )
            )
    if not any(level == WARN for level, _ in out):
        out.append((OK, "config keys are all recognised"))
    return out


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def profile_checks(cfg: Config) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    profile = cfg.profile or {}
    name = str(profile.get("name") or "").strip()
    email = str(profile.get("email") or "").strip()

    if not name:
        out.append((FAIL, "profile.name is empty - generated letters would be unsigned"))
    elif name.lower() in _PLACEHOLDER_NAMES:
        out.append((WARN, "profile.name still looks like the example (%r)" % name))
    else:
        out.append((OK, "profile.name is set"))

    if not email:
        out.append((WARN, "profile.email is empty"))
    elif email.lower() in _PLACEHOLDER_EMAILS:
        out.append((WARN, "profile.email still looks like the example (%r)" % email))
    else:
        out.append((OK, "profile.email is set"))

    agent = str((cfg.raw.get("http") or {}).get("user_agent") or "")
    if any(marker in agent.lower() for marker in _PLACEHOLDER_AGENT):
        if email and email.lower() not in _PLACEHOLDER_EMAILS:
            out.append((INFO, "http.user_agent has the example e-mail; your profile e-mail is used instead"))
        else:
            out.append((WARN, "http.user_agent still has the example e-mail; set profile.email or edit it"))

    resume_path = str(profile.get("resume") or "").strip()
    if resume_path:
        path = cfg.resolve(resume_path)
        try:
            text = read_text(path)
            out.append(
                (OK, "resume parses (%s, %d characters)" % (path.name, len(text)))
            )
            # Anything listed in profile.skills is written into cover letters and
            # CV briefs as experience you have. If the resume never mentions it,
            # that is a claim nobody can back up.
            lowered = text.lower()
            unbacked = [
                str(sk) for sk in (profile.get("skills") or [])
                if str(sk).strip() and not _term_present(lowered, str(sk).strip())
            ]
            if unbacked:
                out.append(
                    (
                        WARN,
                        "profile.skills not found in your resume (letters will claim them): %s"
                        % ", ".join(unbacked[:12]),
                    )
                )
        except ResumeError as exc:
            out.append((FAIL, "profile.resume: %s" % exc))
    skills = profile.get("skills") or []
    if not skills and not resume_path:
        out.append(
            (WARN, "no profile.skills and no profile.resume - matching will be title-only")
        )
    return out


def search_checks(cfg: Config) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if not cfg.searches:
        out.append((FAIL, "no searches configured"))
        return out
    # An explicitly empty `locations: []` is a deliberate "anywhere" search.
    explicit = {
        block.get("name"): block
        for block in (cfg.raw.get("searches") or [])
        if isinstance(block, dict)
    }
    for search in cfg.searches:
        if not search.keywords:
            out.append((WARN, "search %r has no keywords - only board sources will work" % search.name))
        block = explicit.get(search.name) or {}
        if not search.locations and "locations" not in block:
            out.append((WARN, "search %r has no locations - every country will match" % search.name))
        if search.min_score < 0 or search.min_score > 100:
            out.append((FAIL, "search %r: min_score must be 0..100" % search.name))
        if search.visa.needs_sponsorship and not search.visa.allow_unknown:
            out.append(
                (
                    INFO,
                    "search %r: sponsorship unknown is rejected, which is strict" % search.name,
                )
            )
    if not any(item[0] == FAIL for item in out):
        active = len(cfg.active_searches)
        if active == 0:
            out.append((FAIL, "all %d search(es) are switched off (enabled: false)" % len(cfg.searches)))
        else:
            parked = len(cfg.searches) - active
            note = " (%d parked)" % parked if parked else ""
            out.append((OK, "%d search(es) active%s" % (active, note)))
    return out


def source_checks(cfg: Config) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    enabled = cfg.enabled_sources()
    if not enabled:
        out.append((FAIL, "no sources are enabled - fetch would do nothing"))
        return out
    out.append((OK, "%d source(s) enabled: %s" % (len(enabled), ", ".join(enabled))))

    for name in enabled:
        block = cfg.sources.get(name) or {}
        for key in _CREDENTIALS.get(name, ()):
            if not str(block.get(key) or "").strip():
                out.append((FAIL, "%s is enabled but %s is empty (set the env var)" % (name, key)))
        if name in _BOARD_SOURCES:
            companies = block.get("companies") or []
            if not companies:
                out.append((WARN, "%s is enabled with an empty companies list" % name))
    return out


def path_checks(cfg: Config) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    template = cfg.templates_dir / "cover_letter.md"
    if template.exists():
        out.append((OK, "cover letter template found"))
    else:
        out.append((WARN, "no templates/cover_letter.md - using the built-in letter"))
    try:
        cfg.out_dir.mkdir(parents=True, exist_ok=True)
        probe = cfg.out_dir / ".jobpipe-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        out.append((OK, "output directory is writable"))
    except OSError as exc:
        out.append((FAIL, "output directory is not writable: %s" % exc))
    return out


def _last_fetch_days(value: str) -> Optional[float]:
    try:
        then = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return (datetime.now(timezone.utc) - then).total_seconds() / 86400.0


def data_checks(cfg: Config, store: Store) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    total = store.job_count()
    if total == 0:
        out.append((INFO, "database is empty - run `python -m jobpipe fetch`"))
        return out

    row = store.conn.execute("PRAGMA integrity_check").fetchone()
    if row is not None and str(row[0]).lower() != "ok":
        out.append((FAIL, "database integrity check failed: %s" % row[0]))
    else:
        out.append((OK, "database integrity ok"))

    closed = store.closed_count()
    out.append((OK, "%d job(s) stored, %d no longer listed" % (total, closed)))

    last = store.get_meta("last_fetch_at")
    if last:
        age = _last_fetch_days(last)
        if age is None:
            out.append((INFO, "last fetch timestamp unreadable: %s" % last))
        elif age >= 2:
            out.append(
                (
                    WARN,
                    "last fetch was %d day(s) ago - run `python -m jobpipe fetch`" % int(age),
                )
            )
        else:
            out.append((OK, "last fetch was %.1f day(s) ago" % age))
    else:
        out.append((INFO, "no fetch timestamp recorded yet (older database)"))

    # A single broken source is invisible in the global timestamp above.
    stale = []
    for row in store.conn.execute(
        "SELECT source, COUNT(*) AS n, MAX(last_seen) AS newest FROM jobs GROUP BY source"
    ):
        age = _last_fetch_days(row["newest"] or "")
        if age is not None and age >= 7:
            stale.append("%s (%dd)" % (row["source"], int(age)))
    if stale:
        out.append((WARN, "source(s) not returning listings recently: %s" % ", ".join(stale)))

    thin = []
    capped = []
    for row in store.conn.execute(
        """SELECT source, COUNT(*) AS n,
                  SUM(CASE WHEN length(description) < 200 THEN 1 ELSE 0 END) AS thin
           FROM jobs GROUP BY source"""
    ):
        if not row["n"] or row["thin"] / row["n"] <= 0.2:
            continue
        entry = "%s %d/%d" % (row["source"], row["thin"], row["n"])
        if row["source"] in _DETAIL_CAPPED_SOURCES:
            capped.append(entry)
        else:
            thin.append(entry)
    if thin:
        out.append(
            (
                WARN,
                "stub descriptions (>20%% under 200 chars): %s" % ", ".join(thin),
            )
        )
    if capped:
        out.append(
            (
                INFO,
                "%s postings without descriptions (detail_cap): %s - scored on title"
                % ("some", ", ".join(capped)),
            )
        )
    if not thin and not capped:
        out.append((OK, "description text looks complete"))

    paid = store.conn.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE trim(salary) != ''"
    ).fetchone()["n"]
    out.append(
        (
            INFO,
            "salary stated for %d of %d listing(s) (%.0f%%) - most boards do not publish it"
            % (paid, total, 100.0 * paid / total),
        )
    )

    register = store.sponsor_count()
    if register:
        out.append((OK, "sponsor register loaded (%d organisations)" % register))
        from .store import SPONSOR_NORM_VERSION

        if store.get_meta("sponsor_norm_version") != SPONSOR_NORM_VERSION:
            out.append(
                (
                    WARN,
                    "sponsor register was imported under older name-matching rules; "
                    "re-run `python -m jobpipe import-sponsors <csv>`",
                )
            )
    else:
        out.append(
            (
                INFO,
                "no sponsor register imported - `import-sponsors` verifies employers",
            )
        )

    dated = store.conn.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE deadline IS NOT NULL AND deadline != ''"
    ).fetchone()["n"]
    out.append(
        (
            INFO,
            "closing date stated for %d of %d listing(s) (%.0f%%) - most adverts omit it"
            % (dated, total, 100.0 * dated / total),
        )
    )

    extras_block = cfg.raw.get("visa") or {}
    extras = (
        [str(x) for x in extras_block.get("extra_positive") or []],
        [str(x) for x in extras_block.get("extra_negative") or []],
    )
    version = visa.pattern_version(*extras)
    if store.get_meta("classifier_version") != version:
        out.append((INFO, "visa patterns changed - the next rank run will re-classify"))

    matched = store.conn.execute("SELECT COUNT(*) AS n FROM matches").fetchone()["n"]
    if matched:
        no_hook = store.conn.execute(
            """SELECT COUNT(*) AS n FROM matches m
               LEFT JOIN hooks h ON h.job_id = m.job_id
               WHERE h.job_id IS NULL"""
        ).fetchone()["n"]
        if no_hook:
            out.append(
                (INFO, "%d matched job(s) have no hook yet - run `python -m jobpipe hooks`" % no_hook)
            )
        else:
            out.append((OK, "every matched job has a hook"))

        due = store.followups()
        if due:
            out.append((INFO, "%d application(s) due for follow-up" % len(due)))
    return out


def run(cfg: Config, store: Optional[Store] = None) -> List[Tuple[str, str]]:
    results: List[Tuple[str, str]] = []
    results.extend(schema_checks(cfg))
    results.extend(profile_checks(cfg))
    results.extend(search_checks(cfg))
    results.extend(source_checks(cfg))
    results.extend(path_checks(cfg))
    if store is not None:
        results.extend(data_checks(cfg, store))
    return results
