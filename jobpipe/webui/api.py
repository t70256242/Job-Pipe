"""JSON API behind the control panel.

Every handler validates its input and returns plain dicts. Nothing here
touches the network, a shell, or any path the client chose: files are found by
id or by a name that is sanitised and checked to live inside the project.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import tempfile
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

from .. import __version__ as JOBPIPE_VERSION
from .. import doctor as doctor_mod
from .. import resume as resume_mod
from ..config import Config, ConfigError, load_config
from ..store import STATUSES, Store
from . import yamlio
from .tasks import CATALOG, TaskError, TaskManager

import docgen  # noqa: F401  (standalone package living next to jobpipe)
from docgen import letter as letter_gen
from docgen import resume as resume_gen

MAX_JSON = 1 * 1024 * 1024
MAX_UPLOAD = 6 * 1024 * 1024
RESUME_EXT = (".md", ".txt", ".pdf", ".docx")
SECTIONS = set(doctor_mod.KNOWN_TOP_LEVEL)
TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".js", ".csv", ".html"}


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class Req:
    """What a handler may look at."""

    def __init__(self, method: str, path: str, query: Dict[str, str], body: Any, params: Tuple[str, ...]) -> None:
        self.method, self.path, self.query, self.body, self.params = method, path, query, body, params

    def obj(self) -> Dict[str, Any]:
        if not isinstance(self.body, dict):
            raise ApiError(400, "expected a JSON object")
        return self.body

    def text(self, name: str, limit: int = 200, required: bool = False, source: Optional[Dict[str, Any]] = None) -> str:
        src = source if source is not None else (self.body if isinstance(self.body, dict) else {})
        value = src.get(name)
        if value is None or value == "":
            if required:
                raise ApiError(400, "%s is required" % name)
            return ""
        if not isinstance(value, str):
            raise ApiError(400, "%s must be text" % name)
        if len(value) > limit:
            raise ApiError(400, "%s is too long (max %d characters)" % (name, limit))
        return value.strip()

    def q(self, name: str, default: str = "") -> str:
        return self.query.get(name, default)

    def qint(self, name: str, default: int, lo: int, hi: int) -> int:
        raw = self.query.get(name)
        if raw in (None, ""):
            return default
        try:
            return max(lo, min(hi, int(raw)))
        except ValueError:
            raise ApiError(400, "%s must be a number" % name)


ROUTES: List[Tuple[str, Pattern[str], Callable[["App", Req], Any]]] = []


def route(method: str, pattern: str):
    regex = re.compile("^" + pattern + "$")

    def deco(fn: Callable[["App", Req], Any]):
        ROUTES.append((method, regex, fn))
        return fn

    return deco


class App:
    """Shared state for one running control panel."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = Path(config_path).resolve()
        self.root = self.config_path.parent
        self.file = yamlio.ConfigFile(self.config_path)
        self.tasks = TaskManager(self.config_path)
        self.previews: "OrderedDict[str, Tuple[str, float]]" = OrderedDict()
        self.uploads_dir = self.root / "data" / "uploads"

    # ---------------------------------------------------------------- config
    def cfg(self) -> Config:
        try:
            return load_config(str(self.config_path))
        except ConfigError as exc:
            raise ApiError(409, "config.yaml has a problem: %s" % exc)

    def cfg_or_none(self) -> Tuple[Optional[Config], str]:
        try:
            return load_config(str(self.config_path)), ""
        except ConfigError as exc:
            return None, str(exc)

    def store(self, cfg: Config) -> Store:
        return Store(cfg.db_path)

    def inside_root(self, path: Path) -> Path:
        resolved = path.resolve()
        if self.root.resolve() not in resolved.parents and resolved != self.root.resolve():
            raise ApiError(400, "that path is outside the project")
        return resolved

    # --------------------------------------------------------------- previews
    def add_preview(self, html: str) -> str:
        now = time.time()
        for key in [k for k, (_, t) in self.previews.items() if now - t > 1800]:
            del self.previews[key]
        while len(self.previews) >= 24:
            self.previews.popitem(last=False)
        pid = secrets.token_urlsafe(12)
        self.previews[pid] = (html, now)
        return pid

    def get_preview(self, pid: str) -> Optional[str]:
        item = self.previews.get(pid)
        return item[0] if item else None

    # ---------------------------------------------------------------- uploads
    def resolve_upload(self, upload_id: str, purpose: str) -> Optional[Path]:
        if purpose != "sponsors" or not re.fullmatch(r"[a-f0-9]{16}\.csv", upload_id or ""):
            return None
        path = self.uploads_dir / upload_id
        return path if path.is_file() else None


def decode_upload(req: Req) -> Tuple[str, bytes]:
    body = req.obj()
    name = req.text("filename", 120, required=True)
    data = body.get("data")
    if not isinstance(data, str) or not data:
        raise ApiError(400, "no file data")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "file data is not valid base64")
    if len(raw) > MAX_UPLOAD:
        raise ApiError(413, "file is larger than %d MB" % (MAX_UPLOAD // (1024 * 1024)))
    if not raw:
        raise ApiError(400, "the file is empty")
    return name, raw


def safe_filename(name: str, allowed: Tuple[str, ...]) -> str:
    base = os.path.basename(name.replace("\\", "/"))
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if ext not in allowed:
        raise ApiError(400, "allowed file types: %s" % ", ".join(allowed))
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:60] or "file"
    return stem + ext


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".upload-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# =========================================================================== #
# Session / overview / health
# =========================================================================== #


@route("GET", "/api/health")
def health(app: App, req: Req) -> Any:
    cfg = app.cfg()
    with app.store(cfg) as store:
        results = doctor_mod.run(cfg, store)
    return {"checks": [{"level": lvl, "message": msg} for lvl, msg in results]}


def _detect_literal_secrets(data: Any, trail: str = "") -> List[str]:
    found: List[str] = []
    if isinstance(data, dict):
        for k, v in data.items():
            here = "%s.%s" % (trail, k) if trail else str(k)
            if isinstance(v, str) and re.search(r"(key|token|secret|password|passwd)", str(k), re.I):
                if v.strip() and not v.strip().startswith("${"):
                    found.append(here)
            else:
                found.extend(_detect_literal_secrets(v, here))
    elif isinstance(data, list):
        for i, v in enumerate(data):
            found.extend(_detect_literal_secrets(v, "%s[%d]" % (trail, i)))
    return found


def _row_job(r: Any) -> Dict[str, Any]:
    keys = r.keys()
    get = lambda k, d=None: r[k] if k in keys else d  # noqa: E731
    try:
        reasons = json.loads(get("reasons", "[]") or "[]")
    except (TypeError, ValueError):
        reasons = []
    return {
        "job_id": get("job_id", get("id")),
        "search": get("search"),
        "score": round(float(get("score", 0) or 0), 1),
        "status": get("status"),
        "company": get("company", ""),
        "title": get("title", ""),
        "location": get("location", ""),
        "url": get("url", ""),
        "salary": get("salary", ""),
        "posted_at": get("posted_at", ""),
        "source": get("source", ""),
        "visa_label": get("visa_label", "unknown"),
        "remote": bool(get("remote")) if get("remote") is not None else None,
        "first_seen": get("first_seen", ""),
        "closed": bool(get("gone_at")),
        "deadline": get("deadline") or "",
        "follow_up_at": get("follow_up_at") or "",
        "applied_at": get("applied_at") or "",
        "notes": get("notes", "") or "",
        "reasons": reasons if isinstance(reasons, list) else [],
    }


@route("GET", "/api/overview")
def overview(app: App, req: Req) -> Any:
    cfg, error = app.cfg_or_none()
    out: Dict[str, Any] = {"config_ok": cfg is not None, "config_error": error}
    if cfg is None:
        return out
    with app.store(cfg) as st:
        counts = st.counts_by_status()
        per_search = [
            {"search": r[0], "matches": r[1], "avg": round(r[2] or 0, 1), "top": round(r[3] or 0, 1)}
            for r in st.conn.execute("SELECT search, COUNT(*), AVG(score), MAX(score) FROM matches GROUP BY search ORDER BY 2 DESC")
        ]
        out.update(
            {
                "jobs": st.job_count(),
                "closed": st.closed_count(),
                "sponsors": st.sponsor_count(),
                "statuses": {s: counts.get(s, 0) for s in STATUSES},
                "total_matches": sum(counts.values()),
                "per_search": per_search,
                "sources": st.counts_by_source(),
                "funnel": [dict(r) for r in st.funnel_by_source()],
                "last_fetch": st.get_meta("last_fetch_at") or "",
                "avg_days_to_reply": st.avg_days_to_reply(),
                "followups_due": [_row_job(r) for r in st.followups()][:10],
                "deadlines": [_row_job(r) for r in st.upcoming_deadlines(30)][:10],
                "top": [_row_job(r) for r in st.matches(status="new", limit=8)],
            }
        )
    data = app.file.data()
    out["literal_secrets"] = _detect_literal_secrets(data)
    out["roles"] = [{"name": s.name, "enabled": s.enabled, "keywords": s.keywords[:6]} for s in cfg.searches]
    out["resume"] = _resume_summary(app, cfg)
    return out


# =========================================================================== #
# Config
# =========================================================================== #


@route("GET", "/api/config")
def get_config(app: App, req: Req) -> Any:
    cfg, error = app.cfg_or_none()
    return {
        "data": app.file.data(),
        "valid": cfg is not None,
        "error": error,
        "preserves_comments": yamlio.HAS_RUAMEL,
        "known_sections": sorted(SECTIONS),
        "sources_available": sorted(__import__("jobpipe.sources", fromlist=["REGISTRY"]).REGISTRY),
    }


@route("PUT", "/api/config/section")
def put_section(app: App, req: Req) -> Any:
    body = req.obj()
    name = req.text("name", 30, required=True)
    if name not in SECTIONS:
        raise ApiError(400, "unknown section '%s'" % name)
    if "value" not in body:
        raise ApiError(400, "value is required")
    try:
        cfg, preserved = app.file.set_section(name, body["value"])
    except yamlio.ConfigWriteError as exc:
        raise ApiError(422, str(exc))
    warnings = [{"level": lvl, "message": msg} for lvl, msg in doctor_mod.schema_checks(cfg) + doctor_mod.profile_checks(cfg) if lvl in ("warn", "WARN", "fail", "FAIL")]
    return {"ok": True, "comments_preserved": preserved, "warnings": warnings}


@route("GET", "/api/config/raw")
def get_raw(app: App, req: Req) -> Any:
    return {"text": app.file.read_text(), "backups": app.file.list_backups()}


@route("PUT", "/api/config/raw")
def put_raw(app: App, req: Req) -> Any:
    text = req.text("text", 512 * 1024, required=True)
    try:
        app.file.write_text(text)
    except yamlio.ConfigWriteError as exc:
        raise ApiError(422, str(exc))
    return {"ok": True, "backups": app.file.list_backups()}


@route("POST", "/api/config/restore")
def restore(app: App, req: Req) -> Any:
    try:
        app.file.restore(req.text("name", 80, required=True))
    except yamlio.ConfigWriteError as exc:
        raise ApiError(422, str(exc))
    return {"ok": True}


@route("GET", "/api/secrets")
def get_secrets(app: App, req: Req) -> Any:
    wanted = yamlio.referenced_env_names(app.file.read_text())
    suggestions = ["OPENAI_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY", "USAJOBS_API_KEY", "USAJOBS_EMAIL"]
    names = sorted(set(wanted) | set(suggestions))
    status = {s["name"]: s for s in yamlio.env_status(app.root / ".env", names)}
    return {"secrets": [status.get(n, {"name": n, "set": False, "referenced": n in wanted}) for n in names]}


@route("PUT", "/api/secrets")
def put_secrets(app: App, req: Req) -> Any:
    body = req.obj()
    updates = body.get("values")
    if not isinstance(updates, dict) or not updates or len(updates) > 20:
        raise ApiError(400, "values must be an object with 1-20 entries")
    clean: Dict[str, Optional[str]] = {}
    for key, value in updates.items():
        if value is not None and not isinstance(value, str):
            raise ApiError(400, "secret values must be text")
        clean[str(key)] = value
    try:
        yamlio.write_env(app.root / ".env", clean)
    except yamlio.ConfigWriteError as exc:
        raise ApiError(422, str(exc))
    return {"ok": True}


# =========================================================================== #
# Jobs
# =========================================================================== #

SORTS = {"score": "score", "posted": "posted_at", "company": "company", "first_seen": "first_seen", "deadline": "deadline"}


@route("GET", "/api/jobs")
def list_jobs(app: App, req: Req) -> Any:
    cfg = app.cfg()
    search, status = req.q("search"), req.q("status")
    if search and search not in [s.name for s in cfg.searches]:
        raise ApiError(400, "unknown role")
    if status and status not in STATUSES:
        raise ApiError(400, "unknown status")
    min_score = req.qint("min_score", 0, 0, 100)
    limit, offset = req.qint("limit", 50, 1, 200), req.qint("offset", 0, 0, 100000)
    visa, source = req.q("visa"), req.q("source")
    text = req.q("q").strip().lower()[:80]
    show_closed = req.q("closed") == "1"
    sort = SORTS.get(req.q("sort", "score"), "score")
    descending = req.q("dir", "desc") != "asc"
    remote_only = req.q("remote") == "1"

    with app.store(cfg) as st:
        rows = [_row_job(r) for r in st.matches(search or None, status or None, float(min_score) if min_score else None)]
        facets = {"sources": sorted({r["source"] for r in rows}), "visa": sorted({r["visa_label"] for r in rows})}
    if not show_closed:
        rows = [r for r in rows if not r["closed"]]
    if visa:
        rows = [r for r in rows if r["visa_label"] == visa]
    if source:
        rows = [r for r in rows if r["source"] == source]
    if remote_only:
        rows = [r for r in rows if r["remote"]]
    if text:
        rows = [r for r in rows if text in (r["company"] + " " + r["title"] + " " + r["location"]).lower()]
    rows.sort(key=lambda r: (r[sort] is None or r[sort] == "", r[sort]) if sort != "score" else r["score"], reverse=descending)
    total = len(rows)
    return {"total": total, "offset": offset, "limit": limit, "jobs": rows[offset : offset + limit], "facets": facets}


def _packet_files(cfg: Config, job_id: int, search: str) -> List[Dict[str, Any]]:
    base = cfg.out_dir / "packets" / search
    if not base.is_dir():
        return []
    prefix = "%04d-" % job_id
    files: List[Dict[str, Any]] = []
    for folder in base.iterdir():
        if folder.is_dir() and folder.name.startswith(prefix):
            for f in sorted(folder.iterdir()):
                if f.is_file():
                    files.append({"name": f.name, "path": str(f.relative_to(cfg.out_dir)).replace("\\", "/"), "bytes": f.stat().st_size})
    return files


@route("GET", r"/api/jobs/(\d+)")
def job_detail(app: App, req: Req) -> Any:
    cfg = app.cfg()
    job_id = int(req.params[0])
    with app.store(cfg) as st:
        job = st.get_job(job_id)
        if job is None:
            raise ApiError(404, "no such job")
        matches = [_row_job(dict_row(job, m)) for m in st.matches_for_job(job_id)]
        hook = st.get_hook(job_id)
        try:
            hits = json.loads(job["visa_hits"] or "[]")
        except (TypeError, ValueError):
            hits = []
    description = (job["description"] or "")[:20000]
    search = req.q("search") or (matches[0]["search"] if matches else "")
    return {
        "job_id": job_id,
        "company": job["company"],
        "title": job["title"],
        "location": job["location"],
        "url": job["url"],
        "salary": job["salary"],
        "source": job["source"],
        "posted_at": job["posted_at"],
        "deadline": job["deadline"] or "",
        "closed": bool(job["gone_at"]),
        "visa_label": job["visa_label"],
        "visa_hits": hits if isinstance(hits, list) else [],
        "description": description,
        "matches": matches,
        "hook": hook["text"] if hook else "",
        "packet_files": _packet_files(cfg, job_id, search) if search else [],
    }


def dict_row(job: Any, match: Any) -> Any:
    """A match row enriched with its job's columns, shaped like st.matches()."""
    merged: Dict[str, Any] = {k: match[k] for k in match.keys()}
    for k in ("company", "title", "location", "url", "salary", "posted_at", "source", "visa_label", "remote", "first_seen", "gone_at", "deadline"):
        merged[k] = job[k]
    return _DictRow(merged)


class _DictRow:
    def __init__(self, data: Dict[str, Any]) -> None:
        self._d = data

    def keys(self) -> List[str]:
        return list(self._d.keys())

    def __getitem__(self, k: str) -> Any:
        return self._d[k]


def _check_search(cfg: Config, name: str) -> str:
    if name and name not in [s.name for s in cfg.searches]:
        raise ApiError(400, "unknown role")
    return name


@route("POST", r"/api/jobs/(\d+)/status")
def set_status(app: App, req: Req) -> Any:
    cfg = app.cfg()
    job_id = int(req.params[0])
    body = req.obj()
    status = req.text("status", 30, required=True)
    if status not in STATUSES:
        raise ApiError(400, "unknown status")
    search = _check_search(cfg, req.text("search", 120))
    notes = body.get("notes")
    if notes is not None and (not isinstance(notes, str) or len(notes) > 4000):
        raise ApiError(400, "notes must be text under 4000 characters")
    from ..cli import _follow_up_days  # same default the command line uses

    days = 0 if body.get("no_followup") else _follow_up_days(cfg)
    deadline = req.text("deadline", 10)
    if deadline and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline):
        raise ApiError(400, "deadline must look like 2026-12-31")
    with app.store(cfg) as st:
        changed = st.set_status(job_id, status, search or None, notes, follow_up_days=days)
        if not changed:
            raise ApiError(404, "no match row for that job")
        if deadline:
            st.set_deadline(job_id, deadline)
            st.conn.commit()
    return {"ok": True, "changed": changed}


@route("POST", r"/api/jobs/(\d+)/snooze")
def snooze(app: App, req: Req) -> Any:
    cfg = app.cfg()
    days = req.obj().get("days", 7)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 365:
        raise ApiError(400, "days must be 1-365")
    search = _check_search(cfg, req.text("search", 120))
    with app.store(cfg) as st:
        if not st.snooze(int(req.params[0]), days, search or None):
            raise ApiError(404, "no match row for that job")
    return {"ok": True}


# =========================================================================== #
# Tasks
# =========================================================================== #


@route("GET", "/api/tasks/catalog")
def task_catalog(app: App, req: Req) -> Any:
    from ..sources import REGISTRY

    cfg, _ = app.cfg_or_none()
    return {"catalog": app.tasks.catalog(cfg, sorted(REGISTRY)), "recent": app.tasks.recent()}


@route("POST", "/api/tasks")
def start_task(app: App, req: Req) -> Any:
    body = req.obj()
    command = req.text("command", 40, required=True)
    if command not in CATALOG:
        raise ApiError(400, "unknown command")
    cfg, _ = app.cfg_or_none()
    try:
        task = app.tasks.start(command, body.get("params") or {}, cfg, app.resolve_upload)
    except TaskError as exc:
        raise ApiError(409 if "still running" in str(exc) else 400, str(exc))
    return task.view()


@route("GET", r"/api/tasks/([A-Za-z0-9_-]{6,20})")
def task_status(app: App, req: Req) -> Any:
    task = app.tasks.get(req.params[0])
    if task is None:
        raise ApiError(404, "unknown task")
    return task.view(req.qint("since", 0, 0, 100000))


@route("POST", r"/api/tasks/([A-Za-z0-9_-]{6,20})/cancel")
def task_cancel(app: App, req: Req) -> Any:
    return {"ok": app.tasks.cancel(req.params[0])}


# =========================================================================== #
# Uploads and files
# =========================================================================== #


@route("POST", "/api/uploads/sponsors")
def upload_sponsors(app: App, req: Req) -> Any:
    name, raw = decode_upload(req)
    safe_filename(name, (".csv",))
    try:
        raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ApiError(400, "that file is not UTF-8 text; export the register as CSV")
    upload_id = secrets.token_hex(8) + ".csv"
    atomic_write(app.uploads_dir / upload_id, raw)
    return {"id": upload_id, "bytes": len(raw)}


@route("GET", "/api/files")
def list_files(app: App, req: Req) -> Any:
    cfg = app.cfg()
    out = cfg.out_dir
    files: List[Dict[str, Any]] = []
    if out.is_dir():
        for p in out.rglob("*"):
            if p.is_file() and not p.name.startswith(".") and len(files) < 800:
                st = p.stat()
                files.append({"path": str(p.relative_to(out)).replace("\\", "/"), "bytes": st.st_size, "modified": st.st_mtime})
    files.sort(key=lambda f: -f["modified"])
    return {"files": files[:400]}


def read_out_file(app: App, rel: str) -> Tuple[Path, str]:
    cfg = app.cfg()
    if not rel or "\x00" in rel or len(rel) > 300:
        raise ApiError(400, "bad path")
    base = cfg.out_dir.resolve()
    target = (base / rel).resolve()
    if base not in target.parents:
        raise ApiError(400, "that file is outside the output folder")
    if not target.is_file():
        raise ApiError(404, "no such file")
    if target.suffix.lower() not in TEXT_EXT and not target.name.endswith(".user.js"):
        raise ApiError(415, "this file type cannot be opened here")
    if target.stat().st_size > 2 * 1024 * 1024:
        raise ApiError(413, "file is too large to open here")
    return target, target.read_text(encoding="utf-8", errors="replace")


@route("GET", "/api/files/content")
def file_content(app: App, req: Req) -> Any:
    target, text = read_out_file(app, req.q("path"))
    return {"name": target.name, "text": text}


# =========================================================================== #
# Resume
# =========================================================================== #


def _resume_summary(app: App, cfg: Config) -> Dict[str, Any]:
    rel = str(cfg.profile.get("resume") or "").strip()
    info: Dict[str, Any] = {"path": rel, "exists": False, "skills": [], "chars": 0, "problem": "", "unbacked": []}
    if not rel:
        return info
    path = cfg.resolve(rel)
    info["exists"] = path.is_file()
    if not info["exists"]:
        info["problem"] = "The file named in profile.resume was not found."
        return info
    try:
        text = resume_mod.read_text(path)
        info["chars"] = len(text)
        info["skills"] = resume_mod.skills_from_file(path, cfg)
        lowered = text.lower()
        info["unbacked"] = [str(s) for s in (cfg.profile.get("skills") or []) if str(s).strip() and not resume_mod._term_present(lowered, str(s).strip())]
    except resume_mod.ResumeError as exc:
        info["problem"] = str(exc)
    return info


@route("GET", "/api/resume")
def get_resume(app: App, req: Req) -> Any:
    cfg = app.cfg()
    info = _resume_summary(app, cfg)
    preview = ""
    rel = info["path"]
    if rel and info["exists"] and not info["problem"]:
        preview = resume_mod.read_text(cfg.resolve(rel))[:8000]
    data_path = app.root / "profiles" / "resume_data.json"
    builder = None
    if data_path.is_file():
        try:
            builder = resume_gen.normalize(json.loads(data_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            builder = None
    files = sorted(p.name for p in (app.root / "profiles").glob("*") if p.is_file() and p.suffix.lower() in RESUME_EXT)
    return {"resume": info, "preview": preview, "builder": builder, "files": files, "sample": resume_gen.SAMPLE, "templates": list(resume_gen.TEMPLATES)}


def _set_active_resume(app: App, rel: str) -> None:
    data = app.file.data()
    profile = dict(data.get("profile") or {})
    profile["resume"] = rel
    try:
        app.file.set_section("profile", profile)
    except yamlio.ConfigWriteError as exc:
        raise ApiError(422, str(exc))


@route("POST", "/api/resume/upload")
def upload_resume(app: App, req: Req) -> Any:
    name, raw = decode_upload(req)
    safe = safe_filename(name, RESUME_EXT)
    target = app.root / "profiles" / safe
    atomic_write(target, raw)
    warning = ""
    cfg = app.cfg()
    try:
        resume_mod.read_text(target)
    except resume_mod.ResumeError as exc:
        warning = str(exc)
    if req.obj().get("set_active"):
        _set_active_resume(app, "profiles/" + safe)
    return {"ok": True, "path": "profiles/" + safe, "warning": warning, "active": bool(req.obj().get("set_active")), "name": cfg.profile.get("name", "")}


@route("POST", "/api/resume/active")
def set_active(app: App, req: Req) -> Any:
    name = os.path.basename(req.text("name", 120, required=True))
    path = app.root / "profiles" / name
    if path.suffix.lower() not in RESUME_EXT or not path.is_file():
        raise ApiError(404, "that resume file is not in profiles/")
    _set_active_resume(app, "profiles/" + name)
    return {"ok": True}


@route("PUT", "/api/resume/builder")
def save_builder(app: App, req: Req) -> Any:
    data = resume_gen.normalize(req.obj().get("data"))
    atomic_write(app.root / "profiles" / "resume_data.json", (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return {"ok": True, "problems": resume_gen.validate(data), "data": data}


def _job_text(app: App, cfg: Config, req: Req) -> str:
    body = req.obj()
    job_id = body.get("job_id")
    if isinstance(job_id, int) and not isinstance(job_id, bool):
        with app.store(cfg) as st:
            job = st.get_job(job_id)
        if job is None:
            raise ApiError(404, "no such job")
        return "%s\n%s" % (job["title"], job["description"] or "")
    return req.text("job_text", 20000)


@route("POST", "/api/resume/builder/render")
def render_builder(app: App, req: Req) -> Any:
    body = req.obj()
    fmt = req.text("format", 10) or "html"
    template = req.text("template", 20) or "classic"
    if fmt not in resume_gen.FORMATS:
        raise ApiError(400, "format must be one of: %s" % ", ".join(resume_gen.FORMATS))
    if template not in resume_gen.TEMPLATES:
        raise ApiError(400, "unknown template")
    data = resume_gen.normalize(body.get("data"))
    report = None
    job_text = _job_text(app, app.cfg(), req) if (body.get("job_id") or body.get("job_text")) else ""
    if job_text.strip():
        data, report = resume_gen.tailor(data, job_text)
    content = resume_gen.render(data, fmt, template)
    preview = app.add_preview(resume_gen.render(data, "html", template))
    return {"content": content, "preview_url": "/preview/" + preview, "problems": resume_gen.validate(data), "report": report, "data": data}


@route("POST", "/api/resume/builder/apply")
def apply_builder(app: App, req: Req) -> Any:
    data = resume_gen.normalize(req.obj().get("data"))
    if not data["basics"]["name"]:
        raise ApiError(400, "add your name before using this as your active resume")
    atomic_write(app.root / "profiles" / "resume_data.json", (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    atomic_write(app.root / "profiles" / "resume_built.md", resume_gen.render(data, "md").encode("utf-8"))
    _set_active_resume(app, "profiles/resume_built.md")
    return {"ok": True, "path": "profiles/resume_built.md"}


@route("POST", "/api/resume/builder/import")
def import_builder(app: App, req: Req) -> Any:
    text = req.text("text", 200000)
    if not text:
        cfg = app.cfg()
        rel = str(cfg.profile.get("resume") or "").strip()
        if not rel:
            raise ApiError(400, "paste your resume text, or set an active resume first")
        try:
            text = resume_mod.read_text(cfg.resolve(rel))
        except resume_mod.ResumeError as exc:
            raise ApiError(422, str(exc))
    data = resume_gen.from_text(text)
    return {"data": data, "problems": resume_gen.validate(data), "note": "Imported by best-effort parsing. Check every section before using it."}


# =========================================================================== #
# Cover letters
# =========================================================================== #


def _backed_skills(app: App, cfg: Config) -> List[str]:
    """Skills the resume actually supports (plus ones you listed if no resume)."""
    explicit = [str(s).strip() for s in (cfg.profile.get("skills") or []) if str(s).strip()]
    rel = str(cfg.profile.get("resume") or "").strip()
    if not rel:
        return explicit
    path = cfg.resolve(rel)
    try:
        text = resume_mod.read_text(path)
    except resume_mod.ResumeError:
        return explicit
    lowered = text.lower()
    out = [resume_mod.display_skill(s) for s in resume_mod.skills_from_file(path, cfg)]
    known = {s.lower() for s in out}
    for s in explicit:
        if s.lower() not in known and resume_mod._term_present(lowered, s):
            out.append(resume_mod.display_skill(s))
            known.add(s.lower())
    return out


@route("GET", "/api/letter/prefill")
def letter_prefill(app: App, req: Req) -> Any:
    cfg = app.cfg()
    p = cfg.profile
    out: Dict[str, Any] = {
        "sender": {
            "name": "" if str(p.get("name", "")).strip() in ("", "Your Name") else str(p.get("name")),
            "email": "" if str(p.get("email", "")).strip() in ("", "you@example.com") else str(p.get("email")),
            "phone": str(p.get("phone") or ""),
            "location": "",
            "links": [str(x) for x in (p.get("links") or [])][:4],
        },
        "recipient": {"name": "", "company": "", "address": ""},
        "job": {"title": "", "location": "", "description": ""},
        "tone": "warm",
        "length": "standard",
        "years": "",
        "skills": _backed_skills(app, cfg),
        "achievements": [],
        "motivation": "",
        "availability": "",
        "visa": {"include": False, "needs_sponsorship": False, "statement": ""},
        "date": "",
    }
    job_id = req.q("job_id")
    if job_id.isdigit():
        with app.store(cfg) as st:
            job = st.get_job(int(job_id))
            if job is None:
                raise ApiError(404, "no such job")
        out["recipient"]["company"] = job["company"]
        out["job"] = {"title": job["title"], "location": job["location"], "description": (job["description"] or "")[:20000]}
        search = req.q("search")
        if search:
            _check_search(cfg, search)
            vr = cfg.search(search).visa
            out["visa"]["needs_sponsorship"] = bool(vr.needs_sponsorship)
            out["visa"]["include"] = bool(vr.needs_sponsorship and job["visa_label"] in ("sponsors",))
    return out


@route("POST", "/api/letter/generate")
def letter_generate(app: App, req: Req) -> Any:
    body = req.obj()
    result = letter_gen.generate(body.get("input"), placeholders=body.get("placeholders", True) is not False)
    preview = app.add_preview(result["html"])
    return {
        "subject": result["subject"],
        "text": result["text"],
        "markdown": result["markdown"],
        "html": result["html"],
        "matched_skills": result["matched_skills"],
        "job_terms_missing": result["job_terms_missing"],
        "word_count": result["word_count"],
        "warnings": result["warnings"],
        "preview_url": "/preview/" + preview,
    }


@route("POST", "/api/letter/save")
def letter_save(app: App, req: Req) -> Any:
    cfg = app.cfg()
    body = req.obj()
    fmt = req.text("format", 8) or "md"
    if fmt not in ("txt", "md", "html"):
        raise ApiError(400, "format must be txt, md or html")
    result = letter_gen.generate(body.get("input"))
    name = re.sub(r"[^a-z0-9]+", "-", ("%s-%s" % (result["subject"], time.strftime("%Y%m%d-%H%M%S"))).lower()).strip("-")[:90] or "letter"
    target = cfg.out_dir / "letters" / ("%s.%s" % (name, fmt))
    atomic_write(target, letter_gen.render(result, fmt).encode("utf-8"))
    return {"ok": True, "path": str(target.relative_to(cfg.out_dir)).replace("\\", "/")}


@route("GET", "/api/about")
def about(app: App, req: Req) -> Any:
    return {"version": JOBPIPE_VERSION, "docgen": docgen.__version__, "root": app.root.name, "comments_preserved": yamlio.HAS_RUAMEL, "statuses": STATUSES}


def dispatch(app: App, method: str, path: str, query: Dict[str, str], body: Any) -> Any:
    matched_path = False
    for m, regex, fn in ROUTES:
        found = regex.match(path)
        if found:
            matched_path = True
            if m == method:
                return fn(app, Req(method, path, query, body, found.groups()))
    if matched_path:
        raise ApiError(405, "method not allowed")
    raise ApiError(404, "not found")
