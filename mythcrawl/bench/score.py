"""Score a MythCrawl output directory against ground truth.

Truth sources:
- OpenAPI / Swagger JSON (`paths` → methods), e.g. crAPI's crapi-openapi-spec.json
- a text list, one `METHOD /path` per line (`#` comments; `{x}` / `:x` placeholders)
- an Express source file (`app.get('/rest/...')` + finale-style `endpoints: [`/api/${name}s`, ...]` resources)

Found endpoints come from `role_endpoints_<role>.json` written by every scan / `get_report`:
- observed = the role really sent it (incl. writes held by the safety brake: the API and its body are known)
- mapped   = observed + endpoints only seen in the static map (JS / OpenAPI)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from mythcrawl.analysis.normalizer import is_id_like_segment

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_PLACEHOLDER_RE = re.compile(r"^(\{[^}]*\}|:[A-Za-z_][A-Za-z0-9_]*|\$\{[^}]*\}|\*)$")


def canon_path(path: str) -> str:
    """Comparable path template: no query/fragment, every parameter or id-like segment → {id}."""
    path = (path or "/").split("?", 1)[0].split("#", 1)[0].strip()
    out = []
    for seg in path.split("/"):
        if not seg:
            continue
        out.append("{id}" if _PLACEHOLDER_RE.match(seg) or is_id_like_segment(seg) else seg)
    return "/" + "/".join(out)


def canon_key(method: str, path: str) -> str:
    return f"{method.upper()} {canon_path(path)}"


# ------------------------------------------------------------------ truth loaders

def truth_from_openapi(data: dict) -> Set[str]:
    base = ""
    if isinstance(data.get("basePath"), str):
        base = data["basePath"].rstrip("/")
    keys = set()
    for raw, ops in (data.get("paths") or {}).items():
        if not isinstance(ops, dict):
            continue
        for m in ops:
            if m.upper() in HTTP_METHODS:
                keys.add(canon_key(m, base + raw))
    return keys


def truth_from_text(text: str) -> Set[str]:
    keys = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0].upper() in HTTP_METHODS:
            keys.add(canon_key(parts[0], parts[1]))
    return keys


_EXPRESS_ROUTE_RE = re.compile(r"""\bapp\.(get|post|put|patch|delete)\(\s*['"`]([^'"`]+)['"`]""")
_FINALE_RE = re.compile(r"""endpoints:\s*\[\s*`([^`]*)\$\{name\}([^`]*)`\s*,\s*`([^`]*)\$\{name\}([^`]*)`""")
_AUTO_NAMES_RE = re.compile(r"""\{\s*name:\s*'([A-Za-z]+)'""")


def truth_from_express(source: str, prefixes: Tuple[str, ...] = ("/api", "/rest", "/b2b")) -> Set[str]:
    keys = set()
    for m, path in _EXPRESS_ROUTE_RE.findall(source):
        if path.startswith(prefixes):
            keys.add(canon_key(m, path))
    fin = _FINALE_RE.search(source)
    if fin:
        list_pre, list_suf, item_pre, item_suf = fin.groups()
        for name in _AUTO_NAMES_RE.findall(source):
            coll, item = f"{list_pre}{name}{list_suf}", f"{item_pre}{name}{item_suf}"
            keys |= {canon_key("GET", coll), canon_key("POST", coll),
                     canon_key("GET", item), canon_key("PUT", item), canon_key("DELETE", item)}
    return keys


def load_truth(path: Path) -> Set[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in (".ts", ".js"):
        return truth_from_express(text)
    if text.lstrip().startswith("{"):
        return truth_from_openapi(json.loads(text))
    return truth_from_text(text)


# ------------------------------------------------------------------ found endpoints

@dataclass
class RoleFound:
    role: str
    observed: Set[str] = field(default_factory=set)
    mapped: Set[str] = field(default_factory=set)
    seconds: Optional[float] = None


def _iso(ts: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def load_found(run_dir: Path) -> Dict[str, RoleFound]:
    out: Dict[str, RoleFound] = {}
    for f in sorted(run_dir.glob("role_endpoints_*.json")):
        run = json.loads(f.read_text(encoding="utf-8"))
        rf = RoleFound(role=run["role_label"])
        for ep in run.get("endpoints", []):
            if ep.get("method") == "GRAPHQL" or ep.get("is_background_polling"):
                continue
            key = canon_key(ep["method"], ep["path_template"])
            rf.mapped.add(key)
            if not ep.get("is_ghost_static"):
                rf.observed.add(key)
        a, b = _iso(run.get("started_at", "")), _iso(run.get("finished_at", ""))
        if a and b:
            rf.seconds = (b - a).total_seconds()
        out[rf.role] = rf
    if not out:
        raise FileNotFoundError(f"no role_endpoints_*.json in {run_dir} (run a scan / get_report first)")
    return out


# ------------------------------------------------------------------ scoring

@dataclass
class Score:
    name: str
    truth: int
    observed_hit: int
    mapped_hit: int
    get_truth: int
    get_observed_hit: int
    extras: List[str]
    missing: List[str]
    seconds: Optional[float] = None

    @property
    def observed_recall(self) -> float:
        return round(100.0 * self.observed_hit / self.truth, 1) if self.truth else 0.0

    @property
    def mapped_recall(self) -> float:
        return round(100.0 * self.mapped_hit / self.truth, 1) if self.truth else 0.0

    @property
    def get_recall(self) -> float:
        return round(100.0 * self.get_observed_hit / self.get_truth, 1) if self.get_truth else 0.0

    def as_dict(self) -> dict:
        return {"name": self.name, "truth": self.truth, "observed": self.observed_hit,
                "observed_recall": self.observed_recall, "mapped": self.mapped_hit, "mapped_recall": self.mapped_recall,
                "get_truth": self.get_truth, "get_observed": self.get_observed_hit, "get_recall": self.get_recall,
                "seconds": self.seconds, "extras": self.extras, "missing": self.missing}


def score(truth: Set[str], observed: Iterable[str], mapped: Iterable[str], name: str,
          seconds: Optional[float] = None) -> Score:
    obs, mp = set(observed), set(mapped) | set(observed)
    gets = {k for k in truth if k.startswith("GET ")}
    return Score(name=name, truth=len(truth), observed_hit=len(truth & obs), mapped_hit=len(truth & mp),
                 get_truth=len(gets), get_observed_hit=len(gets & obs),
                 extras=sorted(obs - truth), missing=sorted(truth - mp), seconds=seconds)


def score_run(run_dir: Path, truth: Set[str]) -> List[Score]:
    found = load_found(run_dir)
    rows = [score(truth, rf.observed, rf.mapped, rf.role, rf.seconds) for rf in found.values()]
    all_obs = set().union(*(rf.observed for rf in found.values()))
    all_map = set().union(*(rf.mapped for rf in found.values()))
    secs = [rf.seconds for rf in found.values() if rf.seconds is not None]
    rows.append(score(truth, all_obs, all_map, "ALL (union)", sum(secs) if secs else None))
    return rows
