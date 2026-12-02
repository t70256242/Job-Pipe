"""Reading and writing the one config file safely.

* Edits to a section keep your comments when `ruamel.yaml` is installed;
  without it the file is rewritten by PyYAML (comments lost, a backup kept).
* Nothing is written unless the resulting file loads as a valid configuration.
* Every write makes a timestamped backup and is atomic (temp file + rename).
* Secrets live in `.env`, never in the YAML. Values are write-only here.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from ..config import Config, ConfigError, load_config

try:  # optional: comment-preserving round trip
    from ruamel.yaml import YAML as _RuamelYAML  # type: ignore

    HAS_RUAMEL = True
except Exception:  # pragma: no cover - depends on the environment
    _RuamelYAML = None
    HAS_RUAMEL = False

BACKUP_KEEP = 30
MAX_CONFIG_BYTES = 512 * 1024
ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


class ConfigWriteError(ValueError):
    """The proposed config is invalid; nothing was written."""


def _plain(value: Any) -> Any:
    """JSON round trip: strips ruamel/PyYAML container types for comparison."""
    return json.loads(json.dumps(value, default=str))


def _merge(old: Any, new: Any) -> Any:
    """Update `old` (a ruamel container) in place so `new` is the result.

    Keeping the old objects is what preserves their comments. Dicts merge by
    key; lists of named dicts are matched by `name`, other lists by position.
    """
    if isinstance(old, dict) and isinstance(new, dict):
        for key in list(old.keys()):
            if key not in new:
                del old[key]
        for key, value in new.items():
            old[key] = _merge(old[key], value) if key in old else value
        return old
    if isinstance(old, list) and isinstance(new, list):
        named = {o.get("name"): o for o in old if isinstance(o, dict) and o.get("name") is not None}
        merged: List[Any] = []
        for i, item in enumerate(new):
            if isinstance(item, dict) and item.get("name") in named:
                merged.append(_merge(named[item["name"]], item))
            elif named or i >= len(old) or isinstance(item, dict) != isinstance(old[i], dict):
                merged.append(item)
            else:
                merged.append(_merge(old[i], item))
        old[:] = merged
        return old
    return new


class ConfigFile:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    # ---------------------------------------------------------------- read
    def exists(self) -> bool:
        return self.path.is_file()

    def read_text(self) -> str:
        return self.path.read_text(encoding="utf-8")

    def data(self) -> Dict[str, Any]:
        loaded = yaml.safe_load(self.read_text()) or {}
        if not isinstance(loaded, dict):
            raise ConfigWriteError("config.yaml must be a mapping at the top level")
        return loaded

    # --------------------------------------------------------------- write
    def _validate_text(self, text: str) -> Config:
        if len(text.encode("utf-8")) > MAX_CONFIG_BYTES:
            raise ConfigWriteError("config is too large")
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ConfigWriteError("not valid YAML: %s" % str(exc).splitlines()[0]) from exc
        if not isinstance(parsed, dict):
            raise ConfigWriteError("config must be a YAML mapping")
        # load_config reads from a path, so validate a sibling temp file.
        fd, tmp = tempfile.mkstemp(prefix=".validate-", suffix=".yaml", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            return load_config(tmp)
        except ConfigError as exc:
            raise ConfigWriteError(str(exc)) from exc
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def backups_dir(self) -> Path:
        return self.path.parent / "data" / "config_backups"

    def _backup(self) -> Optional[Path]:
        if not self.exists():
            return None
        folder = self.backups_dir()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = folder / ("config-%s.yaml" % stamp)
        shutil.copy2(self.path, target)
        for old in sorted(folder.glob("config-*.yaml"))[:-BACKUP_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
        return target

    def write_text(self, text: str) -> Config:
        """Validate, back up, then atomically replace the config file."""
        text = text.replace("\r\n", "\n")
        cfg = self._validate_text(text)
        self._backup()
        fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text if text.endswith("\n") else text + "\n")
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return cfg

    def set_section(self, name: str, value: Any) -> Tuple[Config, bool]:
        """Replace one top-level section. Returns (config, comments_preserved)."""
        if not re.fullmatch(r"[a-z_]{2,30}", name or ""):
            raise ConfigWriteError("bad section name")
        value = _plain(value)
        text = self.read_text() if self.exists() else ""
        preserved = False
        new_text: Optional[str] = None
        if HAS_RUAMEL and text.strip():
            try:
                rt = _RuamelYAML(typ="rt")
                rt.preserve_quotes = True
                rt.width = 4096
                rt.indent(mapping=2, sequence=4, offset=2)
                doc = rt.load(text)
                if hasattr(doc, "keys"):
                    doc[name] = _merge(doc[name], value) if name in doc else value
                    buf = io.StringIO()
                    rt.dump(doc, buf)
                    candidate = buf.getvalue()
                    check = yaml.safe_load(candidate) or {}
                    if _plain(check.get(name)) == value:
                        new_text, preserved = candidate, True
            except Exception:
                new_text = None
        if new_text is None:
            current = self.data() if text.strip() else {}
            current[name] = value
            new_text = yaml.safe_dump(current, sort_keys=False, allow_unicode=True, width=100, default_flow_style=False)
        return self.write_text(new_text), preserved

    # ------------------------------------------------------------- backups
    def list_backups(self) -> List[Dict[str, Any]]:
        folder = self.backups_dir()
        if not folder.is_dir():
            return []
        out = []
        for p in sorted(folder.glob("config-*.yaml"), reverse=True):
            out.append({"name": p.name, "bytes": p.stat().st_size, "modified": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")})
        return out

    def restore(self, name: str) -> Config:
        if not re.fullmatch(r"config-[0-9\-]+\.yaml", name or ""):
            raise ConfigWriteError("unknown backup")
        source = self.backups_dir() / name
        if not source.is_file():
            raise ConfigWriteError("unknown backup")
        return self.write_text(source.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ secrets
def referenced_env_names(config_text: str) -> List[str]:
    return sorted(set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)\}", config_text)))


def read_env(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            text = line.strip()
            if text and not text.startswith("#") and "=" in text:
                key, _, value = text.partition("=")
                values[key.strip()] = value.strip().strip("'\"")
    return values


def env_status(path: Path, wanted: List[str]) -> List[Dict[str, Any]]:
    """Which secrets are set. Values are never returned."""
    present = read_env(path)
    names = sorted(set(wanted) | {k for k in present if ENV_KEY.match(k)})
    return [{"name": n, "set": bool(present.get(n) or os.environ.get(n)), "referenced": n in wanted} for n in names]


def write_env(path: Path, updates: Dict[str, Optional[str]]) -> None:
    """Set or clear (None/'') keys, keeping other lines and comments. Mode 0600."""
    for key, value in updates.items():
        if not ENV_KEY.match(key):
            raise ConfigWriteError("secret names are UPPER_CASE letters, digits and underscores")
        if value is not None and ("\n" in value or "\r" in value or len(value) > 500):
            raise ConfigWriteError("secret values must be a single line under 500 characters")
        if value and "'" in value and '"' in value:
            raise ConfigWriteError("secret values cannot contain both ' and \" characters")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    remaining = dict(updates)
    out: List[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in remaining:
            value = remaining.pop(key)
            if value:
                out.append("%s=%s" % (key, _quote(value)))
            continue
        out.append(line)
    for key, value in remaining.items():
        if value:
            out.append("%s=%s" % (key, _quote(value)))
    fd, tmp = tempfile.mkstemp(prefix=".env-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(out).rstrip("\n") + "\n")
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    for key, value in updates.items():  # make the change effective for new tasks
        if value:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)


def _quote(value: str) -> str:
    if not re.search(r"[\s#'\"]", value):
        return value
    return '"%s"' % value if "'" in value else "'%s'" % value
