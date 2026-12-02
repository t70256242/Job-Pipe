"""Run jobpipe commands for the control panel, safely.

Only commands in CATALOG can run. Parameters are validated against a typed
schema, and the command line is built as an argument list (never a shell
string). One task runs at a time because they share one SQLite database.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import Config

MAX_OUTPUT_LINES = 3000
MAX_LINE_CHARS = 600
TASK_TIMEOUT_SECONDS = 45 * 60
KEEP_TASKS = 25
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9._:/,@-]{1,200}$")


def _p(name: str, type_: str, label: str, **kw: Any) -> Dict[str, Any]:
    d = {"name": name, "type": type_, "label": label}
    d.update(kw)
    return d


SEARCH = lambda: _p("search", "search", "Role (search)", flag="--search", help="Leave empty for every active role")  # noqa: E731

# group: where the card appears. danger: needs an explicit confirmation.
CATALOG: "OrderedDict[str, Dict[str, Any]]" = OrderedDict(
    [
        ("daily", {"group": "Run", "label": "Daily run", "help": "Fetch, rank, write hooks and report in one go.", "params": [_p("no_fetch", "bool", "Skip the network fetch", flag="--no-fetch")]}),
        ("fetch", {"group": "Run", "label": "Fetch listings", "help": "Pull listings from every enabled source.", "params": [SEARCH(), _p("source", "source", "Only this source", flag="--source")]}),
        ("rank", {"group": "Run", "label": "Rank matches", "help": "Filter, score and store matches against your resume.", "params": [SEARCH(), _p("min_score", "float", "Drop below score", flag="--min-score", min=0, max=100)]}),
        ("enrich", {"group": "Run", "label": "Fetch missing descriptions", "help": "Download full descriptions for matched postings that lack one.", "params": [SEARCH(), _p("top", "int", "Per role", flag="--top", min=1, max=500, default=25)]}),
        ("hooks", {"group": "Write", "label": "Cover-letter hooks", "help": "Generate the opening line for each job.", "params": [SEARCH(), _p("top", "int", "How many", flag="--top", min=1, max=500), _p("refresh", "bool", "Replace existing hooks", flag="--refresh"), _p("llm", "bool", "Force an LLM call", flag="--llm"), _p("dry_run", "bool", "Preview only", flag="--dry-run")]}),
        ("packets", {"group": "Write", "label": "Application packets", "help": "Cover letter, CV brief and checklist per job.", "params": [SEARCH(), _p("top", "int", "How many", flag="--top", min=1, max=500), _p("min_score", "float", "Minimum score", flag="--min-score", min=0, max=100)]}),
        ("shortlist", {"group": "Write", "label": "Shortlist file", "help": "One Markdown file to review the best roles.", "params": [SEARCH(), _p("top", "int", "Per role", flag="--top", min=1, max=200, default=20), _p("min_score", "float", "Minimum score", flag="--min-score", min=0, max=100)]}),
        ("brief", {"group": "Write", "label": "CV tailoring brief", "help": "What to emphasise on your CV for one job.", "params": [_p("job_id", "int", "Job id", positional=True, required=True, min=1), SEARCH()]}),
        ("assist", {"group": "Write", "label": "Browser fill script", "help": "A userscript that fills one application form.", "params": [_p("job_id", "int", "Job id", positional=True, required=True, min=1), SEARCH()]}),
        ("report", {"group": "Insight", "label": "Funnel report", "help": "Applications, replies and source statistics.", "params": [SEARCH()]}),
        ("next", {"group": "Insight", "label": "Best next roles", "help": "Top roles you have not acted on.", "params": [SEARCH(), _p("limit", "int", "How many", flag="--limit", min=1, max=100, default=5)]}),
        ("followups", {"group": "Insight", "label": "Follow-ups due", "help": "Applications whose follow-up date has arrived.", "params": [SEARCH(), _p("before", "date", "Look ahead to", flag="--before")]}),
        ("deadlines", {"group": "Insight", "label": "Closing soon", "help": "Roles about to close that you have not applied to.", "params": [SEARCH(), _p("days", "int", "Within days", flag="--days", min=1, max=365, default=30)]}),
        ("doctor", {"group": "Health", "label": "Doctor", "help": "Check config, sources, data quality and pipeline state.", "params": []}),
        ("validate", {"group": "Health", "label": "Validate sources", "help": "Check that configured board tokens resolve.", "params": [_p("probe", "token", "Extra tokens to test", flag="--probe", help="e.g. greenhouse:checkout.com,lever:spotify")]}),
        ("discover", {"group": "Health", "label": "Find Workday site", "help": "Work out the Workday tenant/site behind a careers URL.", "params": [_p("url", "url", "Careers or job URL", positional=True, required=True), _p("probe", "bool", "Check it now", flag="--probe")]}),
        ("resume", {"group": "Health", "label": "Parse resume", "help": "Show the skills found in your active resume.", "params": []}),
        ("sources", {"group": "Health", "label": "List sources", "help": "Configured sources and their state.", "params": []}),
        ("searches", {"group": "Health", "label": "List roles", "help": "Every role defined in config.yaml.", "params": []}),
        ("import-sponsors", {"group": "Data", "label": "Import sponsor register", "help": "Load the government sponsor CSV (upload it first).", "params": [_p("path", "upload", "Register CSV", positional=True, required=True, purpose="sponsors")]}),
        ("demo", {"group": "Data", "label": "Seed demo jobs", "help": "Add sample jobs to try the pipeline offline.", "params": []}),
        ("reopen", {"group": "Data", "label": "Reopen closed jobs", "help": "Clear the no-longer-listed flag.", "params": [_p("source", "source", "Only this source", flag="--source"), _p("all", "bool", "Every closed job", flag="--all")]}),
        ("prune", {"group": "Data", "label": "Prune closed listings", "help": "Delete long-closed listings.", "danger": True, "params": [_p("days", "int", "Retain this many days", flag="--days", min=0, max=3650), _p("include_acted", "bool", "Also jobs I applied to", flag="--include-acted"), _p("dry_run", "bool", "Preview only", flag="--dry-run")]}),
        ("reset", {"group": "Data", "label": "Delete jobs", "help": "Remove jobs (and matches) from one source, or everything.", "danger": True, "params": [_p("source", "source", "Source", flag="--source", default="demo"), _p("all", "bool", "Wipe EVERYTHING", flag="--all")]}),
    ]
)


class TaskError(ValueError):
    pass


class Task:
    def __init__(self, command: str, display: str) -> None:
        self.id = secrets.token_urlsafe(8)
        self.command = command
        self.display = display
        self.status = "running"
        self.started = time.time()
        self.ended: Optional[float] = None
        self.returncode: Optional[int] = None
        self.lines: List[str] = []
        self.truncated = False
        self.proc: Optional[subprocess.Popen] = None
        self.cancelled = False

    def view(self, since: int = 0) -> Dict[str, Any]:
        return {
            "id": self.id,
            "command": self.command,
            "display": self.display,
            "status": self.status,
            "returncode": self.returncode,
            "started": self.started,
            "ended": self.ended,
            "lines": self.lines[since:],
            "next": len(self.lines),
            "truncated": self.truncated,
        }


class TaskManager:
    def __init__(self, config_path: Path) -> None:
        self.config_path = Path(config_path).resolve()
        self.root = self.config_path.parent
        self.tasks: "OrderedDict[str, Task]" = OrderedDict()
        self.lock = threading.Lock()

    # ------------------------------------------------------------ catalog
    def catalog(self, cfg: Optional[Config], source_names: List[str]) -> List[Dict[str, Any]]:
        out = []
        for name, spec in CATALOG.items():
            params = []
            for prm in spec["params"]:
                prm = dict(prm)
                if prm["type"] == "search":
                    prm["choices"] = [s.name for s in cfg.searches] if cfg else []
                elif prm["type"] == "source":
                    prm["choices"] = source_names
                params.append(prm)
            out.append({"command": name, "group": spec["group"], "label": spec["label"], "help": spec["help"], "danger": bool(spec.get("danger")), "params": params})
        return out

    # --------------------------------------------------------------- build
    def build_argv(self, command: str, params: Dict[str, Any], cfg: Optional[Config], upload_resolver) -> List[str]:
        spec = CATALOG.get(command)
        if spec is None:
            raise TaskError("unknown command")
        if not isinstance(params, dict):
            raise TaskError("params must be an object")
        known = {p["name"] for p in spec["params"]}
        extra = set(params) - known - {"confirm"}
        if extra:
            raise TaskError("unknown parameter: %s" % ", ".join(sorted(extra)))
        if spec.get("danger") and params.get("confirm") is not True:
            raise TaskError("this action deletes data; confirm it first")

        flags: List[str] = []
        positionals: List[str] = []
        for prm in spec["params"]:
            name, kind = prm["name"], prm["type"]
            raw = params.get(name)
            empty = raw is None or raw == "" or raw is False
            if empty:
                if prm.get("required"):
                    raise TaskError("%s is required" % prm["label"])
                continue
            if kind == "bool":
                if raw is not True:
                    raise TaskError("%s must be true or false" % prm["label"])
                flags.append(prm["flag"])
                continue
            if kind in ("int", "float"):
                try:
                    num = int(raw) if kind == "int" else float(raw)
                except (TypeError, ValueError):
                    raise TaskError("%s must be a number" % prm["label"])
                if isinstance(raw, bool) or num != num:
                    raise TaskError("%s must be a number" % prm["label"])
                if num < prm.get("min", -10**9) or num > prm.get("max", 10**9):
                    raise TaskError("%s must be between %s and %s" % (prm["label"], prm.get("min"), prm.get("max")))
                value = str(num)
            elif kind == "search":
                value = str(raw)
                if cfg is None or value not in [s.name for s in cfg.searches]:
                    raise TaskError("unknown role: %s" % value[:60])
            elif kind == "source":
                from ..sources import REGISTRY

                value = str(raw)
                if value not in REGISTRY:
                    raise TaskError("unknown source: %s" % value[:40])
            elif kind == "date":
                value = str(raw)
                if not DATE_RE.match(value):
                    raise TaskError("%s must look like 2026-12-31" % prm["label"])
            elif kind == "token":
                value = str(raw)
                if not TOKEN_RE.match(value):
                    raise TaskError("%s has characters that are not allowed" % prm["label"])
            elif kind == "url":
                value = str(raw).strip()
                if not re.match(r"^https?://[^\s]{4,500}$", value):
                    raise TaskError("enter a full http(s) URL")
            elif kind == "upload":
                resolved = upload_resolver(str(raw), prm.get("purpose", ""))
                if resolved is None:
                    raise TaskError("upload not found; upload the file again")
                value = str(resolved)
            else:  # pragma: no cover
                raise TaskError("unsupported parameter type")
            if value.startswith("-"):
                raise TaskError("%s cannot start with '-'" % prm["label"])
            if prm.get("positional"):
                positionals.append(value)
            else:
                flags.extend([prm["flag"], value])
        return [sys.executable, "-m", "jobpipe", "--config", str(self.config_path), command] + flags + positionals

    # ---------------------------------------------------------------- run
    def running(self) -> Optional[Task]:
        for t in self.tasks.values():
            if t.status == "running":
                return t
        return None

    def start(self, command: str, params: Dict[str, Any], cfg: Optional[Config], upload_resolver) -> Task:
        with self.lock:
            busy = self.running()
            if busy is not None:
                raise TaskError("'%s' is still running; wait for it or cancel it" % busy.command)
            argv = self.build_argv(command, params, cfg, upload_resolver)
            display = "jobpipe " + " ".join(a if " " not in a else repr(a) for a in argv[argv.index(command):])
            task = Task(command, display)
            env = dict(os.environ)
            env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"})
            try:
                task.proc = subprocess.Popen(
                    argv,
                    cwd=str(self.root),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    shell=False,
                )
            except OSError as exc:
                raise TaskError("could not start: %s" % exc)
            self.tasks[task.id] = task
            while len(self.tasks) > KEEP_TASKS:
                oldest = next(iter(self.tasks))
                if self.tasks[oldest].status == "running":
                    break
                del self.tasks[oldest]
        threading.Thread(target=self._pump, args=(task,), daemon=True).start()
        threading.Thread(target=self._watchdog, args=(task,), daemon=True).start()
        return task

    def _pump(self, task: Task) -> None:
        assert task.proc is not None and task.proc.stdout is not None
        try:
            for raw in iter(task.proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if len(task.lines) >= MAX_OUTPUT_LINES:
                    task.truncated = True
                    continue
                task.lines.append(line[:MAX_LINE_CHARS])
        finally:
            code = task.proc.wait()
            task.returncode = code
            task.ended = time.time()
            task.status = "cancelled" if task.cancelled else ("done" if code == 0 else "failed")

    def _watchdog(self, task: Task) -> None:
        deadline = task.started + TASK_TIMEOUT_SECONDS
        while task.status == "running" and time.time() < deadline:
            time.sleep(2)
        if task.status == "running":
            self.cancel(task.id)

    def cancel(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if task is None or task.status != "running" or task.proc is None:
            return False
        task.cancelled = True
        try:
            task.proc.terminate()
            threading.Timer(5, lambda: task.proc and task.proc.poll() is None and task.proc.kill()).start()
        except OSError:
            return False
        return True

    def get(self, task_id: str) -> Optional[Task]:
        return self.tasks.get(task_id)

    def recent(self) -> List[Dict[str, Any]]:
        return [{"id": t.id, "command": t.command, "display": t.display, "status": t.status, "started": t.started, "ended": t.ended} for t in reversed(self.tasks.values())]
