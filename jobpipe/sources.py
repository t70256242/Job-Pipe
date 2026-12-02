"""Source adapters.

Two families:

* **keyword sources** (remotive, arbeitnow, remoteok, adzuna, jooble, usajobs)
  are searched with the search keywords;
* **board sources** (greenhouse, lever, workable, smartrecruiters) are public
  per-company job boards -- you give a watchlist of company tokens and every
  posting is pulled, then filtered locally.

Nothing here evades anything: these are the endpoints the platforms publish for
programmatic consumption. Requests are paced and identify themselves.
"""

from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .config import Config, Search
from .models import Job

DEFAULT_UA = "jobpipe/0.1 (personal job search)"
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class SourceError(Exception):
    pass


def clean_html(value: Any) -> str:
    """Turn HTML (sometimes HTML-*encoded* HTML) into plain text.

    Greenhouse in particular returns escaped markup, so unescape before
    stripping tags or the tags survive as literal text.
    """
    if not value:
        return ""
    text = html.unescape(str(value))
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def _date10(value: Any) -> str:
    if not value:
        return ""
    raw = str(value).strip()
    return raw[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", raw) else ""


def _companies(source_cfg: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Normalise the `companies:` list to [(token, display_name), ...]."""
    out: List[Tuple[str, str]] = []
    for item in source_cfg.get("companies") or []:
        if isinstance(item, dict):
            token = str(item.get("token") or item.get("company") or "").strip()
            name = str(item.get("name") or token).strip()
        else:
            token = str(item).strip()
            name = token.replace("-", " ").title()
        if token:
            out.append((token, name))
    return out


_UA_PLACEHOLDER = re.compile(r"replace-with-your-email@example\.com|you@example\.com", re.I)


def user_agent(cfg: Config) -> str:
    """The configured User-Agent, with the example e-mail swapped for yours."""
    http = cfg.raw.get("http") or {}
    agent = str(http.get("user_agent") or DEFAULT_UA)
    email = str((cfg.profile or {}).get("email") or "").strip()
    if email and _UA_PLACEHOLDER.search(agent):
        agent = _UA_PLACEHOLDER.sub(email, agent)
    return agent


class Fetcher:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        http = cfg.raw.get("http") or {}
        self.timeout = float(http.get("timeout", 20))
        self.retries = int(http.get("retries", 2))
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent(cfg)})
        #: Non-fatal problems (one tenant failing, say). Surfaced by fetch, so
        #: a half-empty source is visible instead of looking like a quiet day.
        self.warnings: List[str] = []

    def source_cfg(self, name: str) -> Dict[str, Any]:
        return (self.cfg.sources.get(name) or {})

    def get_json(
        self,
        url: str,
        params: Optional[dict] = None,
        headers: Optional[dict] = None,
        method: str = "GET",
        json_body: Optional[dict] = None,
    ) -> Any:
        last: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    json=json_body,
                    timeout=self.timeout,
                )
                if resp.status_code == 429:
                    wait = min(int(resp.headers.get("Retry-After", "5") or 5), 30)
                    time.sleep(wait)
                    last = SourceError("rate limited by %s" % url)
                    continue
                resp.raise_for_status()
                return resp.json()
            except (requests.RequestException, ValueError) as exc:
                last = exc
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
        raise SourceError("%s: %s" % (url, last))


# --------------------------------------------------------------------------
# keyword sources
# --------------------------------------------------------------------------
def remotive(f: Fetcher, s: Search) -> List[Job]:
    jobs: List[Job] = []
    seen = set()
    for keyword in (s.keywords[:5] or [""]):
        params: Dict[str, Any] = {"limit": 100}
        if keyword:
            params["search"] = keyword
        data = f.get_json("https://remotive.com/api/remote-jobs", params=params)
        for raw in data.get("jobs") or []:
            ext = str(raw.get("id") or "")
            if not ext or ext in seen:
                continue
            seen.add(ext)
            jobs.append(
                Job(
                    source="remotive",
                    external_id=ext,
                    company=clean_html(raw.get("company_name")),
                    title=clean_html(raw.get("title")),
                    location=clean_html(raw.get("candidate_required_location")),
                    url=raw.get("url") or "",
                    description=clean_html(raw.get("description")),
                    salary=clean_html(raw.get("salary")),
                    posted_at=_date10(raw.get("publication_date")),
                    remote=True,
                    raw=raw,
                )
            )
        time.sleep(0.4)
    return jobs


def arbeitnow(f: Fetcher, s: Search) -> List[Job]:
    pages = int(f.source_cfg("arbeitnow").get("pages", 3) or 3)
    jobs: List[Job] = []
    for page in range(1, pages + 1):
        data = f.get_json("https://www.arbeitnow.com/api/job-board-api", params={"page": page})
        rows = data.get("data") or []
        if not rows:
            break
        for raw in rows:
            ext = str(raw.get("slug") or raw.get("url") or "")
            if not ext:
                continue
            location = clean_html(raw.get("location"))
            jobs.append(
                Job(
                    source="arbeitnow",
                    external_id=ext,
                    company=clean_html(raw.get("company_name")),
                    title=clean_html(raw.get("title")),
                    location=location,
                    url=raw.get("url") or "",
                    description=clean_html(raw.get("description")),
                    posted_at=_date10(raw.get("created_at")),
                    remote=bool(raw.get("remote")),
                    raw=raw,
                )
            )
        time.sleep(0.3)
    return jobs


def remoteok(f: Fetcher, s: Search) -> List[Job]:
    data = f.get_json("https://remoteok.com/api")
    jobs: List[Job] = []
    for raw in data if isinstance(data, list) else []:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        jobs.append(
            Job(
                source="remoteok",
                external_id=str(raw["id"]),
                company=clean_html(raw.get("company")),
                title=clean_html(raw.get("position")),
                location=clean_html(raw.get("location")),
                url=raw.get("url") or "",
                description=clean_html(raw.get("description")),
                salary=clean_html(raw.get("salary_min") or ""),
                posted_at=_date10(raw.get("date")),
                remote=True,
                raw=raw,
            )
        )
    return jobs


def adzuna(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("adzuna")
    app_id, app_key = cfg.get("app_id"), cfg.get("app_key")
    if not app_id or not app_key:
        raise SourceError("adzuna requires app_id and app_key (set env vars)")
    country = cfg.get("country", "gb")
    pages = int(cfg.get("pages", 1) or 1)
    jobs: List[Job] = []
    for keyword in (s.keywords or [""]):
        for page in range(1, pages + 1):
            params = {
                "app_id": app_id,
                "app_key": app_key,
                "results_per_page": 50,
                "what": keyword,
                "content-type": "application/json",
            }
            if s.locations:
                params["where"] = s.locations[0]
            data = f.get_json(
                "https://api.adzuna.com/v1/api/jobs/%s/search/%d" % (country, page),
                params=params,
            )
            for raw in data.get("results") or []:
                salary = ""
                if raw.get("salary_min"):
                    salary = "%.0f" % float(raw["salary_min"])
                    if raw.get("salary_max"):
                        salary += "-%.0f" % float(raw["salary_max"])
                jobs.append(
                    Job(
                        source="adzuna",
                        external_id=str(raw.get("id") or ""),
                        company=clean_html((raw.get("company") or {}).get("display_name")),
                        title=clean_html(raw.get("title")),
                        location=clean_html((raw.get("location") or {}).get("display_name")),
                        url=raw.get("redirect_url") or "",
                        description=clean_html(raw.get("description")),
                        salary=salary,
                        posted_at=_date10(raw.get("created")),
                        raw=raw,
                    )
                )
            time.sleep(0.5)
    return jobs


def jooble(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("jooble")
    key = cfg.get("api_key")
    if not key:
        raise SourceError("jooble requires api_key (set env var)")
    jobs: List[Job] = []
    for keyword in (s.keywords or [""]):
        body = {"keywords": keyword, "location": (s.locations[0] if s.locations else "")}
        data = f.get_json("https://jooble.org/api/%s" % key, method="POST", json_body=body)
        for raw in data.get("jobs") or []:
            link = raw.get("link") or ""
            ext = str(raw.get("id") or hashlib.sha1(link.encode("utf-8")).hexdigest())
            jobs.append(
                Job(
                    source="jooble",
                    external_id=ext,
                    company=clean_html(raw.get("company")),
                    title=clean_html(raw.get("title")),
                    location=clean_html(raw.get("location")),
                    url=link,
                    description=clean_html(raw.get("snippet")),
                    salary=clean_html(raw.get("salary")),
                    posted_at=_date10(raw.get("updated")),
                    raw=raw,
                )
            )
        time.sleep(0.5)
    return jobs


def usajobs(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("usajobs")
    key, email = cfg.get("api_key"), cfg.get("email")
    if not key or not email:
        raise SourceError("usajobs requires api_key and email (set env vars)")
    headers = {
        "Host": "data.usajobs.gov",
        "User-Agent": email,
        "Authorization-Key": key,
    }
    jobs: List[Job] = []
    for keyword in (s.keywords or [""]):
        data = f.get_json(
            "https://data.usajobs.gov/api/search",
            params={"Keyword": keyword, "ResultsPerPage": 50},
            headers=headers,
        )
        for item in ((data.get("SearchResult") or {}).get("SearchResultItems") or []):
            d = item.get("MatchedObjectDescriptor") or {}
            locations = d.get("PositionLocation") or []
            jobs.append(
                Job(
                    source="usajobs",
                    external_id=str(d.get("PositionID") or d.get("PositionURI") or ""),
                    company=clean_html(d.get("OrganizationName")),
                    title=clean_html(d.get("PositionTitle")),
                    location="; ".join(
                        clean_html(l.get("LocationName")) for l in locations if l.get("LocationName")
                    ),
                    url=d.get("PositionURI") or "",
                    description=clean_html(
                        ((d.get("UserArea") or {}).get("Details") or {}).get("JobSummary")
                    ),
                    posted_at=_date10(d.get("PublicationStartDate")),
                    raw=d,
                )
            )
        time.sleep(0.5)
    return jobs


# --------------------------------------------------------------------------
# public board sources (company watchlists)
# --------------------------------------------------------------------------
def _ats_prefilter(job: Job, s: Search, enabled: bool = True) -> bool:
    if not enabled or not s.keywords:
        return True
    hay = (job.title + " " + job.description).lower()
    return any(kw.lower() in hay for kw in s.keywords)


def _board_workers(source_cfg: Dict[str, Any]) -> int:
    try:
        return max(1, int(source_cfg.get("workers", 3) or 3))
    except (TypeError, ValueError):
        return 3


def _map_boards(companies: List[Tuple[str, str]], worker, workers: int) -> List[List[Job]]:
    """Run one board fetch per company, a few at a time, preserving order."""
    if workers <= 1 or len(companies) <= 1:
        return [worker(c) for c in companies]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(workers, len(companies))) as pool:
        return list(pool.map(worker, companies))


def greenhouse(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("greenhouse")
    prefilter = bool(cfg.get("prefilter", True))
    delay = float(cfg.get("delay", 0.5))

    def board(pair: Tuple[str, str]) -> List[Job]:
        token, name = pair
        client = Fetcher(f.cfg)
        found: List[Job] = []
        try:
            data = client.get_json(
                "https://boards-api.greenhouse.io/v1/boards/%s/jobs" % token,
                params={"content": "true"},
            )
            for raw in data.get("jobs") or []:
                location = clean_html((raw.get("location") or {}).get("name"))
                job = Job(
                    source="greenhouse",
                    external_id=str(raw.get("id") or ""),
                    company=name,
                    title=clean_html(raw.get("title")),
                    location=location,
                    url=raw.get("absolute_url") or "",
                    description=clean_html(raw.get("content")),
                    posted_at=_date10(raw.get("updated_at") or raw.get("first_published")),
                    remote="remote" in location.lower(),
                    raw=raw,
                )
                if _ats_prefilter(job, s, prefilter):
                    found.append(job)
        except SourceError:
            pass
        finally:
            time.sleep(delay)
        return found

    jobs: List[Job] = []
    for chunk in _map_boards(_companies(cfg), board, _board_workers(cfg)):
        jobs.extend(chunk)
    return jobs


def lever(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("lever")
    prefilter = bool(cfg.get("prefilter", True))
    delay = float(cfg.get("delay", 0.5))

    def board(pair: Tuple[str, str]) -> List[Job]:
        token, name = pair
        client = Fetcher(f.cfg)
        found: List[Job] = []
        try:
            data = client.get_json(
                "https://api.lever.co/v0/postings/%s" % token, params={"mode": "json"}
            )
            for raw in data if isinstance(data, list) else []:
                location = clean_html((raw.get("categories") or {}).get("location"))
                posted = ""
                if raw.get("createdAt"):
                    try:
                        posted = datetime.fromtimestamp(
                            int(raw["createdAt"]) / 1000, timezone.utc
                        ).date().isoformat()
                    except (ValueError, TypeError, OSError):
                        posted = ""
                # Lever splits a posting into an intro plus `lists` sections
                # (responsibilities, requirements...). Reading only the intro
                # loses most of the advert.
                parts = [str(raw.get("descriptionPlain") or raw.get("description") or "")]
                for section in raw.get("lists") or []:
                    if isinstance(section, dict):
                        parts.append(str(section.get("text") or ""))
                        parts.append(str(section.get("content") or ""))
                for key in ("additionalPlain", "additional"):
                    if raw.get(key):
                        parts.append(str(raw[key]))
                job = Job(
                    source="lever",
                    external_id=str(raw.get("id") or ""),
                    company=name,
                    title=clean_html(raw.get("text")),
                    location=location,
                    url=raw.get("hostedUrl") or "",
                    description=clean_html(" ".join(p for p in parts if p)),
                    salary=clean_html(((raw.get("salaryRange") or {}).get("min")) or ""),
                    posted_at=posted,
                    remote="remote" in location.lower(),
                    raw=raw,
                )
                if _ats_prefilter(job, s, prefilter):
                    found.append(job)
        except SourceError:
            pass
        finally:
            time.sleep(delay)
        return found

    jobs: List[Job] = []
    for chunk in _map_boards(_companies(cfg), board, _board_workers(cfg)):
        jobs.extend(chunk)
    return jobs


def workable(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("workable")
    prefilter = bool(cfg.get("prefilter", True))
    delay = float(cfg.get("delay", 0.5))

    def board(pair: Tuple[str, str]) -> List[Job]:
        token, name = pair
        client = Fetcher(f.cfg)
        found: List[Job] = []
        try:
            data = client.get_json(
                "https://apply.workable.com/api/v1/widget/accounts/%s" % token,
                params={"details": "true"},
            )
            for raw in data.get("jobs") or []:
                loc = raw.get("location")
                if isinstance(loc, dict):
                    location = clean_html(
                        loc.get("location_str")
                        or ", ".join(
                            str(loc.get(k)) for k in ("city", "region", "country") if loc.get(k)
                        )
                    )
                else:
                    location = clean_html(loc)
                url = raw.get("url") or ""
                if url.startswith("/"):
                    url = "https://apply.workable.com" + url
                job = Job(
                    source="workable",
                    external_id=str(raw.get("shortcode") or raw.get("id") or ""),
                    company=name,
                    title=clean_html(raw.get("title")),
                    location=location,
                    url=url,
                    description=clean_html(raw.get("description") or raw.get("requirements")),
                    posted_at=_date10(raw.get("created_at")),
                    remote=bool(raw.get("telecommuting")) or "remote" in location.lower(),
                    raw=raw,
                )
                if _ats_prefilter(job, s, prefilter):
                    found.append(job)
        except SourceError:
            pass
        finally:
            time.sleep(delay)
        return found

    jobs: List[Job] = []
    for chunk in _map_boards(_companies(cfg), board, _board_workers(cfg)):
        jobs.extend(chunk)
    return jobs


def smartrecruiters(f: Fetcher, s: Search) -> List[Job]:
    cfg = f.source_cfg("smartrecruiters")
    prefilter = bool(cfg.get("prefilter", True))
    fetch_details = bool(cfg.get("details", False))
    delay = float(cfg.get("delay", 0.4))

    def board(pair: Tuple[str, str]) -> List[Job]:
        token, name = pair
        client = Fetcher(f.cfg)
        found: List[Job] = []
        try:
            data = client.get_json(
                "https://api.smartrecruiters.com/v1/companies/%s/postings" % token,
                params={"limit": 100},
            )
            for raw in data.get("content") or []:
                loc = raw.get("location") or {}
                location = clean_html(
                    ", ".join(str(loc.get(k)) for k in ("city", "region", "country") if loc.get(k))
                )
                description = ""
                if fetch_details:
                    try:
                        detail = client.get_json(
                            "https://api.smartrecruiters.com/v1/companies/%s/postings/%s"
                            % (token, raw.get("id"))
                        )
                        sections = ((detail.get("jobAd") or {}).get("sections") or {})
                        description = clean_html(
                            " ".join(
                                (sections.get(k) or {}).get("text", "")
                                for k in ("companyDescription", "jobDescription", "qualifications")
                            )
                        )
                    except SourceError:
                        description = ""
                    time.sleep(delay)
                job = Job(
                    source="smartrecruiters",
                    external_id=str(raw.get("id") or ""),
                    company=name,
                    title=clean_html(raw.get("name")),
                    location=location,
                    url="https://jobs.smartrecruiters.com/%s/%s" % (token, raw.get("id")),
                    description=description,
                    posted_at=_date10(raw.get("releasedDate")),
                    remote="remote" in location.lower(),
                    raw=raw,
                )
                if _ats_prefilter(job, s, prefilter):
                    found.append(job)
        except SourceError:
            pass
        finally:
            time.sleep(delay)
        return found

    jobs: List[Job] = []
    for chunk in _map_boards(_companies(cfg), board, _board_workers(cfg)):
        jobs.extend(chunk)
    return jobs


_WORKDAY_URL = re.compile(
    r"https?://([a-z0-9-]+)\.wd(\d+)\.myworkdayjobs\.com"
    r"(?:/[a-z]{2}-[a-z]{2})?/([A-Za-z0-9_]+)",
    re.IGNORECASE,
)


def extract_workday_refs(html: str) -> List[Dict[str, str]]:
    """Pull {tenant, wd, site} out of any page that links to Workday.

    Works on server-rendered careers pages and on job adverts. JS-rendered
    pages return nothing, which is a fact about the page, not an error.
    """
    refs: List[Dict[str, str]] = []
    seen = set()
    for tenant, wd, site in _WORKDAY_URL.findall(html or ""):
        key = (tenant.lower(), wd, site)
        if key in seen:
            continue
        seen.add(key)
        refs.append({"tenant": tenant.lower(), "wd": "wd" + wd, "site": site})
    return refs


def workday_parts(url: str, companies: List[Any]) -> Optional[Dict[str, str]]:
    """Map a stored Workday job URL back to (tenant, wd, site, external path).

    `companies` is the configured workday company list, so we only accept hosts
    we actually know about.
    """
    from urllib.parse import urlsplit

    parts = urlsplit(url or "")
    host = parts.netloc.lower()
    path = parts.path
    for entry in companies or []:
        if not isinstance(entry, dict):
            continue
        tenant = str(entry.get("tenant") or "")
        wd = str(entry.get("wd") or "wd3")
        site = str(entry.get("site") or "")
        if host != ("%s.%s.myworkdayjobs.com" % (tenant, wd)).lower():
            continue
        marker = "/%s" % site
        index = path.find(marker)
        if index == -1:
            continue
        external = path[index + len(marker) :]
        if not external.startswith("/"):
            continue
        return {"tenant": tenant, "wd": wd, "site": site, "path": external}
    return None


def workday_detail(f: "Fetcher", ref: Dict[str, str]) -> str:
    """Fetch one posting's description HTML as plain text."""
    base = "https://%s.%s.myworkdayjobs.com/wday/cxs/%s/%s" % (
        ref["tenant"],
        ref["wd"],
        ref["tenant"],
        ref["site"],
    )
    detail = f.get_json(base + ref["path"])
    info = (detail or {}).get("jobPostingInfo") or {}
    return clean_html(info.get("jobDescription") or info.get("jobDescriptionText"))


def _workday_posted(value: Any) -> str:
    """'Posted 4 Days Ago' -> an ISO date, best effort."""
    text = str(value or "").lower()
    if not text:
        return ""
    if "today" in text:
        return datetime.now(timezone.utc).date().isoformat()
    if "yesterday" in text:
        return (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    match = re.search(r"(\d+)\s*\+?\s*days?", text)
    if match:
        return (datetime.now(timezone.utc).date() - timedelta(days=int(match.group(1)))).isoformat()
    return ""


_HINT_SKIP = {
    "senior", "junior", "staff", "lead", "principal", "mid", "level", "the", "and",
    "for", "with", "intern", "internship", "graduate", "trainee", "apprentice",
}


def role_hint(cfg: Config, source_cfg: Dict[str, Any]) -> Optional["re.Pattern"]:
    """Which Workday titles deserve a (costly) description fetch.

    Driven by config, never by a built-in idea of what a good job is:

    * `sources.workday.role_hint` (a regex string, or a list of words/phrases)
      wins when present;
    * otherwise the words of every configured search keyword are used;
    * with neither, every title qualifies (None).
    """
    explicit = source_cfg.get("role_hint")
    terms: List[str] = []
    if isinstance(explicit, str) and explicit.strip():
        try:
            return re.compile(explicit, re.IGNORECASE)
        except re.error:
            terms = [explicit]
    elif isinstance(explicit, (list, tuple)):
        terms = [str(t) for t in explicit if str(t).strip()]
    if not terms:
        words = set()
        for search in cfg.active_searches:
            for keyword in search.keywords:
                for word in re.split(r"[^a-z0-9+#]+", keyword.lower()):
                    if len(word) >= 3 and word not in _HINT_SKIP:
                        words.add(word)
        terms = sorted(words)
    if not terms:
        return None
    body = "|".join(r"(?<!\w)%s(?!\w)" % re.escape(t.lower()) for t in terms)
    return re.compile(body, re.IGNORECASE)


def ashby(f: Fetcher, s: Search) -> List[Job]:
    """Ashby public job board API - one request per organisation."""
    cfg = f.source_cfg("ashby")
    jobs: List[Job] = []
    for entry in cfg.get("companies") or []:
        if isinstance(entry, dict):
            org = str(entry.get("org") or entry.get("token") or "").strip()
            name = str(entry.get("name") or org.title())
        else:
            org = str(entry).strip()
            name = org.replace("-", " ").title()
        if not org:
            continue
        client = Fetcher(f.cfg)
        try:
            data = client.get_json(
                "https://api.ashbyhq.com/posting-api/job-board/%s" % org,
                params={"includeCompensation": "true"},
            )
        except SourceError:
            continue
        for raw in data.get("jobs") or []:
            location = clean_html(raw.get("location"))
            jobs.append(
                Job(
                    source="ashby",
                    external_id=str(raw.get("id") or raw.get("jobUrl") or ""),
                    company=name,
                    title=clean_html(raw.get("title")),
                    location=location,
                    url=raw.get("jobUrl") or "",
                    description=clean_html(
                        raw.get("descriptionPlain") or raw.get("descriptionHtml")
                    ),
                    posted_at=_date10(raw.get("publishedAt")),
                    remote=bool(raw.get("isRemote")) or "remote" in location.lower(),
                    raw=raw,
                )
            )
        time.sleep(float(cfg.get("delay", 0.3)))
    return jobs


def workday(f: Fetcher, s: Search) -> List[Job]:
    """Workday CXS API - the JSON endpoint behind every Workday careers site.

    The listing endpoint returns no description, so details are fetched only for
    postings whose title looks relevant, which keeps the request count sane.

    Paging does not trust `total` on every page: Workday reports it on the
    first response and may send 0 afterwards, which used to end every tenant
    after one page. A tenant stops on an empty page, a short page, or once the
    first-reported total is reached. A tenant that fails is recorded in
    `f.warnings` and the rest carry on.
    """
    cfg = f.source_cfg("workday")
    # `or` would turn an explicit 0 (e.g. detail_cap: 0 to skip descriptions)
    # back into the default, so test for None instead.
    pages = int(cfg["pages"]) if cfg.get("pages") is not None else 40
    detail_cap = int(cfg["detail_cap"]) if cfg.get("detail_cap") is not None else 200
    delay = float(cfg.get("delay", 0.4))
    page_size = 20
    hint = role_hint(f.cfg, cfg)
    jobs: List[Job] = []

    for entry in cfg.get("companies") or []:
        if not isinstance(entry, dict):
            continue
        tenant = str(entry.get("tenant") or "").strip()
        site = str(entry.get("site") or "").strip()
        wd = str(entry.get("wd") or "wd3").strip()
        name = str(entry.get("name") or tenant.title())
        if not tenant or not site:
            continue
        label = "%s/%s" % (tenant, site)
        client = Fetcher(f.cfg)
        base = "https://%s.%s.myworkdayjobs.com/wday/cxs/%s/%s" % (tenant, wd, tenant, site)
        offset = 0
        details = 0
        known_total = 0
        for _page in range(pages):
            payload = {"appliedFacets": {}, "limit": page_size, "offset": offset, "searchText": ""}
            try:
                data = client.get_json(base + "/jobs", method="POST", json_body=payload)
            except SourceError as exc:
                f.warnings.append("workday %s: page at offset %d failed (%s)" % (label, offset, exc))
                break
            postings = data.get("jobPostings") or []
            reported = int(data.get("total") or 0)
            if reported > 0:
                known_total = reported
            if not postings:
                if offset == 0:
                    f.warnings.append("workday %s: no postings returned (check tenant/site/wd)" % label)
                break
            for raw in postings:
                path = str(raw.get("externalPath") or "")
                title = clean_html(raw.get("title"))
                location = clean_html(raw.get("locationsText"))
                job = Job(
                    source="workday",
                    external_id=path or title,
                    company=name,
                    title=title,
                    location=location,
                    url="https://%s.%s.myworkdayjobs.com/%s%s" % (tenant, wd, site, path),
                    description="",
                    posted_at=_workday_posted(raw.get("postedOn")),
                    remote="remote" in location.lower(),
                    raw=raw,
                )
                # Details cost one request each. Spend the budget on titles that
                # look like the roles you search for, not on the first N
                # postings, which for a bank means branch staff.
                wanted = hint is None or bool(hint.search(title or ""))
                if path and details < detail_cap and wanted:
                    try:
                        detail = client.get_json(base + path)
                        info = detail.get("jobPostingInfo") or {}
                        job.description = clean_html(
                            info.get("jobDescription") or info.get("jobDescriptionText")
                        )
                        details += 1
                        time.sleep(delay)
                    except SourceError:
                        pass
                jobs.append(job)
            offset += len(postings)
            if len(postings) < page_size or (known_total and offset >= known_total):
                break
            time.sleep(delay)
    return jobs


REGISTRY: Dict[str, Callable[[Fetcher, Search], List[Job]]] = {
    "remotive": remotive,
    "arbeitnow": arbeitnow,
    "remoteok": remoteok,
    "adzuna": adzuna,
    "jooble": jooble,
    "usajobs": usajobs,
    "greenhouse": greenhouse,
    "lever": lever,
    "workable": workable,
    "smartrecruiters": smartrecruiters,
    "ashby": ashby,
    "workday": workday,
}


#: Sources whose output depends on the search keywords. Arbeitnow and RemoteOK
#: return the whole feed regardless of keywords, so they are cached per run.
_KEYWORD_SOURCES = {"remotive", "adzuna", "jooble", "usajobs"}
_BOARD_SOURCES = {"greenhouse", "lever", "workable", "smartrecruiters", "ashby", "workday"}

#: Sources that return their whole current feed in one fetch. Only the company
#: boards qualify: RemoteOK caps its response at ~100 items, Arbeitnow is
#: paginated, and Workday is capped by `pages` — absence from any of them is a
#: window artefact, not a closure.
_FULL_FEED_SOURCES: set = set()

#: Board sources that are still windowed, so they must never close a listing.
_CAPPED_SOURCES = {"workday"}


def is_full_feed(name: str, cfg: Config) -> bool:
    """True when a successful fetch proves the source's complete listing set.

    Only then does absence from the results mean a job has been taken down.
    """
    if name in _CAPPED_SOURCES:
        return False
    if name in _FULL_FEED_SOURCES:
        return True
    if name in _BOARD_SOURCES:
        return not bool((cfg.sources.get(name) or {}).get("prefilter", True))
    return False


def _search_dependent(name: str, cfg: Config) -> bool:
    if name in _KEYWORD_SOURCES:
        return True
    if name in _BOARD_SOURCES:
        # A board fetched without a local keyword prefilter is search-agnostic.
        return bool((cfg.sources.get(name) or {}).get("prefilter", True))
    return False  # remoteok returns the whole feed regardless


def _run_source(cfg: Config, name: str, search: Search) -> Tuple[str, List[Job], Optional[str]]:
    """Fetch one source. Each call gets its own session so runs can overlap."""
    fn = REGISTRY.get(name)
    if fn is None:
        return name, [], "unknown source (known: %s)" % ", ".join(sorted(REGISTRY))
    fetcher = Fetcher(cfg)
    try:
        jobs = fn(fetcher, search)
    except Exception as exc:  # one bad source must not kill the run
        return name, [], "%s: %s" % (type(exc).__name__, exc)
    if fetcher.warnings:
        summary = "; ".join(fetcher.warnings[:4])
        extra = len(fetcher.warnings) - 4
        if extra > 0:
            summary += "; +%d more" % extra
        if not jobs:
            return name, [], summary
        return name, jobs, "partial: " + summary
    return name, jobs, None


def fetch_all(
    cfg: Config,
    search: Search,
    only: Optional[str] = None,
    cache: Optional[Dict[str, List[Job]]] = None,
) -> List[Tuple[str, List[Job], Optional[str]]]:
    """Fetch every configured source. Returns [(source, jobs, error_or_None)] in config order.

    Sources hit different hosts, so they are fetched concurrently; each source
    still paces its own requests. `http.parallel: false` restores serial mode.
    """
    cache = {} if cache is None else cache
    names = [n for n in cfg.sources_for(search) if not only or n == only.lower()]

    results: Dict[str, Tuple[str, List[Job], Optional[str]]] = {}
    pending: List[str] = []
    for name in names:
        if name in cache and not _search_dependent(name, cfg):
            results[name] = (name, cache[name], None)
        else:
            pending.append(name)

    http = cfg.raw.get("http") or {}
    parallel = str(http.get("parallel", True)).strip().lower() not in ("false", "0", "no")
    workers = max(1, int(http.get("max_workers", 4) or 4))

    if parallel and len(pending) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(workers, len(pending))) as pool:
            for name, jobs, error in pool.map(
                lambda n: _run_source(cfg, n, search), pending
            ):
                results[name] = (name, jobs, error)
    else:
        for name in pending:
            results[name] = _run_source(cfg, name, search)

    ordered: List[Tuple[str, List[Job], Optional[str]]] = []
    for name in names:
        entry = results[name]
        if entry[1] and not _search_dependent(name, cfg):
            cache[name] = entry[1]
        ordered.append(entry)
    return ordered
