"""A deliberately small, locked-down HTTP server for the control panel.

Threat model: this runs on your own machine and edits your files, so the main
risks are (1) another website in your browser talking to it, (2) another
program or user on the machine reaching it, and (3) hostile text from job
adverts running as script in the page. Defences:

* binds to loopback only; the Host header must be the exact loopback address
  and port (defeats DNS rebinding);
* a random single-use launch token is exchanged for an HttpOnly,
  SameSite=Strict session cookie, so only the browser you launched is let in;
* every state-changing request needs a per-session CSRF header, a same-origin
  Origin header and a JSON content type (all three fail for cross-site forms);
* a strict Content-Security-Policy (no inline script, no remote anything) and
  the front-end never uses innerHTML, so third-party text cannot become code;
* request bodies are size-limited, rate-limited per session, and paths are
  looked up in a fixed table (static files) or validated (everything else);
* generated documents are served from a separate, script-free sandboxed URL;
* nothing is logged that contains a token or a query string.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Tuple
from urllib.parse import parse_qsl, urlsplit

from .. import config as config_mod
from . import api as api_mod
from .api import ApiError, App

STATIC_DIR = Path(__file__).resolve().parent / "static"
COOKIE = "jp_session"
SESSION_SECONDS = 12 * 3600
MAX_BODY_JSON = api_mod.MAX_JSON
MAX_BODY_UPLOAD = int(api_mod.MAX_UPLOAD * 1.4) + 4096  # base64 overhead
RATE_PER_MINUTE = 600
RATE_WRITES_PER_MINUTE = 90

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; frame-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'; object-src 'none'"
)
PREVIEW_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'self'; sandbox allow-same-origin"
)


class Session:
    def __init__(self) -> None:
        self.id = secrets.token_urlsafe(32)
        self.csrf = secrets.token_urlsafe(24)
        self.created = time.time()
        self.hits: Deque[float] = deque()
        self.writes: Deque[float] = deque()

    def allow(self, write: bool) -> bool:
        now = time.time()
        for q, limit in ((self.hits, RATE_PER_MINUTE), (self.writes, RATE_WRITES_PER_MINUTE)):
            while q and now - q[0] > 60:
                q.popleft()
        if len(self.hits) >= RATE_PER_MINUTE or (write and len(self.writes) >= RATE_WRITES_PER_MINUTE):
            return False
        self.hits.append(now)
        if write:
            self.writes.append(now)
        return True


class Panel:
    """Everything one server instance shares."""

    def __init__(self, app: App, port: int) -> None:
        self.app = app
        self.port = port
        self.launch_token = secrets.token_urlsafe(32)
        self.launch_used = False
        self.sessions: Dict[str, Session] = {}
        self.lock = threading.Lock()
        self.static = self._load_static()
        self.httpd: Optional[ThreadingHTTPServer] = None

    @staticmethod
    def _load_static() -> Dict[str, Tuple[bytes, str]]:
        table: Dict[str, Tuple[bytes, str]] = {}
        for p in STATIC_DIR.rglob("*"):
            if p.is_file():
                rel = "/static/" + p.relative_to(STATIC_DIR).as_posix()
                mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                if p.suffix == ".js":
                    mime = "text/javascript; charset=utf-8"
                elif p.suffix == ".css":
                    mime = "text/css; charset=utf-8"
                elif p.suffix == ".svg":
                    mime = "image/svg+xml"
                table[rel] = (p.read_bytes(), mime)
        return table

    @property
    def allowed_hosts(self) -> Tuple[str, ...]:
        return ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port)

    def new_session(self) -> Session:
        with self.lock:
            now = time.time()
            for sid in [k for k, s in self.sessions.items() if now - s.created > SESSION_SECONDS]:
                del self.sessions[sid]
            if len(self.sessions) >= 5:
                self.sessions.pop(next(iter(self.sessions)))
            s = Session()
            self.sessions[s.id] = s
            return s

    def session_for(self, cookie_header: str) -> Optional[Session]:
        if not cookie_header:
            return None
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(cookie_header)
        except Exception:
            return None
        morsel = jar.get(COOKIE)
        if morsel is None:
            return None
        with self.lock:
            for sid, sess in self.sessions.items():
                if hmac.compare_digest(sid, morsel.value) and time.time() - sess.created <= SESSION_SECONDS:
                    return sess
        return None

    def consume_launch_token(self, supplied: str) -> bool:
        with self.lock:
            if self.launch_used or not supplied or not hmac.compare_digest(self.launch_token, supplied):
                return False
            self.launch_used = True
            return True


def make_handler(panel: Panel):
    class Handler(BaseHTTPRequestHandler):
        server_version = "jobpipe-ui"
        sys_version = ""
        protocol_version = "HTTP/1.0"  # one request per connection: no unread-body desync

        # ----------------------------------------------------------- plumbing
        def log_message(self, fmt: str, *args: Any) -> None:  # no query strings, no tokens
            return

        def _headers(self, status: int, ctype: str, length: int, extra: Optional[Dict[str, str]] = None, csp: str = CSP) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY" if csp is CSP else "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _send(self, status: int, body: bytes, ctype: str, extra: Optional[Dict[str, str]] = None, csp: str = CSP) -> None:
            self._headers(status, ctype, len(body), extra, csp)
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: Any, extra: Optional[Dict[str, str]] = None) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8", extra)

        def _text_page(self, status: int, title: str, message: str) -> None:
            html = (
                "<!doctype html><meta charset=utf-8><title>%s</title>"
                "<body style=\"font:16px system-ui;max-width:34rem;margin:15vh auto;padding:0 1rem\">"
                "<h1>%s</h1><p>%s</p></body>" % (title, title, message)
            ).encode("utf-8")
            self._send(status, html, "text/html; charset=utf-8", csp="default-src 'none'; style-src 'unsafe-inline'")

        # ------------------------------------------------------------- checks
        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in panel.allowed_hosts

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            if origin is None:
                return False
            return origin in ("http://127.0.0.1:%d" % panel.port, "http://localhost:%d" % panel.port)

        def _read_body(self, limit: int) -> Any:
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            length = self.headers.get("Content-Length")
            if length is None:
                return None
            if ctype != "application/json":
                raise ApiError(415, "send application/json")
            try:
                n = int(length)
            except ValueError:
                raise ApiError(400, "bad Content-Length")
            if n < 0 or n > limit:
                raise ApiError(413, "request too large")
            raw = self.rfile.read(n) if n else b""
            if not raw:
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ApiError(400, "body is not valid JSON")

        # ------------------------------------------------------------ routing
        def do_HEAD(self) -> None:  # pragma: no cover - trivial
            self.do_GET()

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def do_OPTIONS(self) -> None:  # no CORS, ever
            self._json(405, {"error": "not allowed"})

        def _handle(self, method: str) -> None:
            try:
                if not self._host_ok():
                    return self._text_page(403, "Forbidden", "Unexpected host name.")
                parts = urlsplit(self.path)
                path = parts.path
                query = dict(parse_qsl(parts.query, keep_blank_values=True)[:30])

                if method in ("GET", "HEAD") and path == "/" and "token" in query:
                    return self._login(query["token"])

                session = panel.session_for(self.headers.get("Cookie", ""))
                if method in ("GET", "HEAD") and path == "/" and session is None:
                    return self._text_page(401, "Open the link from your terminal", "This panel only accepts the one-time link printed when it started. Run <code>python -m jobpipe ui</code> again if it has expired.")
                if path.startswith("/static/") and method in ("GET", "HEAD"):
                    return self._static(path)
                if method in ("GET", "HEAD") and path == "/":
                    return self._static("/static/index.html")
                if session is None:
                    return self._json(401, {"error": "not signed in"})

                write = method != "GET"
                if not session.allow(write):
                    return self._json(429, {"error": "slow down"}, {"Retry-After": "30"})

                if path.startswith("/preview/") and method == "GET":
                    html = panel.app.get_preview(path[len("/preview/"):])
                    if html is None:
                        return self._text_page(404, "Expired", "Generate the document again.")
                    return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8", csp=PREVIEW_CSP)

                if not path.startswith("/api/"):
                    return self._json(404, {"error": "not found"})

                if path == "/api/session" and method == "GET":
                    cfg, error = panel.app.cfg_or_none()
                    return self._json(200, {"csrf": session.csrf, "config_exists": panel.app.file.exists(), "config_ok": cfg is not None, "config_error": error})

                if write:
                    if not self._origin_ok():
                        return self._json(403, {"error": "cross-site request blocked"})
                    supplied = self.headers.get("X-CSRF-Token", "")
                    if not supplied or not hmac.compare_digest(supplied, session.csrf):
                        return self._json(403, {"error": "missing or wrong CSRF token; reload the page"})

                if path == "/api/shutdown" and method == "POST":
                    self._json(200, {"ok": True})
                    threading.Thread(target=lambda: panel.httpd and panel.httpd.shutdown(), daemon=True).start()
                    return

                is_upload = path.startswith("/api/uploads/") or path == "/api/resume/upload"
                body = self._read_body(MAX_BODY_UPLOAD if is_upload else MAX_BODY_JSON) if write else None
                result = api_mod.dispatch(panel.app, method, path, {k: v for k, v in query.items()}, body)
                self._json(200, result)
            except ApiError as exc:
                self._json(exc.status, {"error": exc.message})
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:  # never leak internals to the page
                traceback.print_exc(file=sys.stderr)
                try:
                    self._json(500, {"error": "internal error (details are in the terminal)"})
                except Exception:
                    pass

        # -------------------------------------------------------------- pieces
        def _login(self, supplied: str) -> None:
            if not panel.consume_launch_token(supplied):
                return self._text_page(401, "Link already used or expired", "For safety each launch link works once. Run <code>python -m jobpipe ui</code> to get a new one.")
            session = panel.new_session()
            cookie = "%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d" % (COOKIE, session.id, SESSION_SECONDS)
            self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})

        def _static(self, path: str) -> None:
            item = panel.static.get(path)
            if item is None:
                return self._json(404, {"error": "not found"})
            self._send(200, item[0], item[1])

    return Handler


def _bind(port: int) -> Tuple[ThreadingHTTPServer, int]:
    last: Optional[Exception] = None
    for candidate in range(port, port + 20):
        try:
            return ThreadingHTTPServer(("127.0.0.1", candidate), BaseHTTPRequestHandler), candidate
        except OSError as exc:
            last = exc
    raise SystemExit("could not open a local port near %d: %s" % (port, last))


def run_ui(config_path: str, port: int = 8765, open_browser: bool = True) -> int:
    path = Path(config_path).resolve()
    try:
        config_mod.init_config(str(path))
    except config_mod.ConfigError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return 2
    probe, chosen = _bind(port)
    probe.server_close()
    app = App(path)
    panel = Panel(app, chosen)
    httpd = ThreadingHTTPServer(("127.0.0.1", chosen), make_handler(panel))
    httpd.daemon_threads = True
    panel.httpd = httpd
    url = "http://127.0.0.1:%d/?token=%s" % (chosen, panel.launch_token)
    print("jobpipe control panel")
    print("  project : %s" % app.root)
    print("  address : http://127.0.0.1:%d (this computer only)" % chosen)
    print("  open    : %s" % url)
    print("  The link works once. Press Ctrl+C here, or use Quit in the panel, to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("stopped")
    return 0
