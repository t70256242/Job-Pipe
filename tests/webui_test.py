"""Live security + API tests for the control panel. Starts the real server on a free port."""

import base64
import json
import os
import shutil
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe.webui import server as srv  # noqa: E402
from jobpipe.webui.api import App  # noqa: E402
from jobpipe import config as config_mod  # noqa: E402


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    shutil.copy(ROOT / "config.example.yaml", tmp_path / "config.example.yaml")
    shutil.copytree(ROOT / "templates", tmp_path / "templates")
    (tmp_path / "profiles").mkdir()
    config_mod.init_config(str(tmp_path / "config.yaml"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.BaseHTTPRequestHandler)
    port = httpd.server_address[1]
    p = srv.Panel(App(tmp_path / "config.yaml"), port)
    httpd.RequestHandlerClass = srv.make_handler(p)
    httpd.daemon_threads = True
    p.httpd = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    yield p, base, tmp_path
    httpd.shutdown()
    httpd.server_close()


def login(p, base):
    s = requests.Session()
    r = s.get(base + "/?token=" + p.launch_token, allow_redirects=False)
    assert r.status_code == 303
    csrf = s.get(base + "/api/session").json()["csrf"]
    return s, {"Content-Type": "application/json", "Origin": base, "X-CSRF-Token": csrf}


def test_authentication_and_host_checks(panel):
    p, base, _ = panel
    assert requests.get(base + "/", allow_redirects=False).status_code == 401
    assert requests.get(base + "/api/overview").status_code == 401
    assert requests.get(base + "/", headers={"Host": "evil.example"}).status_code == 403
    assert requests.get(base + "/?token=wrong", allow_redirects=False).status_code == 401
    s = requests.Session()
    r = s.get(base + "/?token=" + p.launch_token, allow_redirects=False)
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert requests.get(base + "/?token=" + p.launch_token, allow_redirects=False).status_code == 401  # single use
    page = s.get(base + "/")
    csp = page.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp and "frame-ancestors 'none'" in csp
    assert page.headers["X-Frame-Options"] == "DENY"


def test_csrf_origin_and_content_type(panel):
    p, base, _ = panel
    s, good = login(p, base)
    body = "{}"
    assert s.post(base + "/api/tasks", data=body, headers={"Content-Type": "application/json"}).status_code == 403
    assert s.post(base + "/api/tasks", data=body, headers={**good, "Origin": "http://evil.example"}).status_code == 403
    assert s.post(base + "/api/tasks", data=body, headers={**good, "X-CSRF-Token": "nope"}).status_code == 403
    assert s.post(base + "/api/tasks", data=body, headers={**good, "Content-Type": "text/plain"}).status_code in (400, 415)
    assert "Access-Control-Allow-Origin" not in s.options(base + "/api/overview").headers


def test_static_files_are_allowlisted(panel):
    p, base, _ = panel
    s, _ = login(p, base)
    assert s.get(base + "/static/js/app.js").status_code == 200
    for bad in ("/static/../config.yaml", "/static/%2e%2e/config.yaml", "/config.yaml", "/config.example.yaml"):
        assert s.get(base + bad).status_code in (400, 404)


def _run(s, base, hdr, command, params=None):
    r = s.post(base + "/api/tasks", data=json.dumps({"command": command, "params": params or {}}), headers=hdr)
    if r.status_code != 200:
        return r
    tid = r.json()["id"]
    for _ in range(120):
        v = s.get(base + "/api/tasks/" + tid).json()
        if v["status"] != "running":
            return v
        time.sleep(0.25)
    raise AssertionError("task did not finish")


def test_task_runner_is_allowlisted_and_validated(panel):
    p, base, _ = panel
    s, hdr = login(p, base)
    assert _run(s, base, hdr, "rm -rf /").status_code == 400
    assert _run(s, base, hdr, "fetch", {"search": "../../etc/passwd"}).status_code == 400
    assert _run(s, base, hdr, "brief", {"job_id": "1; ls"}).status_code == 400
    assert _run(s, base, hdr, "discover", {"url": "--help"}).status_code == 400
    assert _run(s, base, hdr, "import-sponsors", {"path": "/etc/passwd"}).status_code == 400
    r = _run(s, base, hdr, "reset", {"all": True})
    assert r.status_code == 400 and "confirm" in r.json()["error"]
    assert _run(s, base, hdr, "demo")["status"] == "done"
    assert _run(s, base, hdr, "rank")["status"] == "done"
    jobs = s.get(base + "/api/jobs?limit=5").json()
    assert jobs["total"] > 0
    j = jobs["jobs"][0]
    detail = s.get(base + "/api/jobs/%d?search=%s" % (j["job_id"], j["search"])).json()
    assert detail["title"]
    ok = s.post(base + "/api/jobs/%d/status" % j["job_id"], data=json.dumps({"status": "shortlisted", "search": j["search"]}), headers=hdr)
    assert ok.status_code == 200
    assert s.post(base + "/api/jobs/%d/status" % j["job_id"], data=json.dumps({"status": "bogus"}), headers=hdr).status_code == 400


def test_config_edits_validate_backup_and_keep_comments(panel):
    p, base, root = panel
    s, hdr = login(p, base)
    cfg = s.get(base + "/api/config").json()
    searches = cfg["data"]["searches"]
    before = (root / "config.yaml").read_text()
    searches[0]["min_score"] = 33
    r = s.put(base + "/api/config/section", data=json.dumps({"name": "searches", "value": searches}), headers=hdr)
    assert r.status_code == 200
    after = (root / "config.yaml").read_text()
    if r.json()["comments_preserved"]:
        assert after.count("#") >= before.count("#") * 0.95
    bad = s.put(base + "/api/config/section", data=json.dumps({"name": "searches", "value": [{"name": "x", "keywords": ["a"], "remote": "sometimes"}]}), headers=hdr)
    assert bad.status_code == 422
    assert (root / "config.yaml").read_text() == after  # refused write left the file alone
    assert s.put(base + "/api/config/raw", data=json.dumps({"text": "searches: [oops"}), headers=hdr).status_code == 422
    assert s.put(base + "/api/config/section", data=json.dumps({"name": "evil", "value": 1}), headers=hdr).status_code == 400
    assert s.get(base + "/api/config/raw").json()["backups"]
    # names YAML 1.1 reads as booleans must survive the round trip
    searches = s.get(base + "/api/config").json()["data"]["searches"] + [{"name": "off", "keywords": ["x"]}]
    assert s.put(base + "/api/config/section", data=json.dumps({"name": "searches", "value": searches}), headers=hdr).status_code == 200
    assert s.get(base + "/api/config").json()["data"]["searches"][-1]["name"] == "off"


def test_secrets_are_write_only_and_safe(panel):
    p, base, root = panel
    s, hdr = login(p, base)
    assert s.put(base + "/api/secrets", data=json.dumps({"values": {"ADZUNA_APP_ID": "abc123"}}), headers=hdr).status_code == 200
    listing = s.get(base + "/api/secrets").json()["secrets"]
    assert "abc123" not in json.dumps(listing) and any(x["name"] == "ADZUNA_APP_ID" and x["set"] for x in listing)
    if os.name == "posix":
        assert (os.stat(root / ".env").st_mode & 0o777) == 0o600
    assert s.put(base + "/api/secrets", data=json.dumps({"values": {"bad name": "x"}}), headers=hdr).status_code == 422
    assert s.put(base + "/api/secrets", data=json.dumps({"values": {"X_KEY": "a\nB=c"}}), headers=hdr).status_code == 422


def test_resume_and_letter_endpoints(panel):
    p, base, root = panel
    s, hdr = login(p, base)

    def up(name, raw):
        return {"filename": name, "data": base64.b64encode(raw).decode(), "set_active": True}

    r = s.post(base + "/api/resume/upload", data=json.dumps(up("../../evil.md", b"# Sam Carer\nsam@x.com\n\n## Skills\n- Python, SQL, Docker\n")), headers=hdr)
    assert r.status_code == 200 and r.json()["path"] == "profiles/evil.md"
    assert (root / "profiles" / "evil.md").is_file()
    assert s.post(base + "/api/resume/upload", data=json.dumps(up("x.exe", b"MZ")), headers=hdr).status_code == 400
    info = s.get(base + "/api/resume").json()
    assert info["resume"]["exists"] and "Python" in info["resume"]["skills"]
    imp = s.post(base + "/api/resume/builder/import", data="{}", headers=hdr).json()
    assert imp["data"]["basics"]["name"] == "Sam Carer"
    out = s.post(base + "/api/resume/builder/render", data=json.dumps({"data": imp["data"], "job_text": "Python and Kubernetes, Kubernetes, Python"}), headers=hdr).json()
    assert "kubernetes" in out["report"]["missing_terms"]
    pv = s.get(base + out["preview_url"])
    assert pv.status_code == 200 and "sandbox" in pv.headers["Content-Security-Policy"] and "script-src" not in pv.headers["Content-Security-Policy"]
    assert s.post(base + "/api/resume/builder/apply", data=json.dumps({"data": imp["data"]}), headers=hdr).status_code == 200
    pre = s.get(base + "/api/letter/prefill").json()
    pre["recipient"]["company"] = "Acme <b>Ltd</b>"
    pre["sender"]["name"] = "Sam Carer"
    g = s.post(base + "/api/letter/generate", data=json.dumps({"input": pre}), headers=hdr).json()
    assert "<b>Ltd</b>" not in g["html"]
    assert s.get(base + "/api/files/content?path=../../config.yaml").status_code in (400, 404)
