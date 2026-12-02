from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import (
    assist,
    brief,
    deadline,
    doctor,
    filters,
    hooks,
    packets,
    resume,
    salary,
    scoring,
    similarity,
    sources,
    sponsors,
    visa,
)
from .config import Config, ConfigError, Search, init_config, load_config
from .store import STATUSES, Store, utcnow

VISA_SHORT = {
    "sponsors": "YES",
    "no_sponsorship": "no",
    "mixed": "mix",
    "unknown": "?",
}

FUNNEL = ["new", "shortlisted", "packet_ready", "applied", "replied", "interview", "offer"]


def _cut(text: Any, width: int) -> str:
    value = str(text or "").strip()
    return value if len(value) <= width else value[: width - 3] + "..."


def _drop_key(reason: Any) -> str:
    """Collapse verbose drop reasons into stable buckets for the summary."""
    text = str(reason or "")
    if text.startswith("location ") or text.startswith("excluded location"):
        return "location out of range"
    if text.startswith("title unrelated"):
        return "title unrelated to keywords"
    if text.startswith("seniority not in"):
        return "seniority mismatch"
    if text.startswith("seniority excluded"):
        return "seniority excluded"
    if text.startswith("salary ceiling"):
        return "salary below minimum"
    if text.startswith("employer states no visa"):
        return "no visa sponsorship"
    if text.startswith("sponsorship status"):
        return "sponsorship unknown"
    if text.startswith("not a remote"):
        return "not remote"
    if text.startswith("remote role excluded"):
        return "remote excluded"
    if text.startswith("excluded company"):
        return "excluded company"
    if text.startswith("matched exclusion pattern"):
        return "matched exclusion pattern"
    return text


def _age_text(timestamp: Any) -> str:
    try:
        then = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return str(timestamp)
    seconds = (datetime.now(timezone.utc) - then).total_seconds()
    if seconds < 3600:
        return "%dm ago" % max(1, int(seconds // 60))
    if seconds < 86400:
        return "%dh ago" % int(seconds // 3600)
    return "%dd ago" % int(seconds // 86400)


def _targets(cfg: Config, name: Optional[str]) -> List[Search]:
    """Named search (even if parked), else every search that is switched on."""
    if name:
        return [cfg.search(name)]
    active = list(cfg.active_searches)
    if not active:
        raise ConfigError(
            "every search has `enabled: false`; switch one on in config.yaml "
            "or name one with --search"
        )
    return active


def _visa_extras(cfg: Config) -> tuple:
    block = cfg.raw.get("visa") or {}
    return (
        [str(x) for x in block.get("extra_positive") or []],
        [str(x) for x in block.get("extra_negative") or []],
    )


# --------------------------------------------------------------------------
def _follow_up_days(cfg: Config) -> int:
    block = cfg.raw.get("tracking") or {}
    try:
        return int(block.get("follow_up_days", 7))
    except (TypeError, ValueError):
        return 7


def cmd_fetch(args: argparse.Namespace, cfg: Config) -> int:
    extras = _visa_extras(cfg)
    cache: Dict[str, List[Any]] = {}
    with Store(cfg.db_path) as store:
        before = store.job_count()
        for search in _targets(cfg, args.search):
            print("search: %s  (keywords: %s)" % (search.name, ", ".join(search.keywords) or "none"))
            for name, jobs, error in sources.fetch_all(cfg, search, only=args.source, cache=cache):
                # "partial:" means some of the source failed but usable rows came
                # back: keep them, say so, and never infer closures from them.
                partial = bool(error) and bool(jobs)
                if error:
                    print("  ! %-16s %s" % (name, error))
                    if not jobs:
                        continue
                before_here = store.job_count()
                for job in jobs:
                    label, hits = visa.classify(job.description, *extras)
                    if not job.salary and job.description:
                        job.salary = salary.extract(job.description) or ""
                    job_id = store.upsert_job(job, label, [h.get("match", "") for h in hits])
                    if job.description:
                        closes = deadline.extract(job.description)
                        if closes:
                            store.set_deadline(job_id, closes)
                store.conn.commit()
                line = "  %-17s %4d listings, %4d new" % (
                    name,
                    len(jobs),
                    store.job_count() - before_here,
                )
                if jobs and not partial and sources.is_full_feed(name, cfg):
                    closed = _mark_closed_with_guard(store, cfg, name, jobs)
                    if closed:
                        line += ", %d no longer listed" % closed
                print(line)
        after = store.job_count()
        store.set_meta("last_fetch_at", utcnow())
        print("stored: %d total (+%d this run)" % (after, after - before))
    return 0


def _mark_closed_with_guard(store: Store, cfg: Config, source: str, jobs: List[Any]) -> int:
    """Flag vanished jobs unless the source suddenly looks half-empty.

    A board that breaks and returns a fraction of its listings must not close
    the database; that would silently delete every opportunity it missed.
    """
    block = cfg.raw.get("fetch") or {}
    try:
        ratio = float(block.get("close_guard_ratio", 0.5))
        minimum = int(block.get("close_guard_min", 10))
    except (TypeError, ValueError):
        ratio, minimum = 0.5, 10

    previous = store.active_count(source)
    if previous >= minimum and len(jobs) < previous * ratio:
        print(
            "  ! %-16s received %d of %d known listings; skipping closure marking"
            % (source, len(jobs), previous)
        )
        return 0
    return store.mark_gone(source, [job.fingerprint for job in jobs])


def cmd_rank(args: argparse.Namespace, cfg: Config) -> int:
    floor = float(args.min_score or 0.0)
    with Store(cfg.db_path) as store:
        if store.job_count() == 0:
            print("no jobs in the database yet - run: python -m jobpipe fetch", file=sys.stderr)
            return 1
        rows = [dict(r) for r in store.all_jobs()]
        print("scoring %d stored jobs" % len(rows))

        # Re-derive classifications only when the pattern set has changed,
        # otherwise this would cost a full pass over every description on
        # every run.
        extras = _visa_extras(cfg)
        version = visa.pattern_version(*extras)
        if store.get_meta("classifier_version") != version:
            relabelled = 0
            for row in rows:
                label, hits = visa.classify(row["description"], *extras)
                if label != row["visa_label"]:
                    store.set_visa(row["id"], label, [h.get("match", "") for h in hits])
                    relabelled += 1
                row["visa_label"] = label
            store.conn.commit()
            store.set_meta("classifier_version", version)
            print("re-classified %d listing(s) with current patterns" % relabelled)

        # Filter first, score second: TF-IDF is only worth computing for the
        # few hundred rows that survive the hard filters.
        job_objects = {row["id"]: packets.job_from_row(row) for row in rows}
        plans: List[Any] = []
        candidates = set()
        for search in _targets(cfg, args.search):
            drops: Counter = Counter()
            passed: List[Any] = []
            for row in rows:
                job = job_objects[row["id"]]
                ok, reasons = filters.evaluate(job, search, row["visa_label"], cfg)
                if not ok:
                    drops[_drop_key(reasons[0])] += 1
                    continue
                passed.append((row, reasons))
                candidates.add(row["id"])
            plans.append((search, passed, drops))

        weights = cfg.scoring.get("weights") or {}
        sponsor_weight = float(weights.get("sponsor", 0) or 0)
        sponsor_keys = store.sponsor_keys() if sponsor_weight > 0 else set()
        sponsor_map: Dict[int, Optional[bool]] = {}
        if sponsor_weight > 0 and sponsor_keys:
            from .sponsors import normalise

            for row in rows:
                sponsor_map[row["id"]] = normalise(row["company"]) in sponsor_keys
        elif sponsor_weight > 0:
            # No register imported: the signal is unavailable, not negative.
            sponsor_map = {row["id"]: None for row in rows}
        # One-off backfill: adverts that state pay in the description text.
        if store.get_meta("salary_backfill") != "1":
            filled = 0
            for row in rows:
                if row["salary"]:
                    continue
                found = salary.extract(row["description"])
                if found:
                    row["salary"] = found
                    store.set_salary(row["id"], found)
                    filled += 1
            store.conn.commit()
            store.set_meta("salary_backfill", "1")
            if filled:
                print("extracted a salary band for %d listing(s)" % filled)

        if store.get_meta("deadline_backfill") != "1":
            dated = 0
            for row in rows:
                if row["deadline"] or not row["description"]:
                    continue
                closes = deadline.extract(row["description"])
                if closes:
                    row["deadline"] = closes
                    store.set_deadline(row["id"], closes)
                    dated += 1
            store.conn.commit()
            store.set_meta("deadline_backfill", "1")
            if dated:
                print("found a closing date for %d listing(s)" % dated)
        similarity_map: Dict[int, float] = {}
        if float(weights.get("similarity", 0) or 0) > 0 and candidates:
            subset = [row for row in rows if row["id"] in candidates]
            similarity_map = similarity.scores_for(subset, cfg, corpus=rows)

        for search, passed, drops in plans:
            kept: List[Any] = []
            for row, reasons in passed:
                job = job_objects[row["id"]]
                score, sreasons = scoring.score_job(
                    job,
                    search,
                    row["visa_label"],
                    cfg,
                    similarity=similarity_map.get(row["id"]),
                    sponsor=sponsor_map.get(row["id"]),
                )
                if score < max(floor, search.min_score):
                    drops["score below minimum"] += 1
                    continue
                kept.append((score, row, reasons + sreasons))
            kept.sort(key=lambda item: -item[0])
            # The same role often appears on several sources with different
            # location strings; keep the best-scoring copy.
            unique: List[Any] = []
            seen_roles = set()
            for entry in kept:
                row = entry[1]
                key = (str(row["company"]).strip().lower(), str(row["title"]).strip().lower())
                if key in seen_roles:
                    drops["duplicate listing"] += 1
                    continue
                seen_roles.add(key)
                unique.append(entry)
            kept = unique[: search.max_results]
            for score, row, reasons in kept:
                store.record_match(row["id"], search.name, score, reasons)
            store.prune_matches(search.name, [row["id"] for _, row, _ in kept])

            print("\n== %s ==  %d match, %d filtered out" % (search.name, len(kept), sum(drops.values())))
            if drops:
                print(
                    "  reasons: "
                    + ", ".join("%s %d" % (k, v) for k, v in drops.most_common(6))
                )
            _print_rank_table(kept)

            if args.csv:
                out = cfg.out_dir / ("rank-%s.csv" % search.name)
                out.parent.mkdir(parents=True, exist_ok=True)
                with out.open("w", newline="", encoding="utf-8") as fh:
                    writer = csv.writer(fh)
                    writer.writerow(
                        ["job_id", "score", "company", "title", "location", "visa", "source", "url"]
                    )
                    for score, row, _ in kept:
                        writer.writerow(
                            [
                                row["id"],
                                score,
                                row["company"],
                                row["title"],
                                row["location"],
                                row["visa_label"],
                                row["source"],
                                row["url"],
                            ]
                        )
                print("wrote %s" % out)
            if args.json:
                print(
                    json.dumps(
                        [
                            {
                                "job_id": row["id"],
                                "score": score,
                                "company": row["company"],
                                "title": row["title"],
                                "location": row["location"],
                                "url": row["url"],
                                "visa": row["visa_label"],
                                "reasons": reasons,
                            }
                            for score, row, reasons in kept
                        ],
                        indent=2,
                    )
                )
    return 0


def _print_rank_table(kept: List[Any], display_limit: int = 40) -> None:
    if not kept:
        print("  (nothing matched)")
        return
    print(
        "  %4s %6s %-4s %-22s %-40s %-20s" % ("id", "score", "visa", "company", "title", "location")
    )
    for score, row, _ in kept[:display_limit]:
        print(
            "  %4d %6.1f %-4s %-22s %-40s %-20s"
            % (
                row["id"],
                score,
                VISA_SHORT.get(row["visa_label"], "?"),
                _cut(row["company"], 22),
                _cut(row["title"], 40),
                _cut(row["location"], 20),
            )
        )
    if len(kept) > display_limit:
        print("  ... %d more (use --csv to export the full list)" % (len(kept) - display_limit))


def cmd_list(args: argparse.Namespace, cfg: Config) -> int:
    if args.due:
        return cmd_followups(argparse.Namespace(before=args.before, search=args.search), cfg)
    with Store(cfg.db_path) as store:
        rows = store.matches(
            search=args.search,
            status=args.status,
            min_score=args.min_score,
            limit=args.limit,
        )
        if not rows:
            print("no matches stored - run: python -m jobpipe rank")
            return 0
        print(
            "  %4s %-24s %-12s %6s %-4s %-22s %-34s"
            % ("id", "search", "status", "score", "visa", "company", "title")
        )
        for row in rows:
            print(
                "  %4d %-24s %-12s %6.1f %-4s %-22s %-34s"
                % (
                    row["job_id"],
                    _cut(row["search"], 24),
                    row["status"],
                    row["score"],
                    VISA_SHORT.get(row["visa_label"], "?"),
                    _cut(row["company"], 22),
                    _cut(row["title"], 34),
                )
            )
    return 0


def cmd_packets(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        for search in _targets(cfg, args.search):
            rows = store.matches(
                search=search.name,
                min_score=args.min_score,
                limit=args.top or 50,
            )
            if not rows:
                print("no ranked matches for %r - run: python -m jobpipe rank" % search.name)
                continue
            # A row kept as history may no longer qualify after a pattern or
            # config change; do not generate an application for it.
            rows = [
                row
                for row in rows
                if filters.evaluate(
                    packets.job_from_row(row), search, row["visa_label"], cfg
                )[0]
            ]
            if not rows:
                print("no current matches for %r (stored rows are stale history)" % search.name)
                continue
            hooks_map = store.hooks_for([row["job_id"] for row in rows])
            made = packets.generate(
                cfg,
                search,
                rows,
                top=args.top,
                min_score=args.min_score or 0.0,
                hooks_map=hooks_map,
            )
            for folder in made:
                job_id = int(folder.name.split("-", 1)[0])
                store.set_status(job_id, "packet_ready", search.name)
            print("%s: wrote %d packet(s) under %s" % (search.name, len(made), cfg.out_dir))
            for folder in made[:10]:
                print("  %s" % folder)
    return 0


def cmd_mark(args: argparse.Namespace, cfg: Config) -> int:
    if args.no_followup:
        days = 0
    elif args.follow_up_days is not None:
        days = args.follow_up_days
    else:
        days = _follow_up_days(cfg)

    deadline_value = None
    if args.deadline:
        try:
            deadline_value = date.fromisoformat(args.deadline).isoformat()
        except ValueError:
            print("deadline must be YYYY-MM-DD (got %r)" % args.deadline, file=sys.stderr)
            return 1

    with Store(cfg.db_path) as store:
        changed = store.set_status(
            args.job_id, args.status, args.search, args.notes, follow_up_days=days
        )
        if not changed:
            print("no match row for job %d (search=%s)" % (args.job_id, args.search or "any"))
            return 1
        if deadline_value:
            store.set_deadline(args.job_id, deadline_value)
            store.conn.commit()
        print("job %d -> %s" % (args.job_id, args.status))
        if args.status == "applied" and days:
            print("  follow-up in %d day(s)" % days)
        if deadline_value:
            print("  closes %s" % deadline_value)
    return 0


def cmd_snooze(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        changed = store.snooze(args.job_id, args.days, args.search)
        if not changed:
            print("no match row for job %d" % args.job_id, file=sys.stderr)
            return 1
        print("job %d: follow-up in %d day(s)" % (args.job_id, max(1, args.days)))
    return 0


def cmd_followups(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        rows = store.followups(args.before, args.search)
        # A job can match several searches; following up is per job, so keep
        # the furthest-along status and show it once.
        rank = {name: index for index, name in enumerate(STATUSES)}
        best: Dict[int, Any] = {}
        for row in rows:
            current = best.get(row["job_id"])
            if current is None or rank.get(row["status"], 0) > rank.get(current["status"], 0):
                best[row["job_id"]] = row
        rows = sorted(
            best.values(),
            key=lambda r: (r["follow_up_at"] or "", -rank.get(r["status"], 0)),
        )
        if not rows:
            print("nothing due for follow-up")
            return 0

        today = date.today()
        print(
            "  %4s %-12s %-9s %-12s %-22s %-34s"
            % ("id", "due", "when", "status", "company", "title")
        )
        for row in rows:
            when = "?"
            try:
                delta = (today - date.fromisoformat(str(row["follow_up_at"]))).days
                when = "%dd late" % delta if delta > 0 else ("today" if delta == 0 else "in %dd" % -delta)
            except ValueError:
                pass
            print(
                "  %4d %-12s %-9s %-12s %-22s %-34s"
                % (
                    row["job_id"],
                    row["follow_up_at"],
                    when,
                    row["status"],
                    _cut(row["company"], 22),
                    _cut(row["title"], 34),
                )
            )
        print("\n%d to follow up" % len(rows))
    return 0


def cmd_report(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        total = store.job_count()
        print("jobs stored: %d" % total)
        closed = store.closed_count()
        if closed:
            print("no longer listed: %d" % closed)
        last = store.get_meta("last_fetch_at")
        if last:
            print("last fetch: %s (%s)" % (last, _age_text(last)))
        by_source = store.counts_by_source()
        if by_source:
            print("\nby source:")
            for name, n in by_source.items():
                print("  %-17s %5d" % (name, n))

        funnel = store.funnel_by_source(args.search)
        if funnel:
            print("\napplications by source:")
            print(
                "  %-17s %7s %8s %6s %9s"
                % ("source", "applied", "replied", "int.", "response")
            )
            for row in funnel:
                applied = int(row["applied"] or 0)
                replies = int(row["replies"] or 0)
                rate = (100.0 * replies / applied) if applied else 0.0
                print(
                    "  %-17s %7d %8d %6d %8.0f%%"
                    % (
                        row["source"],
                        applied,
                        replies,
                        int(row["interviews"] or 0),
                        rate,
                    )
                )
        elif total:
            print("\nno applications logged yet - `mark <id> applied` populates the funnel")
        searches = _targets(cfg, args.search)
        for search in searches:
            counts = store.counts_by_status(search.name)
            if not counts:
                continue
            print("\n== %s ==" % search.name)
            for status in STATUSES:
                if counts.get(status):
                    print("  %-13s %4d" % (status, counts[status]))
            applied = counts.get("applied", 0) + sum(
                counts.get(s, 0) for s in ("replied", "interview", "offer")
            )
            replies = sum(counts.get(s, 0) for s in ("replied", "interview", "offer"))
            if applied:
                print("  response rate: %.0f%% (%d/%d)" % (100.0 * replies / applied, replies, applied))
            avg = store.avg_days_to_reply(search.name)
            if avg is not None:
                print("  avg days to reply: %.1f" % avg)
            due = store.followups(None, search.name)
            if due:
                print("  follow-ups due: %d" % len(due))
    return 0


def cmd_show(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        row = store.get_job(args.job_id)
        if row is None:
            print("no job with id %d" % args.job_id, file=sys.stderr)
            return 1
        print("job %d   [source: %s]" % (row["id"], row["source"]))
        print("company : %s" % row["company"])
        print("title   : %s" % row["title"])
        print("location: %s" % (row["location"] or "-"))
        print("posted  : %s" % (row["posted_at"] or "-"))
        print("salary  : %s" % (row["salary"] or "-"))
        print("url     : %s" % (row["url"] or "-"))
        print("visa    : %s" % row["visa_label"])
        for hit in json.loads(row["visa_hits"] or "[]"):
            print("          - %r" % hit)
        if row["gone_at"]:
            print("status  : no longer listed (not seen since %s)" % row["gone_at"])
        sponsor = store.sponsor_status(row["company"])
        if sponsor != "no register":
            print("sponsor : %s" % sponsor)
        else:
            print("sponsor : register not imported")
        if row["deadline"]:
            days = _days_to(row["deadline"])
            suffix = "" if days is None else (" (in %d days)" % days if days >= 0 else " (passed)")
            print("closes  : %s%s" % (row["deadline"], suffix))
        for match in store.matches_for_job(row["id"]):
            print(
                "\nmatch   : %s   score %.1f   status %s"
                % (match["search"], match["score"], match["status"])
            )
            for reason in json.loads(match["reasons"] or "[]"):
                print("          * %s" % reason)
        print("\ndescription:")
        print("  " + (row["description"] or "(empty)")[:1200])
    return 0


def _probe_board(f: Any, source: str, token: str) -> Any:
    """Cheap reachability/count check for one board token. No retries."""
    try:
        if source == "greenhouse":
            resp = f.session.get(
                "https://boards-api.greenhouse.io/v1/boards/%s/jobs" % token, timeout=f.timeout
            )
            if resp.status_code != 200:
                return None, "HTTP %d" % resp.status_code
            return len((resp.json() or {}).get("jobs") or []), None
        if source == "lever":
            resp = f.session.get(
                "https://api.lever.co/v0/postings/%s" % token,
                params={"mode": "json"},
                timeout=f.timeout,
            )
            if resp.status_code != 200:
                return None, "HTTP %d" % resp.status_code
            data = resp.json()
            return (len(data) if isinstance(data, list) else 0), None
        if source == "workable":
            resp = f.session.get(
                "https://apply.workable.com/api/v1/widget/accounts/%s" % token,
                timeout=f.timeout,
            )
            if resp.status_code != 200:
                return None, "HTTP %d" % resp.status_code
            return len((resp.json() or {}).get("jobs") or []), None
        if source == "ashby":
            resp = f.session.get(
                "https://api.ashbyhq.com/posting-api/job-board/%s" % token,
                timeout=f.timeout,
            )
            if resp.status_code != 200:
                return None, "HTTP %d" % resp.status_code
            return len((resp.json() or {}).get("jobs") or []), None
        if source == "workday":
            parts = token.split("/")
            if len(parts) < 2:
                return None, "expected tenant/site[/wd]"
            tenant, site = parts[0], parts[1]
            wd = parts[2] if len(parts) > 2 else "wd3"
            resp = f.session.post(
                "https://%s.%s.myworkdayjobs.com/wday/cxs/%s/%s/jobs"
                % (tenant, wd, tenant, site),
                json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
                headers={"Accept": "application/json", "Content-Type": "application/json"},
                timeout=f.timeout,
            )
            if resp.status_code != 200:
                return None, "HTTP %d" % resp.status_code
            data = resp.json() or {}
            return int(data.get("total") or 0), None
        if source == "smartrecruiters":
            resp = f.session.get(
                "https://api.smartrecruiters.com/v1/companies/%s/postings" % token,
                params={"limit": 1},
                timeout=f.timeout,
            )
            if resp.status_code != 200:
                return None, "HTTP %d" % resp.status_code
            data = resp.json() or {}
            return int(data.get("totalFound") or len(data.get("content") or [])), None
    except Exception as exc:  # network, JSON, anything
        return None, "%s: %s" % (type(exc).__name__, exc)
    return None, "unsupported source"


def cmd_brief(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        job_row = store.get_job(args.job_id)
        if job_row is None:
            print("no job with id %d" % args.job_id, file=sys.stderr)
            return 1
        matches = store.matches_for_job(args.job_id)
        if not matches:
            print("job %d has no match row - run rank first" % args.job_id, file=sys.stderr)
            return 1
        match = matches[0]
        if args.search:
            match = next((m for m in matches if m["search"] == args.search), match)
        search = cfg.search(match["search"])
        job = packets.job_from_row(dict(job_row))
        status = store.sponsor_status(job.company)
        text = brief.build(job, search, cfg, sponsor="" if status == "no register" else status)
    print(text)
    return 0


def cmd_assist(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        job_row = store.get_job(args.job_id)
        if job_row is None:
            print("no job with id %d" % args.job_id, file=sys.stderr)
            return 1
        matches = store.matches_for_job(args.job_id)
        if not matches:
            print("job %d has no match row - run rank first" % args.job_id, file=sys.stderr)
            return 1
        match = matches[0]
        if args.search:
            for candidate in matches:
                if candidate["search"] == args.search:
                    match = candidate
                    break
            else:
                print(
                    "job %d is not matched by search %r" % (args.job_id, args.search),
                    file=sys.stderr,
                )
                return 1

        search = cfg.search(match["search"])
        row = dict(job_row)
        job = packets.job_from_row(row)

        ok, reasons = filters.evaluate(job, search, row["visa_label"], cfg)
        if not ok:
            print("warning: no longer passes filters (%s)" % reasons[0], file=sys.stderr)

        hook_row = store.get_hook(args.job_id)
        hook_text = hook_row["text"] if hook_row else ""
        try:
            path = assist.write_script(
                cfg, search, job, args.job_id, row["visa_label"], hook_text=hook_text
            )
        except assist.AssistError as exc:
            print("cannot build a fill script: %s" % exc, file=sys.stderr)
            return 1
        letter = packets.letter_text(
            cfg, search, job, row["visa_label"], hook_text=hook_text or None
        )

    print("script : %s" % path)
    print("match  : %s" % assist.match_pattern(job.url))
    print("apply  : %s" % (job.url or "(no url)"))
    print(
        "\nInstall: open your userscript manager (Tampermonkey/Violentmonkey),"
        "\nnew script, paste the file above, save, then open the job page."
        "\nIt fills fields and copies the letter. It never submits.\n"
    )
    print("--- letter ---")
    print(letter)
    return 0


def cmd_daily(args: argparse.Namespace, cfg: Config) -> int:
    import types

    print("== preflight ==")
    with Store(cfg.db_path) as store:
        preflight = doctor.run(cfg, store)
    failures = [msg for level, msg in preflight if level == doctor.FAIL]
    for level, message in preflight:
        if level in (doctor.FAIL, doctor.WARN):
            print("  %s  %s" % (level.upper(), message))
    if failures:
        print("\naborting: fix the %d failure(s) above first" % len(failures))
        return 1
    if not any(level in (doctor.FAIL, doctor.WARN) for level, _ in preflight):
        print("  all checks passed")

    if getattr(args, "no_fetch", False):
        print("(fetch skipped)")
    else:
        print("\n== fetch ==")
        cmd_fetch(types.SimpleNamespace(search=None, source=None), cfg)
    print("\n== enrich ==")
    cmd_enrich(types.SimpleNamespace(search=None, top=10), cfg)

    print("\n== rank ==")
    cmd_rank(types.SimpleNamespace(search=None, min_score=0.0, json=False, csv=True), cfg)
    print("\n== hooks ==")
    cmd_hooks(
        types.SimpleNamespace(search=None, top=None, refresh=False, llm=False, dry_run=False),
        cfg,
    )
    print("\n== report ==")
    cmd_report(types.SimpleNamespace(search=None), cfg)
    return 0


def cmd_hooks(args: argparse.Namespace, cfg: Config) -> int:
    model = str((cfg.hooks.get("llm") or {}).get("model") or "")
    if args.llm and not str((cfg.hooks.get("llm") or {}).get("api_key") or "").strip():
        print(
            "note: hooks.llm.api_key is not set; falling back to extract",
            file=sys.stderr,
        )
    with Store(cfg.db_path) as store:
        for search in _targets(cfg, args.search):
            rows = store.matches(search=search.name, limit=args.top or 50)
            if not rows:
                print("no ranked matches for %r - run: python -m jobpipe rank" % search.name)
                continue
            generated = skipped = 0
            for row in rows[: args.top or 50]:
                if store.get_hook(row["job_id"]) and not args.refresh:
                    skipped += 1
                    continue
                job = packets.job_from_row(row)
                text, source = hooks.generate(job, search, cfg, allow_llm=args.llm)
                generated += 1
                if args.dry_run:
                    print("  [%s] %s - %s" % (source, _cut(row["company"], 18), text))
                else:
                    store.set_hook(
                        row["job_id"], text, source, model=model if source == "llm" else ""
                    )
            verb = "previewed" if args.dry_run else "stored"
            print(
                "%s: %d hook(s) %s, %d already present"
                % (search.name, generated, verb, skipped)
            )
    return 0


def cmd_resume(args: argparse.Namespace, cfg: Config) -> int:
    if args.file:
        path = Path(args.file)
    else:
        configured = str(cfg.profile.get("resume") or "").strip()
        if not configured:
            print(
                "no resume configured - set profile.resume or pass --file", file=sys.stderr
            )
            return 1
        path = cfg.resolve(configured)

    try:
        text = resume.read_text(path)
    except resume.ResumeError as exc:
        print("resume error: %s" % exc, file=sys.stderr)
        return 2

    facts = resume.extract_facts(text)
    found = resume.extract_skills(text, resume.vocabulary(cfg))

    print("file      : %s" % path)
    print("characters: %d" % facts["characters"])
    print("name      : %s" % (facts["name"] or "-"))
    print("email     : %s" % (facts["email"] or "-"))
    print("links     : %s" % (", ".join(facts["links"][:4]) or "-"))
    print(
        "experience: %s"
        % (("%d+ years" % facts["years_experience"]) if facts["years_experience"] else "-")
    )
    print("\nskills detected (%d):" % len(found))
    for start in range(0, len(found), 8):
        print("  " + ", ".join(found[start : start + 8]))

    merged = resume.profile_skills(cfg)
    extra = [s for s in merged if s.lower() not in {x.lower() for x in found}]
    if extra:
        print("\nlisted only in config.profile.skills: %s" % ", ".join(extra))
    return 0


def cmd_validate(args: argparse.Namespace, cfg: Config) -> int:
    from .sources import Fetcher, _companies

    f = Fetcher(cfg)
    targets: List[Any] = []
    for name in ("greenhouse", "lever", "workable", "smartrecruiters"):
        for token, _display in _companies(cfg.sources.get(name) or {}):
            targets.append((name, token))
    for spec in args.probe or []:
        for pair in spec.split(","):
            if ":" in pair:
                source, token = pair.split(":", 1)
                targets.append((source.strip(), token.strip()))

    if not targets:
        print("no board tokens configured")
        return 0

    probed: List[Any] = []
    for source, token in targets:
        count, error = _probe_board(f, source, token)
        probed.append((source, token, count, error))
        time.sleep(0.3)

    if args.yaml:
        current = None
        alive = 0
        seen: set = set()
        for source, token, count, error in probed:
            if count is None or (source, token) in seen:
                continue
            seen.add((source, token))
            if source != current:
                print("    # %s" % source)
                current = source
            print("      - %-18s # ~%d" % (token, count))
            alive += 1
        if not alive:
            print("# no boards returned listings")
        return 0

    print("  %-16s %-24s %6s  %s" % ("source", "token", "jobs", "status"))
    alive = 0
    for source, token, count, error in probed:
        print(
            "  %-16s %-24s %6s  %s"
            % (source, token, count if count is not None else "-", "ok" if count is not None else error)
        )
        if count:
            alive += 1
    print("\n%d of %d boards returned listings" % (alive, len(probed)))
    return 0


def _closed_retention_days(cfg: Config) -> int:
    block = cfg.raw.get("tracking") or {}
    try:
        return int(block.get("closed_retention_days", 30))
    except (TypeError, ValueError):
        return 30


def cmd_prune(args: argparse.Namespace, cfg: Config) -> int:
    days = _closed_retention_days(cfg) if args.days is None else args.days
    cutoff = (date.today() - timedelta(days=max(0, days))).isoformat()
    with Store(cfg.db_path) as store:
        ids = store.closed_before(cutoff, include_acted=args.include_acted)
        if not ids:
            print(
                "nothing to prune (closed before %s: none)%s"
                % (
                    cutoff,
                    "" if args.include_acted else "; acted-on jobs are kept",
                )
            )
            return 0
        if args.dry_run:
            print("would prune %d job(s) closed on or before %s" % (len(ids), cutoff))
            for job_id in ids[:20]:
                row = store.get_job(job_id)
                print("  %4d  %s - %s" % (job_id, row["company"], row["title"]))
            if len(ids) > 20:
                print("  ... and %d more" % (len(ids) - 20))
            return 0
        counts = store.delete_jobs(ids)
    print(
        "pruned %d job(s) closed on or before %s "
        "(%d match rows, %d hooks removed)"
        % (counts["jobs"], cutoff, counts["matches"], counts["hooks"])
    )
    return 0


def cmd_import_sponsors(args: argparse.Namespace, cfg: Config) -> int:
    path = Path(args.path)
    if not path.exists():
        print("no such file: %s" % path, file=sys.stderr)
        return 1
    try:
        entries = sponsors.parse_register(path)
    except OSError as exc:
        print("could not read %s: %s" % (path, exc), file=sys.stderr)
        return 2
    if not entries:
        print("no organisations found in %s" % path, file=sys.stderr)
        return 1
    with Store(cfg.db_path) as store:
        loaded = store.load_sponsors(entries)
    print("imported %d organisation(s) from %s" % (loaded, path.name))
    print("`show`, `shortlist` and `brief` now report register status.")
    return 0


def _days_to(iso: Any) -> Optional[int]:
    text = str(iso or "").strip()
    if not text:
        return None
    try:
        return (date.fromisoformat(text[:10]) - date.today()).days
    except ValueError:
        return None


def cmd_deadlines(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        rows = store.upcoming_deadlines(args.days, args.search)
        seen = set()
        unique = []
        for row in rows:
            if row["job_id"] in seen:
                continue
            seen.add(row["job_id"])
            unique.append(row)
    if not unique:
        print("no closing dates in the next %d day(s)" % args.days)
        return 0
    print("  %4s %-12s %5s %-22s %-40s" % ("id", "closes", "days", "company", "title"))
    for row in unique:
        days = _days_to(row["deadline"])
        print(
            "  %4d %-12s %5s %-22s %-40s"
            % (
                row["job_id"],
                row["deadline"],
                days if days is not None else "?",
                _cut(row["company"], 22),
                _cut(row["title"], 40),
            )
        )
    print("\n%d closing in the next %d day(s)" % (len(unique), args.days))
    return 0


def cmd_next(args: argparse.Namespace, cfg: Config) -> int:
    """The best roles you have not acted on yet, with the commands to proceed."""
    limit = args.limit or 5
    picks: List[Any] = []
    seen = set()
    with Store(cfg.db_path) as store:
        for search in _targets(cfg, args.search):
            for row in store.matches(search=search.name, limit=40):
                if row["status"] not in ("new", "shortlisted"):
                    continue
                if not filters.evaluate(
                    packets.job_from_row(row), search, row["visa_label"], cfg
                )[0]:
                    continue
                key = (str(row["company"]).strip().lower(), str(row["title"]).strip().lower())
                if key in seen:
                    continue
                seen.add(key)
                picks.append((row["score"], row, search.name))
        picks.sort(key=lambda item: -item[0])
        picks = picks[:limit]

        if not picks:
            print("nothing waiting - run `daily`, or everything is already applied to")
            return 0

        print("  %4s %5s %-4s %-3s %-20s %-38s %s" % ("id", "score", "visa", "reg", "company", "title", "search"))
        for score, row, search_name in picks:
            status = store.sponsor_status(row["company"])
            reg = {"licensed": "yes", "not found": "no"}.get(status, "-")
            print(
                "  %4d %5.1f %-4s %-3s %-20s %-38s %s"
                % (
                    row["job_id"],
                    score,
                    VISA_SHORT.get(row["visa_label"], "?"),
                    reg,
                    _cut(row["company"], 20),
                    _cut(row["title"], 38),
                    search_name,
                )
            )

    top = picks[0][1]
    print("\nnext up: %s - %s" % (top["company"], top["title"]))
    print("  python -m jobpipe brief %d" % top["job_id"])
    print("  python -m jobpipe packets --search %s --top 5" % picks[0][2])
    print("  python -m jobpipe assist %d" % top["job_id"])
    print("  python -m jobpipe mark %d applied" % top["job_id"])
    return 0


def cmd_enrich(args: argparse.Namespace, cfg: Config) -> int:
    """Fetch descriptions for the matched Workday postings that lack them."""
    from .sources import Fetcher, workday_detail, workday_parts

    companies = (cfg.sources.get("workday") or {}).get("companies") or []
    if not companies:
        print("no workday companies configured", file=sys.stderr)
        return 1

    fetcher = Fetcher(cfg)
    extras = _visa_extras(cfg)
    limit = args.top or 25
    updated = 0
    seen = set()
    candidates: List[Any] = []

    with Store(cfg.db_path) as store:
        # Select by need, not by score: a thin posting ranked 40th still needs
        # its description before it can be judged.
        for search in _targets(cfg, args.search):
            for row in store.matches(search=search.name, limit=max(limit * 10, 200)):
                if row["job_id"] in seen or row["source"] != "workday":
                    continue
                if len(row["description"] or "") >= 200:
                    continue
                seen.add(row["job_id"])
                candidates.append(row)
                if len(candidates) >= limit:
                    break
            if len(candidates) >= limit:
                break

        for row in candidates:
            ref = workday_parts(row["url"], companies)
            if not ref:
                continue
            try:
                text = workday_detail(fetcher, ref)
            except Exception as exc:  # one bad posting must not stop the run
                print("  %4d failed: %s" % (row["job_id"], exc))
                continue
            if not text:
                continue
            store.set_description(row["job_id"], text)
            label, hits = visa.classify(text, *extras)
            store.set_visa(row["job_id"], label, [h.get("match", "") for h in hits])
            found_salary = salary.extract(text)
            if found_salary and not row["salary"]:
                store.set_salary(row["job_id"], found_salary)
            closes = deadline.extract(text)
            if closes and not row["deadline"]:
                store.set_deadline(row["job_id"], closes)
            updated += 1
        store.conn.commit()

    print("enriched %d of %d candidate(s) - re-run rank to rescore" % (updated, len(candidates)))
    return 0


def cmd_discover(args: argparse.Namespace, cfg: Config) -> int:
    """Find the Workday tenant/site behind a careers or job URL."""
    from .sources import Fetcher, extract_workday_refs

    fetcher = Fetcher(cfg)
    try:
        response = fetcher.session.get(args.url, timeout=fetcher.timeout)
    except Exception as exc:
        print("could not fetch %s: %s" % (args.url, exc), file=sys.stderr)
        return 2

    refs = extract_workday_refs(response.text)
    if not refs:
        print(
            "no Workday links found in %s (HTTP %d).%s"
            % (
                args.url,
                response.status_code,
                "\nThe page may be JavaScript-rendered; try the URL of an "
                "individual job advert instead.",
            )
        )
        return 0

    print("found %d Workday reference(s):" % len(refs))
    for ref in refs:
        print("")
        print("      - tenant: %s" % ref["tenant"])
        print("        site: %s" % ref["site"])
        if ref["wd"] != "wd3":
            print("        wd: %s" % ref["wd"])
        if args.probe:
            count, error = _probe_board(
                fetcher, "workday", "%s/%s/%s" % (ref["tenant"], ref["site"], ref["wd"])
            )
            print("        # %s" % ("%d postings" % count if count is not None else error))
    return 0


def cmd_shortlist(args: argparse.Namespace, cfg: Config) -> int:
    limit = args.top or 20
    searches = _targets(cfg, args.search)

    with Store(cfg.db_path) as store:

        def cells(index: int, row: Any, search_name: Optional[str] = None) -> str:
            days = _days_to(row["deadline"])
            closes = "-"
            if days is not None:
                closes = "in %dd" % days if days >= 0 else "closed"
            title = str(row["title"]).replace("|", "\\|")
            role = "[%s](%s)" % (title, row["url"]) if row["url"] else title
            values = [
                str(index),
                "%.0f" % row["score"],
                VISA_SHORT.get(row["visa_label"], "?"),
                {"licensed": "yes", "not found": "no"}.get(
                    store.sponsor_status(row["company"]), "-"
                ),
                str(row["company"]).replace("|", "\\|"),
                role,
                str(row["location"] or "-").replace("|", "\\|"),
                str(row["salary"] or "-").replace("|", "\\|"),
                closes,
            ]
            if search_name is not None:
                values.append(search_name)
            return "| " + " | ".join(values) + " |"

        headers = [
            "| # | score | visa | sponsor | company | role | location | salary | closes |",
            "|---|------:|------|---------|---------|------|----------|--------|--------|",
        ]
        headers_with_search = [
            "| # | score | visa | sponsor | company | role | location | salary | closes | search |",
            "|---|------:|------|---------|---------|------|----------|--------|--------|--------|",
        ]

        collected: List[Any] = []
        for search in searches:
            rows = store.matches(search=search.name, min_score=args.min_score, limit=limit)
            rows = [
                row
                for row in rows
                if filters.evaluate(
                    packets.job_from_row(row), search, row["visa_label"], cfg
                )[0]
            ][:limit]
            if rows:
                collected.append((search, rows))

        # Same role often ranks in several searches; show it once, at its best
        # score, before the per-search detail.
        picks: List[Any] = []
        seen = set()
        for search, rows in collected:
            for row in rows:
                key = (str(row["company"]).strip().lower(), str(row["title"]).strip().lower())
                if key in seen:
                    continue
                seen.add(key)
                picks.append((row["score"], row, search.name))
        picks.sort(key=lambda item: -item[0])

        unique_total = len(picks)
        if not unique_total:
            print("nothing to shortlist - run: python -m jobpipe rank")
            return 0

        sections: List[str] = []
        if picks:
            sections.append("## Top picks")
            sections.append("")
            sections.extend(headers_with_search)
            for index, (_score, row, search_name) in enumerate(picks[:10], 1):
                sections.append(cells(index, row, search_name))
            sections.append("")

        for search, rows in collected:
            sections.append("## %s" % search.name)
            sections.append("")
            sections.extend(headers)
            for index, row in enumerate(rows, 1):
                sections.append(cells(index, row))
            sections.append("")

    header = [
        "# Shortlist — %s" % date.today().isoformat(),
        "",
        "%d unique role(s) across %d search(es); top %d shown first. Generated by"
        " jobpipe; open the links to apply."
        % (unique_total, len(collected), min(10, unique_total)),
        "",
    ]
    path = cfg.out_dir / "shortlist.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header + sections), encoding="utf-8")
    print("wrote %s (%d unique roles)" % (path, unique_total))
    return 0


def cmd_doctor(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        results = doctor.run(cfg, store)
    symbols = {doctor.OK: "ok  ", doctor.INFO: "info", doctor.WARN: "WARN", doctor.FAIL: "FAIL"}
    for level, message in results:
        print("  %s  %s" % (symbols.get(level, level), message))
    counts = Counter(level for level, _ in results)
    print(
        "\n%d ok, %d info, %d warning(s), %d failure(s)"
        % (
            counts.get(doctor.OK, 0),
            counts.get(doctor.INFO, 0),
            counts.get(doctor.WARN, 0),
            counts.get(doctor.FAIL, 0),
        )
    )
    return 1 if counts.get(doctor.FAIL) else 0


def cmd_reopen(args: argparse.Namespace, cfg: Config) -> int:
    if not args.all and not args.source:
        print("pass --source NAME or --all", file=sys.stderr)
        return 1
    with Store(cfg.db_path) as store:
        if args.all:
            cur = store.conn.execute(
                "UPDATE jobs SET gone_at = NULL WHERE gone_at IS NOT NULL"
            )
        else:
            cur = store.conn.execute(
                "UPDATE jobs SET gone_at = NULL WHERE gone_at IS NOT NULL AND source = ?",
                (args.source,),
            )
        store.conn.commit()
        print("reopened %d job(s)" % cur.rowcount)
    return 0


def cmd_reset(args: argparse.Namespace, cfg: Config) -> int:
    with Store(cfg.db_path) as store:
        if args.all:
            store.conn.execute("DELETE FROM hooks")
            store.conn.execute("DELETE FROM matches")
            removed = store.conn.execute("DELETE FROM jobs").rowcount
            store.conn.commit()
            print("database cleared (%d jobs removed)" % removed)
            return 0
        source = args.source or "demo"
        ids = [
            int(row["id"])
            for row in store.conn.execute("SELECT id FROM jobs WHERE source = ?", (source,))
        ]
        counts = store.delete_jobs(ids)
        print("removed %d job(s) from source %r" % (counts["jobs"], source))
    return 0


def cmd_sources(args: argparse.Namespace, cfg: Config) -> int:
    print("source            enabled  notes")
    for name in sorted(cfg.sources):
        block = cfg.sources.get(name) or {}
        enabled = "yes" if str(block.get("enabled", False)).lower() in ("true", "1", "yes") else "no"
        note = ""
        if block.get("companies"):
            note = "%d companies" % len(block["companies"])
        print("  %-16s %-7s  %s" % (name, enabled, note))
    return 0


def cmd_searches(args: argparse.Namespace, cfg: Config) -> int:
    """List every search in config.yaml, switched on or parked."""
    print("%-30s %-4s %s" % ("search", "on", "keywords"))
    for search in cfg.searches:
        keywords = ", ".join(search.keywords[:4])
        if len(search.keywords) > 4:
            keywords += ", +%d more" % (len(search.keywords) - 4)
        print("  %-28s %-4s %s" % (search.name, "yes" if search.enabled else "no", keywords or "-"))
        detail = "remote=%s  sponsorship=%s  locations=%d  min_score=%g" % (
            search.remote,
            "needed" if search.visa.needs_sponsorship else "not needed",
            len(search.locations),
            search.min_score,
        )
        if search.sources:
            detail += "  sources=%s" % ",".join(search.sources)
        print("  %-28s      %s" % ("", detail))
    print("\nEdit config.yaml, or run `python -m jobpipe ui`, to add, retune or park a role.")
    return 0


DEMO_JOBS = [
    {
        "company": "Northwind Analytics",
        "title": "Senior Data Engineer",
        "location": "London, United Kingdom (Hybrid)",
        "salary": "75000-95000",
        "age": 2,
        "visa": "We are able to offer visa sponsorship for the right candidate, including relocation support.",
        "body": "Build and own batch and streaming pipelines in Python and Spark on AWS. "
        "You will work with dbt, Airflow, Kafka and Snowflake. Experience with data modelling "
        "and warehouse design required. Kubernetes a plus.",
    },
    {
        "company": "Helio Robotics",
        "title": "Analytics Engineer",
        "location": "Remote (Europe)",
        "salary": "70000-90000",
        "age": 5,
        "visa": "Unfortunately we are unable to sponsor visas at this time; candidates must have the right to work in the EU.",
        "body": "Own the semantic layer in dbt, partner with product teams, and build self-serve "
        "dashboards. Strong SQL, Python and stakeholder communication required.",
    },
    {
        "company": "Meridian Health",
        "title": "Data Platform Engineer",
        "location": "Manchester, United Kingdom",
        "salary": "",
        "age": 9,
        "visa": "This role does not offer visa sponsorship.",
        "body": "Operate our data platform on Azure, Terraform, Databricks and Airflow. "
        "You will improve reliability and reduce cost. Python required.",
    },
    {
        "company": "Quill & Co",
        "title": "Junior Data Analyst",
        "location": "London, United Kingdom",
        "salary": "32000-38000",
        "age": 1,
        "visa": "",
        "body": "Support the marketing team with SQL reporting, Excel models and Looker dashboards. "
        "Great first role for a numerate graduate.",
    },
    {
        "company": "Orbital Freight",
        "title": "Staff Machine Learning Engineer",
        "location": "Remote (Worldwide)",
        "salary": "140000-180000",
        "age": 12,
        "visa": "Sponsorship is available and we support relocation.",
        "body": "Lead ML platform work: PyTorch, feature stores, model serving on Kubernetes, "
        "Python and Go. Partner with product on ranking and forecasting.",
    },
    {
        "company": "Bright Ledger",
        "title": "Backend Engineer (Payments)",
        "location": "Berlin, Germany",
        "salary": "85000-105000",
        "age": 20,
        "visa": "We sponsor EU Blue Card applications for international hires.",
        "body": "Design payment APIs in Python and Go, Postgres, Kafka, strong testing culture. "
        "Experience with financial systems preferred.",
    },
    {
        "company": "Cobalt Studio",
        "title": "Data Engineer",
        "location": "Remote",
        "salary": "60000-75000",
        "age": 30,
        "visa": "H-1B transfer supported.",
        "body": "Small team, lots of ownership. Build ETL in Python, dbt, BigQuery. "
        "Some analytics engineering and dashboarding.",
    },
    {
        "company": "Tidewater Council",
        "title": "Principal Data Engineer",
        "location": "Edinburgh, United Kingdom",
        "salary": "100000-120000",
        "age": 4,
        "visa": "Applicants must have unrestricted right to work in the UK.",
        "body": "Lead a platform team of six. Snowflake, dbt, Python, orchestration, "
        "data governance and cost optimisation.",
    },
]


def cmd_demo(args: argparse.Namespace, cfg: Config) -> int:
    extras = _visa_extras(cfg)
    from .models import Job

    with Store(cfg.db_path) as store:
        for index, spec in enumerate(DEMO_JOBS, start=1):
            posted = (date.today() - timedelta(days=int(spec["age"]))).isoformat()
            job = Job(
                source="demo",
                external_id="demo-%d" % index,
                company=spec["company"],
                title=spec["title"],
                location=spec["location"],
                url="https://example.invalid/jobs/%d" % index,
                description="%s %s" % (spec["body"], spec["visa"]),
                salary=spec["salary"],
                posted_at=posted,
                remote="remote" in spec["location"].lower(),
            )
            label, hits = visa.classify(job.description, *extras)
            store.upsert_job(job, label, [h.get("match", "") for h in hits])
            print("  %-22s %-34s visa=%s" % (_cut(job.company, 22), _cut(job.title, 34), label))
        print("\nseeded %d demo jobs into %s" % (len(DEMO_JOBS), cfg.db_path))
        print("next: python -m jobpipe rank")
    return 0


# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobpipe",
        description="Config-driven job discovery, sponsorship filtering and ranking.",
    )
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml")
    parser.add_argument("--db", default=None, help="override the database path")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create config.yaml from config.example.yaml")
    p.add_argument("--force", action="store_true", help="overwrite an existing config.yaml")
    p.set_defaults(func=None)

    p = sub.add_parser("ui", help="open the local control panel in your browser")
    p.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 (default 8765)")
    p.add_argument("--no-browser", action="store_true", help="print the link, do not open it")
    p.set_defaults(func=None)

    p = sub.add_parser("fetch", help="pull listings from every enabled source")
    p.add_argument("--search", help="only this search name")
    p.add_argument("--source", help="only this source")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("rank", help="filter, score and store matches")
    p.add_argument("--search", help="only this search name")
    p.add_argument("--min-score", type=float, default=0.0, help="drop below this score")
    p.add_argument("--json", action="store_true", help="also print JSON")
    p.add_argument("--csv", action="store_true", help="also write out/rank-<search>.csv")
    p.set_defaults(func=cmd_rank)

    p = sub.add_parser("list", help="show stored matches")
    p.add_argument("--search")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--min-score", type=float)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--due", action="store_true", help="only applications due for follow-up")
    p.add_argument("--before", help="with --due: look ahead to this date (YYYY-MM-DD)")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("packets", help="generate cover letters and checklists")
    p.add_argument("--search")
    p.add_argument("--top", type=int, default=None, help="how many")
    p.add_argument("--min-score", type=float, default=0.0)
    p.set_defaults(func=cmd_packets)

    p = sub.add_parser("hooks", help="generate per-job cover-letter hooks")
    p.add_argument("--search")
    p.add_argument("--top", type=int, default=None)
    p.add_argument("--refresh", action="store_true", help="replace existing hooks")
    p.add_argument("--llm", action="store_true", help="force an LLM call for these hooks")
    p.add_argument("--dry-run", action="store_true", help="preview without storing")
    p.set_defaults(func=cmd_hooks)

    p = sub.add_parser("resume", help="parse a resume file and show detected skills")
    p.add_argument("--file", help="path to a .md/.txt/.pdf/.docx resume")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("assist", help="generate a browser fill script for one application")
    p.add_argument("job_id", type=int)
    p.add_argument("--search")
    p.set_defaults(func=cmd_assist)

    p = sub.add_parser("brief", help="print a CV tailoring brief for one job")
    p.add_argument("job_id", type=int)
    p.add_argument("--search")
    p.set_defaults(func=cmd_brief)

    p = sub.add_parser("daily", help="fetch, rank, hooks and report in one command")
    p.add_argument("--no-fetch", action="store_true", help="skip the network fetch")
    p.set_defaults(func=cmd_daily)

    p = sub.add_parser("mark", help="set the funnel status of a job")
    p.add_argument("job_id", type=int)
    p.add_argument("status", choices=STATUSES)
    p.add_argument("--search")
    p.add_argument("--notes")
    p.add_argument(
        "--follow-up-days",
        type=int,
        default=None,
        help="days until follow-up when marking applied (default: tracking.follow_up_days)",
    )
    p.add_argument("--no-followup", action="store_true", help="do not schedule a follow-up")
    p.add_argument("--deadline", help="closing date you read on the posting (YYYY-MM-DD)")
    p.set_defaults(func=cmd_mark)

    p = sub.add_parser("report", help="funnel and source statistics")
    p.add_argument("--search")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("followups", help="applications whose follow-up date has arrived")
    p.add_argument("--before", help="look ahead to this date (YYYY-MM-DD)")
    p.add_argument("--search")
    p.set_defaults(func=cmd_followups)

    p = sub.add_parser("deadlines", help="roles closing soon that you have not applied to")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--search")
    p.set_defaults(func=cmd_deadlines)

    p = sub.add_parser("snooze", help="push a follow-up into the future")
    p.add_argument("job_id", type=int)
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--search")
    p.set_defaults(func=cmd_snooze)

    p = sub.add_parser("sources", help="list configured sources")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("searches", help="list the searches defined in config.yaml")
    p.set_defaults(func=cmd_searches)

    p = sub.add_parser("demo", help="seed sample jobs so the pipeline can be tried offline")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("import-sponsors", help="load a sponsor register CSV")
    p.add_argument("path", help="CSV downloaded from the government register")
    p.set_defaults(func=cmd_import_sponsors)

    p = sub.add_parser("discover", help="find the Workday tenant/site behind a URL")
    p.add_argument("url", help="a careers page or an individual job advert URL")
    p.add_argument("--probe", action="store_true", help="check the site immediately")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("next", help="the best roles you have not acted on yet")
    p.add_argument("--search")
    p.add_argument("--limit", type=int, default=5)
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("enrich", help="fetch descriptions for matched postings that lack them")
    p.add_argument("--search")
    p.add_argument("--top", type=int, default=25, help="per search (default 25)")
    p.set_defaults(func=cmd_enrich)

    p = sub.add_parser("doctor", help="check config, sources, data quality and pipeline state")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("shortlist", help="write one markdown shortlist for review")
    p.add_argument("--search")
    p.add_argument("--top", type=int, default=20, help="per search (default 20)")
    p.add_argument("--min-score", type=float, default=0.0)
    p.set_defaults(func=cmd_shortlist)

    p = sub.add_parser("show", help="show one job with its matches and visa evidence")
    p.add_argument("job_id", type=int)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("validate", help="check that configured board tokens resolve")
    p.add_argument(
        "--probe",
        action="append",
        help="extra tokens to test, e.g. greenhouse:checkout.com,lever:spotify",
    )
    p.add_argument(
        "--yaml",
        action="store_true",
        help="print the working tokens as config lines instead of a table",
    )
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("reset", help="delete jobs (and their matches) by source")
    p.add_argument("--source", default="demo", help="source to remove (default: demo)")
    p.add_argument("--all", action="store_true", help="wipe jobs and matches entirely")
    p.set_defaults(func=cmd_reset)

    p = sub.add_parser("reopen", help="clear the no-longer-listed flag")
    p.add_argument("--source", help="only this source")
    p.add_argument("--all", action="store_true", help="every closed job")
    p.set_defaults(func=cmd_reopen)

    p = sub.add_parser("prune", help="delete long-closed listings")
    p.add_argument(
        "--days",
        type=int,
        default=None,
        help="retain closed jobs this many days (default: tracking.closed_retention_days)",
    )
    p.add_argument(
        "--include-acted",
        action="store_true",
        help="also prune jobs you have applied to or progressed",
    )
    p.add_argument("--dry-run", action="store_true", help="list what would go")
    p.set_defaults(func=cmd_prune)

    return parser


def _print_config_summary(cfg: Config) -> None:
    print("config : %s" % cfg.path)
    print("db     : %s" % cfg.db_path)
    print("searches:")
    for search in cfg.searches:
        print(
            "  %-28s keywords=%d locations=%d remote=%s sponsorship=%s min_score=%s"
            % (
                search.name + ("" if search.enabled else " (off)"),
                len(search.keywords),
                len(search.locations),
                search.remote,
                "needed" if search.visa.needs_sponsorship else "not needed",
                search.min_score,
            )
        )
    print("sources: %s" % (", ".join(cfg.enabled_sources()) or "(none)"))
    weights = cfg.scoring.get("weights") or {}
    if weights:
        print("weights: %s" % ", ".join("%s=%s" % (k, v) for k, v in weights.items()))


def main(argv: Optional[List[str]] = None) -> int:
    # Job descriptions contain emoji and non-latin text; do not crash on a
    # cp1252 console.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        try:
            target = Path(args.config)
            existed = target.exists()
            init_config(args.config, force=args.force)
        except ConfigError as exc:
            print("config error: %s" % exc, file=sys.stderr)
            return 2
        if existed and not args.force:
            print("%s already exists (use --force to overwrite)" % target)
        else:
            print("created %s from config.example.yaml; edit it, or run: python -m jobpipe ui" % target)
        return 0
    if args.command == "ui":
        from .webui.server import run_ui

        return run_ui(args.config, port=args.port, open_browser=not args.no_browser)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return 2
    if args.db:
        cfg.paths["db"] = args.db
    if getattr(args, "verbose", False):
        _print_config_summary(cfg)
    return int(args.func(args, cfg) or 0)
