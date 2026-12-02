from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


class ConfigError(Exception):
    pass


_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

REMOTE_MODES = ("any", "only", "exclude")


def _expand_env(value: Any) -> Any:
    """Replace ${VAR} with the environment value (empty string if unset)."""
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    return value


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base or {})
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value).strip()]


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class VisaRules:
    """How to treat visa sponsorship for one search."""

    needs_sponsorship: bool = True
    allow_unknown: bool = True
    drop_explicit_refusals: bool = True
    boost: float = 1.0          # extra weight multiplier for the visa component

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "VisaRules":
        data = data or {}
        return cls(
            needs_sponsorship=_as_bool(data.get("needs_sponsorship"), True),
            allow_unknown=_as_bool(data.get("allow_unknown"), True),
            drop_explicit_refusals=_as_bool(data.get("drop_explicit_refusals"), True),
            boost=float(data.get("boost", 1.0) or 1.0),
        )


@dataclass
class Search:
    """One named job search. All fields come from config."""

    name: str
    #: Set `enabled: false` to park a search without deleting it.
    enabled: bool = True
    keywords: List[str] = field(default_factory=list)
    locations: List[str] = field(default_factory=list)
    #: Cities that should outrank other accepted locations (e.g. London).
    location_priority: List[str] = field(default_factory=list)
    remote: str = "any"
    salary_min: Optional[int] = None
    seniority_include: List[str] = field(default_factory=list)
    seniority_exclude: List[str] = field(default_factory=list)
    exclude_companies: List[str] = field(default_factory=list)
    exclude_title_keywords: List[str] = field(default_factory=list)
    location_exclude: List[str] = field(default_factory=list)
    # off | token | domain  (see filters.title_matches)
    title_filter: str = "domain"
    sources: Optional[List[str]] = None       # None -> every enabled source
    visa: VisaRules = field(default_factory=VisaRules)
    min_score: float = 0.0
    max_results: int = 200
    extra_exclusions: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> "Search":
        remote = str(data.get("remote", "any") or "any").strip().lower()
        if remote not in REMOTE_MODES:
            raise ConfigError(
                "search '%s': remote must be one of %s (got %r)"
                % (name, ", ".join(REMOTE_MODES), remote)
            )
        salary = data.get("salary_min")
        sources = data.get("sources")
        title_filter = str(data.get("title_filter", "domain") or "domain").strip().lower()
        if title_filter not in ("off", "token", "domain"):
            raise ConfigError(
                "search '%s': title_filter must be off, token or domain (got %r)"
                % (name, title_filter)
            )
        return cls(
            name=name,
            enabled=_as_bool(data.get("enabled"), True),
            keywords=as_list(data.get("keywords")),
            locations=as_list(data.get("locations")),
            location_priority=as_list(data.get("location_priority")),
            remote=remote,
            salary_min=int(salary) if salary not in (None, "", 0) else None,
            seniority_include=as_list(data.get("seniority_include")),
            seniority_exclude=as_list(data.get("seniority_exclude")),
            exclude_companies=[c.lower() for c in as_list(data.get("exclude_companies"))],
            exclude_title_keywords=[k.lower() for k in as_list(data.get("exclude_title_keywords"))],
            location_exclude=[l.lower() for l in as_list(data.get("location_exclude"))],
            title_filter=title_filter,
            sources=[s.lower() for s in as_list(sources)] if sources else None,
            visa=VisaRules.from_dict(data.get("visa")),
            min_score=float(data.get("min_score", 0) or 0),
            max_results=int(data.get("max_results", 200) or 200),
            extra_exclusions=as_list(data.get("extra_exclusions")),
        )


@dataclass
class Config:
    path: Path
    raw: Dict[str, Any]
    searches: List[Search]
    sources: Dict[str, Dict[str, Any]]
    scoring: Dict[str, Any]
    profile: Dict[str, Any]
    paths: Dict[str, str]
    hooks: Dict[str, Any] = field(default_factory=dict)
    salary: Dict[str, Any] = field(default_factory=dict)
    #: field-specific vocabulary for resume/advert skill matching (see config.yaml)
    vocabulary: Dict[str, Any] = field(default_factory=dict)
    #: title-matching tuning (see config.yaml)
    matching: Dict[str, Any] = field(default_factory=dict)
    #: memoised derived values (e.g. parsed resume skills); not user config
    cache: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    # --- paths -------------------------------------------------------
    @property
    def root(self) -> Path:
        return self.path.parent

    def resolve(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else (self.root / p)

    @property
    def db_path(self) -> Path:
        return self.resolve(self.paths.get("db", "data/jobs.sqlite"))

    @property
    def out_dir(self) -> Path:
        return self.resolve(self.paths.get("out", "out"))

    @property
    def templates_dir(self) -> Path:
        return self.resolve(self.paths.get("templates", "templates"))

    @property
    def active_searches(self) -> List[Search]:
        """Searches not switched off with `enabled: false`."""
        return [s for s in self.searches if s.enabled]

    def search(self, name: str) -> Search:
        for s in self.searches:
            if s.name == name:
                return s
        known = ", ".join(s.name for s in self.searches) or "(none)"
        raise ConfigError("unknown search %r; configured: %s" % (name, known))

    def enabled_sources(self) -> List[str]:
        return [k for k, v in self.sources.items() if _as_bool((v or {}).get("enabled"), False)]

    def sources_for(self, search: Search) -> List[str]:
        enabled = self.enabled_sources()
        if search.sources is None:
            return enabled
        return [s for s in enabled if s in [x.lower() for x in search.sources]]


def load_dotenv(path: Path) -> int:
    """Load KEY=value lines from a .env file into os.environ (never overriding).

    Deliberately tiny: no interpolation, no export keyword games. Real
    environment variables always win over the file. Returns how many were set.
    """
    if not path.is_file():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        if text.lower().startswith("export "):
            text = text[7:].lstrip()
        key, _, value = text.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) and key not in os.environ:
            os.environ[key] = value
            count += 1
    return count


EXAMPLE_NAME = "config.example.yaml"


def init_config(path: str, force: bool = False) -> Path:
    """Create `config.yaml` from the shipped `config.example.yaml`.

    There is exactly one configuration file. The example is the documented
    template; `config.yaml` is yours and is git-ignored.
    """
    target = Path(path).expanduser()
    example = target.with_name(EXAMPLE_NAME)
    if target.exists() and not force:
        return target
    if not example.is_file():
        raise ConfigError("cannot create %s: %s is missing" % (target.name, example.name))
    target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    return target


def load_config(path: str) -> Config:
    p = Path(path).expanduser()
    if not p.exists():
        hint = ""
        if p.with_name(EXAMPLE_NAME).is_file():
            hint = " (create it with: python -m jobpipe init)"
        raise ConfigError("config file not found: %s%s" % (p, hint))
    load_dotenv(p.parent / ".env")
    with p.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    raw = _expand_env(raw)

    defaults = raw.get("defaults") or {}
    search_blocks = raw.get("searches") or []
    if not search_blocks:
        raise ConfigError("config must define at least one entry under 'searches'")

    searches: List[Search] = []
    seen = set()
    for block in search_blocks:
        if not isinstance(block, dict) or not block.get("name"):
            raise ConfigError("every search needs a 'name'")
        name = str(block["name"]).strip()
        if name in seen:
            raise ConfigError("duplicate search name: %s" % name)
        seen.add(name)
        merged = _deep_merge(defaults, block)
        searches.append(Search.from_dict(name, merged))

    return Config(
        path=p,
        raw=raw,
        searches=searches,
        sources=raw.get("sources") or {},
        scoring=raw.get("scoring") or {},
        profile=raw.get("profile") or {},
        paths=raw.get("paths") or {},
        hooks=raw.get("hooks") or {},
        salary=raw.get("salary") or {},
        vocabulary=raw.get("vocabulary") or {},
        matching=raw.get("matching") or {},
    )
