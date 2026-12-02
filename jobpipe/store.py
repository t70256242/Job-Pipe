from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import Job

#: Bump when sponsors.normalise() changes: a register stored under older rules
#: must be re-imported or its keys will not line up with new lookups.
SPONSOR_NORM_VERSION = "2"

STATUSES = [
    "new",
    "shortlisted",
    "packet_ready",
    "applied",
    "replied",
    "interview",
    "offer",
    "rejected",
    "skipped",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY,
    fingerprint TEXT UNIQUE NOT NULL,
    source      TEXT NOT NULL,
    external_id TEXT NOT NULL,
    company     TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    location    TEXT NOT NULL DEFAULT '',
    remote      INTEGER,
    salary      TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    posted_at   TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    visa_label  TEXT NOT NULL DEFAULT 'unknown',
    visa_hits   TEXT NOT NULL DEFAULT '[]',
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    gone_at     TEXT,
    deadline    TEXT
);

CREATE TABLE IF NOT EXISTS matches (
    job_id     INTEGER NOT NULL,
    search     TEXT NOT NULL,
    score      REAL NOT NULL DEFAULT 0,
    reasons    TEXT NOT NULL DEFAULT '[]',
    status     TEXT NOT NULL DEFAULT 'new',
    notes      TEXT NOT NULL DEFAULT '',
    applied_at       TEXT,
    follow_up_at     TEXT,
    status_changed_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (job_id, search),
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);

CREATE INDEX IF NOT EXISTS idx_matches_search_score ON matches(search, score DESC);
CREATE INDEX IF NOT EXISTS idx_matches_status ON matches(status);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sponsors (
    normalised TEXT PRIMARY KEY,
    name       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hooks (
    job_id     INTEGER PRIMARY KEY,
    text       TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'extract',
    model      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """Add columns that databases created by older versions lack."""
        match_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(matches)")}
        for name, ddl in (
            ("applied_at", "TEXT"),
            ("follow_up_at", "TEXT"),
            ("status_changed_at", "TEXT"),
        ):
            if name not in match_columns:
                self.conn.execute("ALTER TABLE matches ADD COLUMN %s %s" % (name, ddl))
        job_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(jobs)")}
        for name, ddl in (("gone_at", "TEXT"), ("deadline", "TEXT")):
            if name not in job_columns:
                self.conn.execute("ALTER TABLE jobs ADD COLUMN %s %s" % (name, ddl))

    # --- writes ------------------------------------------------------
    def upsert_job(self, job: Job, visa_label: str = "unknown", visa_hits: Sequence[str] = ()) -> int:
        now = utcnow()
        fp = job.fingerprint
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO jobs
               (fingerprint, source, external_id, company, title, location, remote,
                salary, url, posted_at, description, visa_label, visa_hits,
                first_seen, last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                fp,
                job.source,
                job.external_id,
                job.company,
                job.title,
                job.location,
                1 if (job.remote is True) else (0 if job.remote is False else None),
                job.salary,
                job.url,
                job.posted_at,
                job.description,
                visa_label,
                json.dumps(list(visa_hits)),
                now,
                now,
            ),
        )
        if cur.rowcount == 0:
            # Keep the richest description we have seen, refresh the seen stamp,
            # and re-apply the visa classification (patterns may have changed).
            self.conn.execute(
                """UPDATE jobs SET last_seen = ?,
                       description = CASE WHEN length(?) > length(description)
                                          THEN ? ELSE description END,
                       url = CASE WHEN url = '' THEN ? ELSE url END,
                       visa_label = ?, visa_hits = ?, gone_at = NULL
                   WHERE fingerprint = ?""",
                (
                    now,
                    job.description,
                    job.description,
                    job.url,
                    visa_label,
                    json.dumps(list(visa_hits)),
                    fp,
                ),
            )
        row = self.conn.execute("SELECT id FROM jobs WHERE fingerprint = ?", (fp,)).fetchone()
        self.conn.commit()
        return int(row["id"])

    def record_match(
        self,
        job_id: int,
        search: str,
        score: float,
        reasons: Sequence[str],
        status: str = "new",
    ) -> None:
        self.conn.execute(
            """INSERT INTO matches (job_id, search, score, reasons, status, updated_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(job_id, search) DO UPDATE SET
                   score = excluded.score,
                   reasons = excluded.reasons,
                   updated_at = excluded.updated_at""",
            (job_id, search, float(score), json.dumps(list(reasons)), status, utcnow()),
        )
        self.conn.commit()

    def set_status(
        self,
        job_id: int,
        status: str,
        search: Optional[str] = None,
        notes: Optional[str] = None,
        follow_up_days: Optional[int] = None,
    ) -> int:
        """Move a match through the funnel and stamp the relevant dates."""
        if status not in STATUSES:
            raise ValueError("unknown status %r (valid: %s)" % (status, ", ".join(STATUSES)))
        now = utcnow()
        sets = ["status = ?", "updated_at = ?", "status_changed_at = ?"]
        params: List[Any] = [status, now, now]

        if status == "applied":
            # Keep the first application date if this is re-marked.
            sets.append("applied_at = COALESCE(applied_at, ?)")
            params.append(now)
            if follow_up_days:
                due = (
                    datetime.now(timezone.utc) + timedelta(days=int(follow_up_days))
                ).strftime("%Y-%m-%d")
                sets.append("follow_up_at = COALESCE(follow_up_at, ?)")
                params.append(due)
        elif status in ("rejected", "offer", "skipped"):
            sets.append("follow_up_at = NULL")

        if notes is not None:
            sets.append("notes = ?")
            params.append(notes)

        sql = "UPDATE matches SET " + ", ".join(sets) + " WHERE job_id = ?"
        params.append(job_id)
        if search:
            sql += " AND search = ?"
            params.append(search)
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur.rowcount

    def active_count(self, source: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE source = ? AND gone_at IS NULL", (source,)
        ).fetchone()
        return int(row["n"])

    def mark_gone(self, source: str, seen: Sequence[str], when: Optional[str] = None) -> int:
        """Flag jobs from `source` that a full-feed fetch did not return.

        Callers must only use this for sources that return their *entire* feed;
        absence from a keyword search proves nothing.
        """
        stamp = when or utcnow()
        self.conn.execute("CREATE TEMP TABLE IF NOT EXISTS _seen (fp TEXT PRIMARY KEY)")
        self.conn.execute("DELETE FROM _seen")
        if seen:
            self.conn.executemany(
                "INSERT OR IGNORE INTO _seen (fp) VALUES (?)", [(fp,) for fp in seen]
            )
        cur = self.conn.execute(
            "UPDATE jobs SET gone_at = ? WHERE source = ? AND gone_at IS NULL "
            "AND fingerprint NOT IN (SELECT fp FROM _seen)",
            (stamp, source),
        )
        self.conn.execute("DELETE FROM _seen")
        self.conn.commit()
        return cur.rowcount

    def closed_before(self, cutoff: str, include_acted: bool = False) -> List[int]:
        """Ids of jobs closed on or before `cutoff` (YYYY-MM-DD).

        By default, jobs the user has acted on are excluded so pruning cannot
        erase application history.
        """
        sql = """SELECT j.id FROM jobs j
                 WHERE j.gone_at IS NOT NULL AND substr(j.gone_at, 1, 10) <= ?"""
        if not include_acted:
            sql += """ AND NOT EXISTS (
                           SELECT 1 FROM matches m
                           WHERE m.job_id = j.id AND m.status NOT IN ('new', 'skipped'))"""
        return [int(row["id"]) for row in self.conn.execute(sql, (cutoff,))]

    def delete_jobs(self, job_ids: Sequence[int]) -> Dict[str, int]:
        """Remove jobs and their dependent rows. Returns per-table counts."""
        counts = {"jobs": 0, "matches": 0, "hooks": 0}
        ids = list(job_ids)
        for start in range(0, len(ids), 400):
            chunk = ids[start : start + 400]
            marks = ",".join("?" * len(chunk))
            counts["hooks"] += self.conn.execute(
                "DELETE FROM hooks WHERE job_id IN (%s)" % marks, chunk
            ).rowcount
            counts["matches"] += self.conn.execute(
                "DELETE FROM matches WHERE job_id IN (%s)" % marks, chunk
            ).rowcount
            counts["jobs"] += self.conn.execute(
                "DELETE FROM jobs WHERE id IN (%s)" % marks, chunk
            ).rowcount
        self.conn.commit()
        return counts

    def closed_count(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE gone_at IS NOT NULL"
        ).fetchone()
        return int(row["n"])

    def get_meta(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()

    def get_hook(self, job_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT text, source, model, created_at FROM hooks WHERE job_id = ?", (job_id,)
        ).fetchone()

    def set_hook(self, job_id: int, text: str, source: str, model: str = "") -> None:
        self.conn.execute(
            """INSERT INTO hooks (job_id, text, source, model, created_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(job_id) DO UPDATE SET
                   text = excluded.text,
                   source = excluded.source,
                   model = excluded.model,
                   created_at = excluded.created_at""",
            (job_id, text, source, model, utcnow()),
        )
        self.conn.commit()

    def hooks_for(self, job_ids: Sequence[int]) -> Dict[int, str]:
        if not job_ids:
            return {}
        marks = ",".join("?" * len(job_ids))
        rows = self.conn.execute(
            "SELECT job_id, text FROM hooks WHERE job_id IN (%s)" % marks, list(job_ids)
        )
        return {int(r["job_id"]): r["text"] for r in rows}

    def load_sponsors(self, entries: Sequence[Tuple[str, str]]) -> int:
        """Replace the sponsor register with `entries` [(name, route)]."""
        from .sponsors import normalise

        self.conn.execute("DELETE FROM sponsors")
        payload = []
        seen = set()
        for name, _route in entries:
            key = normalise(name)
            if not key or key in seen:
                continue
            seen.add(key)
            payload.append((key, name))
        self.conn.executemany(
            "INSERT INTO sponsors (normalised, name) VALUES (?, ?)", payload
        )
        self.set_meta("sponsor_norm_version", SPONSOR_NORM_VERSION)
        self.conn.commit()
        return len(payload)

    def sponsor_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM sponsors").fetchone()
        return int(row["n"])

    def sponsor_keys(self) -> set:
        """All normalised sponsor names, for fast in-process lookups."""
        return {str(row["normalised"]) for row in self.conn.execute("SELECT normalised FROM sponsors")}

    def sponsor_status(self, company: str) -> str:
        """'licensed', 'not found', or 'no register' when none was imported."""
        from .sponsors import normalise

        if self.sponsor_count() == 0:
            return "no register"
        key = normalise(company)
        if not key:
            return "not found"
        row = self.conn.execute(
            "SELECT 1 FROM sponsors WHERE normalised = ?", (key,)
        ).fetchone()
        return "licensed" if row else "not found"

    def set_description(self, job_id: int, description: str) -> None:
        """Replace a job's description. Caller commits."""
        self.conn.execute(
            "UPDATE jobs SET description = ? WHERE id = ?", (description, job_id)
        )

    def set_deadline(self, job_id: int, deadline: str) -> None:
        """Set an extracted closing date. Caller commits (rank batches)."""
        self.conn.execute("UPDATE jobs SET deadline = ? WHERE id = ?", (deadline, job_id))

    def upcoming_deadlines(self, within_days: int = 30, search: Optional[str] = None) -> List[sqlite3.Row]:
        cutoff = (datetime.now(timezone.utc) + timedelta(days=within_days)).strftime("%Y-%m-%d")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sql = """SELECT m.*, j.company, j.title, j.url, j.location, j.deadline, j.gone_at
                 FROM matches m JOIN jobs j ON j.id = m.job_id
                 WHERE j.deadline IS NOT NULL AND j.deadline != ''
                   AND j.deadline >= ? AND j.deadline <= ?
                   AND j.gone_at IS NULL
                   AND m.status NOT IN ('applied', 'rejected', 'offer', 'skipped')"""
        params: List[Any] = [today, cutoff]
        if search:
            sql += " AND m.search = ?"
            params.append(search)
        sql += " ORDER BY j.deadline"
        return list(self.conn.execute(sql, params))

    def set_salary(self, job_id: int, salary: str) -> None:
        """Set an extracted salary. Caller commits (rank batches)."""
        self.conn.execute("UPDATE jobs SET salary = ? WHERE id = ?", (salary, job_id))

    def set_visa(self, job_id: int, label: str, hits: Sequence[str]) -> None:
        """Update the stored classification. Caller commits (rank batches)."""
        self.conn.execute(
            "UPDATE jobs SET visa_label = ?, visa_hits = ? WHERE id = ?",
            (label, json.dumps(list(hits)), job_id),
        )

    def snooze(self, job_id: int, days: int, search: Optional[str] = None) -> int:
        """Push a pending follow-up `days` into the future, keeping the status."""
        due = (datetime.now(timezone.utc) + timedelta(days=max(1, int(days)))).strftime(
            "%Y-%m-%d"
        )
        sql = "UPDATE matches SET follow_up_at = ?, updated_at = ? WHERE job_id = ?"
        params: List[Any] = [due, utcnow(), job_id]
        if search:
            sql += " AND search = ?"
            params.append(search)
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur.rowcount

    def followups(self, due_by: Optional[str] = None, search: Optional[str] = None) -> List[sqlite3.Row]:
        """Applications whose follow-up date has arrived."""
        cutoff = due_by or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sql = """SELECT m.*, j.company, j.title, j.location, j.url, j.source
                 FROM matches m JOIN jobs j ON j.id = m.job_id
                 WHERE m.follow_up_at IS NOT NULL AND m.follow_up_at != ''
                   AND m.follow_up_at <= ?
                   AND m.status IN ('applied', 'replied')"""
        params: List[Any] = [cutoff]
        if search:
            sql += " AND m.search = ?"
            params.append(search)
        sql += " ORDER BY m.follow_up_at"
        return list(self.conn.execute(sql, params))

    def prune_matches(self, search: str, keep_ids: Sequence[int]) -> int:
        """Drop matches that no longer qualify but were never acted on.

        Rows the user has moved past `new` are kept: they are history.
        """
        ids = list(keep_ids)
        if ids:
            placeholders = ",".join("?" * len(ids))
            cur = self.conn.execute(
                "DELETE FROM matches WHERE search = ? AND status = 'new' "
                "AND job_id NOT IN (%s)" % placeholders,
                [search] + ids,
            )
        else:
            cur = self.conn.execute(
                "DELETE FROM matches WHERE search = ? AND status = 'new'", (search,)
            )
        self.conn.commit()
        return cur.rowcount

    # --- reads -------------------------------------------------------
    def get_job(self, job_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    def all_jobs(self) -> List[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM jobs ORDER BY id"))

    def matches_for_job(self, job_id: int) -> List[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM matches WHERE job_id = ? ORDER BY score DESC", (job_id,)
            )
        )

    def matches(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        min_score: Optional[float] = None,
        limit: Optional[int] = None,
    ) -> List[sqlite3.Row]:
        sql = """SELECT m.*, j.company, j.title, j.location, j.url, j.salary,
                        j.posted_at, j.source, j.visa_label, j.description,
                        j.remote, j.first_seen, j.gone_at, j.deadline
                 FROM matches m JOIN jobs j ON j.id = m.job_id
                 WHERE 1=1"""
        params: List[Any] = []
        if search:
            sql += " AND m.search = ?"
            params.append(search)
        if status:
            sql += " AND m.status = ?"
            params.append(status)
        if min_score is not None:
            sql += " AND m.score >= ?"
            params.append(min_score)
        sql += " ORDER BY m.score DESC"
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        return list(self.conn.execute(sql, params))

    def counts_by_status(self, search: Optional[str] = None) -> Dict[str, int]:
        sql = "SELECT status, COUNT(*) AS n FROM matches"
        params: List[Any] = []
        if search:
            sql += " WHERE search = ?"
            params.append(search)
        sql += " GROUP BY status"
        return {r["status"]: r["n"] for r in self.conn.execute(sql, params)}

    def funnel_by_source(self, search: Optional[str] = None) -> List[sqlite3.Row]:
        """Applications, replies and interviews grouped by job source."""
        sql = """SELECT j.source AS source,
                        COUNT(*) AS applied,
                        SUM(CASE WHEN m.status IN ('replied','interview','offer')
                                 THEN 1 ELSE 0 END) AS replies,
                        SUM(CASE WHEN m.status = 'interview' THEN 1 ELSE 0 END) AS interviews,
                        SUM(CASE WHEN m.status = 'offer' THEN 1 ELSE 0 END) AS offers
                 FROM matches m JOIN jobs j ON j.id = m.job_id
                 WHERE m.status IN ('applied','replied','interview','offer','rejected')"""
        params: List[Any] = []
        if search:
            sql += " AND m.search = ?"
            params.append(search)
        sql += " GROUP BY j.source ORDER BY applied DESC"
        return list(self.conn.execute(sql, params))

    def avg_days_to_reply(self, search: Optional[str] = None) -> Optional[float]:
        """Mean days from application to a positive-status change."""
        sql = """SELECT AVG(julianday(status_changed_at) - julianday(applied_at)) AS d
                 FROM matches
                 WHERE applied_at IS NOT NULL
                   AND status IN ('replied', 'interview', 'offer')"""
        params: List[Any] = []
        if search:
            sql += " AND search = ?"
            params.append(search)
        row = self.conn.execute(sql, params).fetchone()
        return float(row["d"]) if row and row["d"] is not None else None

    def counts_by_source(self) -> Dict[str, int]:
        rows = self.conn.execute(
            "SELECT source, COUNT(*) AS n FROM jobs GROUP BY source ORDER BY n DESC"
        )
        return {r["source"]: r["n"] for r in rows}

    def job_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()["n"])

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: Iterable[Any]) -> None:
        self.close()
