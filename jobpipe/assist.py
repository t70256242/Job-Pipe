"""Generate a Tampermonkey/Violentmonkey userscript for one application.

The script shows the prepared letter and fills the form in the browser tab the
user already has open. It never submits anything: the click on "submit" is the
user's, which is what keeps the session a real one.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlsplit

from . import packets
from .config import Config, Search
from .models import Job

_PLACEHOLDER_DATA = "@@DATA@@"
_PLACEHOLDER_MATCH = "@@MATCH@@"
_PLACEHOLDER_TITLE = "@@TITLE@@"

TEMPLATE = r"""// ==UserScript==
// @name         jobpipe assist - @@TITLE@@
// @namespace    jobpipe.local
// @version      1
// @description  Shows the prepared letter and fills this form by hand. Never submits.
// @match        @@MATCH@@
// @run-at       document-idle
// @grant        none
// ==/UserScript==

(function () {
  'use strict';

  var DATA = @@DATA@@;

  function panel() {
    var box = document.createElement('div');
    box.style.cssText = 'position:fixed;right:16px;bottom:16px;width:430px;max-height:72vh;' +
      'z-index:2147483647;background:#141414;color:#eaeaea;border:1px solid #3a3a3a;' +
      'border-radius:10px;box-shadow:0 10px 34px rgba(0,0,0,.45);display:flex;' +
      'flex-direction:column;overflow:hidden;font:13px/1.45 system-ui,Segoe UI,sans-serif';

    var head = document.createElement('div');
    head.style.cssText = 'display:flex;justify-content:space-between;align-items:center;' +
      'padding:9px 12px;background:#1d1d1d;border-bottom:1px solid #333';
    var label = document.createElement('span');
    label.textContent = 'jobpipe - ' + DATA.company;
    label.style.cssText = 'font-weight:600;font-size:12px;opacity:.9';
    var close = document.createElement('button');
    close.textContent = 'x';
    close.style.cssText = 'background:none;border:0;color:#aaa;font-size:15px;cursor:pointer';
    close.onclick = function () { box.remove(); };
    head.appendChild(label);
    head.appendChild(close);

    var area = document.createElement('textarea');
    area.value = DATA.letter;
    area.spellcheck = false;
    area.style.cssText = 'flex:1;min-height:190px;resize:vertical;margin:10px 12px 0;' +
      'padding:8px;background:#0e0e0e;color:#e8e8e8;border:1px solid #333;' +
      'border-radius:6px;font:12px/1.5 ui-monospace,Consolas,monospace';

    var row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:8px;padding:10px 12px;align-items:center';

    var status = document.createElement('span');
    status.style.cssText = 'flex:1;font-size:11px;opacity:.65';

    function button(text, onClick) {
      var b = document.createElement('button');
      b.textContent = text;
      b.style.cssText = 'padding:6px 10px;border-radius:6px;border:1px solid #3d3d3d;' +
        'background:#262626;color:#eee;font-size:12px;cursor:pointer';
      b.onclick = onClick;
      return b;
    }

    var copy = button('Copy letter', function () {
      navigator.clipboard.writeText(area.value).then(
        function () { status.textContent = 'letter copied'; },
        function () { area.select(); document.execCommand('copy'); status.textContent = 'letter copied'; }
      );
    });

    var fill = button('Fill fields', function () {
      status.textContent = fillFields() + ' field(s) filled';
    });

    row.appendChild(copy);
    row.appendChild(fill);
    row.appendChild(status);

    var note = document.createElement('div');
    note.textContent = 'Attach your CV yourself - browsers do not allow scripts to fill file inputs.';
    note.style.cssText = 'padding:0 12px 10px;font-size:11px;line-height:1.4;opacity:.6';

    box.appendChild(head);
    box.appendChild(area);
    box.appendChild(row);
    box.appendChild(note);
    document.body.appendChild(box);
  }

  function setValue(el, value) {
    var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    var setter = Object.getOwnPropertyDescriptor(proto, 'value');
    if (setter && setter.set) { setter.set.call(el, value); } else { el.value = value; }
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function fillFields() {
    var rules = [
      [/(^|[^a-z])(first)[\s_-]?name/i, DATA.firstName],
      [/(^|[^a-z])(last|sur)[\s_-]?name|surname/i, DATA.lastName],
      [/(^|[^a-z])(full[\s_-]?name|your[\s_-]?name|^name$)/i, DATA.name],
      [/e-?mail/i, DATA.email],
      [/phone|mobile|telephone/i, DATA.phone],
      [/linkedin/i, DATA.linkedin],
      [/github/i, DATA.github],
      [/website|portfolio|personal[\s_-]?site/i, DATA.website]
    ];
    var filled = 0;
    var fields = document.querySelectorAll('input, textarea');
    for (var i = 0; i < fields.length; i++) {
      var el = fields[i];
      if (el.value || el.disabled || el.readOnly) { continue; }
      var type = (el.getAttribute('type') || '').toLowerCase();
      if (type === 'hidden' || type === 'file' || type === 'submit' || type === 'checkbox' || type === 'radio') { continue; }
      var hay = [el.name, el.id, el.placeholder, el.getAttribute('aria-label')].join(' ');
      for (var j = 0; j < rules.length; j++) {
        if (rules[j][1] && rules[j][0].test(hay)) { setValue(el, rules[j][1]); filled++; break; }
      }
    }
    return filled;
  }

  panel();
})();
"""


class AssistError(ValueError):
    """The userscript cannot be generated safely for this job."""


_CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]+")


def header_safe(text: str, limit: int = 60) -> str:
    """One line of plain text, safe inside a `// @name` metadata line.

    Listing data comes from third parties. A newline in a title could start a
    new `// @grant` or `// @connect` line and widen the script's privileges.
    """
    return _CONTROL.sub(" ", str(text or "")).strip()[:limit]


def match_pattern(url: str) -> str:
    """A userscript @match value covering the job's site, and only that site.

    With no usable URL there is nothing to scope to, and `*://*/*` would put a
    panel holding your phone and email on every page you visit, so refuse.
    """
    parts = urlsplit((url or "").strip())
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host:
        raise AssistError(
            "this job has no usable http(s) URL, so the script cannot be limited "
            "to its application site"
        )
    port = ":%d" % parts.port if parts.port else ""
    return "%s://%s%s/*" % (parts.scheme, host, port)


def build_payload(cfg: Config, job: Job, letter: str) -> Dict[str, Any]:
    profile = cfg.profile or {}
    links = profile.get("links") or []
    if isinstance(links, str):
        links = [links]
    name = str(profile.get("name") or "")
    pieces = name.split()
    linkedin = next((str(l) for l in links if "linkedin" in str(l).lower()), "")
    github = next((str(l) for l in links if "github" in str(l).lower()), "")
    other = next(
        (str(l) for l in links if "linkedin" not in str(l).lower() and "github" not in str(l).lower()),
        "",
    )
    return {
        "company": job.company,
        "title": job.title,
        "url": job.url,
        "letter": letter,
        "name": name,
        "firstName": pieces[0] if pieces else "",
        "lastName": " ".join(pieces[1:]) if len(pieces) > 1 else "",
        "email": str(profile.get("email") or ""),
        "phone": str(profile.get("phone") or ""),
        "linkedin": linkedin,
        "github": github,
        "website": other,
    }


def render(cfg: Config, job: Job, letter: str) -> str:
    payload = build_payload(cfg, job, letter)
    # Fill the header placeholders first and the data blob last, so text inside
    # the data can never be mistaken for a placeholder.
    script = TEMPLATE.replace(_PLACEHOLDER_MATCH, match_pattern(job.url))
    script = script.replace(
        _PLACEHOLDER_TITLE, header_safe("%s - %s" % (job.company, job.title))
    )
    # "</" is escaped so the blob stays inert even if the file is ever inlined
    # into an HTML page.
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    return script.replace(_PLACEHOLDER_DATA, blob)


def write_script(
    cfg: Config,
    search: Search,
    job: Job,
    job_id: int,
    visa_label: str,
    hook_text: str = "",
) -> Path:
    letter = packets.letter_text(cfg, search, job, visa_label, hook_text=hook_text or None)
    folder = cfg.out_dir / "assist"
    folder.mkdir(parents=True, exist_ok=True)
    filename = "%04d-%s.user.js" % (
        job_id,
        packets._slug("%s %s" % (job.company, job.title)),
    )
    path = folder / filename
    path.write_text(render(cfg, job, letter), encoding="utf-8")
    return path
