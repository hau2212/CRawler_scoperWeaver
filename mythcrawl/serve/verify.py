"""Tier 2 — bulk verification of the API map, per role (T-25).

Every GET endpoint the map knows (JS call sites, OpenAPI, other roles' traffic, REST-convention siblings) is sent
once for each role through that role's own browser context (its cookies, its egress port, tags pinned by the
session). The answer classifies the endpoint for that role:

    reached (2xx) · denied (401/403, redirect) · error (5xx) · absent (404/405/501 or a "soft 404")

Only GET. Never destructive-looking or logout URLs. `{id}` is filled with real ids harvested from responses
(the role's own first, then other roles' — the latter is what a BOLA check needs), never a blind guess.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set

from mythcrawl.browser.driver import LOGOUT_PATTERN
from mythcrawl.models import LiveIdRecord
from mythcrawl.network.safety import is_destructive_get_url

ABSENT_STATUSES = {404, 405, 410, 501}
PROBE_SEGMENT = "zz-mythcrawl-404-check"


@dataclass
class Candidate:
    template: str          # "/api/Feedbacks/{id}"
    path: str              # concrete path to send
    source: str            # "map" | "other-role" | "rest-guess"


@dataclass
class Outcome:
    template: str
    path: str
    source: str
    status: Optional[int]
    verdict: str           # reached | denied | error | absent | skipped
    content_type: str = ""


@dataclass
class NotFoundSignature:
    """What a missing path looks like on this server (SPAs answer 200 index.html, some frameworks 500)."""
    status: int
    content_type: str
    length: int
    digest: str = ""

    def matches(self, status: int, content_type: str, body: str, length: int, path: str) -> bool:
        """`body` may be a preview; `length` is the full body length."""
        if status != self.status or _main_type(content_type) != self.content_type:
            return False
        normalized = body.replace(path, PROBE_SEGMENT) if path else body
        if self.digest and hashlib.sha1(normalized.encode("utf-8", "ignore")).hexdigest() == self.digest:
            return True
        return abs(length - self.length) <= max(32, int(self.length * 0.05))


def _main_type(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def probe_prefix(template: str) -> str:
    """Bucket for soft-404 signatures: the first path segment ("/api/Users/{id}" -> "/api")."""
    first = next((s for s in template.split("/") if s and s != "{id}"), "")
    return "/" + first if first else "/"


def signature_from(status: int, content_type: str, body: str, length: int, probe_path: str) -> NotFoundSignature:
    normalized = body.replace(probe_path, PROBE_SEGMENT)
    return NotFoundSignature(status=status, content_type=_main_type(content_type), length=length,
                             digest=hashlib.sha1(normalized.encode("utf-8", "ignore")).hexdigest())


# ------------------------------------------------------------------ candidates

def rest_siblings(templates: Iterable[str]) -> Set[str]:
    """REST convention: a collection usually has GET list + GET item, and an item its collection."""
    out: Set[str] = set()
    for t in templates:
        if t.endswith("/{id}"):
            out.add(t[: -len("/{id}")] or "/")
        elif "{id}" not in t.rsplit("/", 1)[-1] and t.count("/") >= 2:
            out.add(t.rstrip("/") + "/{id}")
    return {t for t in out if t.count("/") >= 2}


def _norm_word(s: str) -> str:
    s = s.lower().replace("-", "").replace("_", "")
    for suf in ("ids", "id", "es", "s"):
        if s.endswith(suf) and len(s) > len(suf) + 2:
            s = s[: -len(suf)]
            break
    return s


def fill_ids(template: str, own: Sequence[LiveIdRecord], others: Sequence[LiveIdRecord],
             per_template: int = 2) -> List[str]:
    """Concrete paths for a template, ids taken from harvested responses matching the segment before `{id}`."""
    if "{id}" not in template:
        return [template]
    segs = template.split("/")
    choices: List[List[str]] = []
    for i, seg in enumerate(segs):
        if seg != "{id}":
            continue
        word = _norm_word(segs[i - 1]) if i > 0 else ""
        vals: List[str] = []
        for pool in (own, others):
            for rec in pool:
                if word and _norm_word(rec.resource_hint) == word and rec.id_value not in vals:
                    vals.append(rec.id_value)
                if len(vals) >= per_template:
                    break
        if not vals:
            return []
        choices.append(vals)
    out = []
    for k in range(max(len(c) for c in choices)):
        it = iter(c[min(k, len(c) - 1)] for c in choices)
        out.append("/".join(next(it) if s == "{id}" else s for s in segs))
    return out


# Bulk verification sends GETs nobody clicked, so it is stricter than the UI guard: a path segment containing any
# of these verbs as a word (delete-all, removeItem, change_password, ...) is never sent automatically.
_DANGER_WORDS = {
    "delete", "del", "remove", "destroy", "drop", "purge", "wipe", "truncate", "erase", "erasure", "reset", "clear",
    "flush", "deactivate", "disable", "enable", "activate", "cancel", "revoke", "approve", "reject", "unsubscribe",
    "subscribe", "transfer", "pay", "checkout", "send", "publish", "execute", "exec", "run", "trigger", "import",
    "sync", "kill", "terminate", "logout", "logoff", "signout", "change", "update", "edit", "modify", "set", "create",
    "add", "save", "submit", "confirm", "verify", "upload", "restore", "rollback", "refund", "mint", "redeem", "apply",
}
_WORD_SPLIT_RE = re.compile(r"[-_.~]+|(?<=[a-z0-9])(?=[A-Z])")


def _segment_words(path: str) -> Set[str]:
    words: Set[str] = set()
    for seg in path.split("?", 1)[0].split("/"):
        words |= {w.lower() for w in _WORD_SPLIT_RE.split(seg) if w}
    return words


def is_safe_get(path: str) -> bool:
    return (not is_destructive_get_url(path) and not LOGOUT_PATTERN.search(path)
            and not (_segment_words(path) & _DANGER_WORDS))


@dataclass
class VerifyPlan:
    candidates: List[Candidate] = field(default_factory=list)
    unfillable: List[str] = field(default_factory=list)   # templates with {id} but no real id seen yet


def plan_for_role(map_gets: Set[str], other_role_gets: Set[str], already_seen: Set[str],
                  all_known_templates: Set[str], own_ids: Sequence[LiveIdRecord],
                  other_ids: Sequence[LiveIdRecord], limit: int = 300) -> VerifyPlan:
    plan = VerifyPlan()
    sources: Dict[str, str] = {}
    for t in sorted(map_gets):
        sources.setdefault(t, "map")
    for t in sorted(other_role_gets):
        sources.setdefault(t, "other-role")
    for t in sorted(rest_siblings(all_known_templates)):
        sources.setdefault(t, "rest-guess")
    for template, source in sources.items():
        if template in already_seen or not is_safe_get(template):
            continue
        paths = fill_ids(template, own_ids, other_ids)
        if not paths:
            if source != "rest-guess":       # a guess without an id is not worth the agent's time
                plan.unfillable.append(template)
            continue
        for p in paths:
            plan.candidates.append(Candidate(template=template, path=p, source=source))
        if len(plan.candidates) >= limit:
            break
    return plan


def classify_candidate(c: "Candidate", status: Optional[int], content_type: str, soft404: bool) -> str:
    """A REST-convention guess only counts when the server really serves it (2xx) or guards it (401/403):
    a 5xx on a guessed path usually means "no such route"."""
    verdict = classify(status, content_type, soft404)
    if c.source == "rest-guess" and verdict == "error":
        return "absent"
    return verdict


def classify(status: Optional[int], content_type: str, soft404: bool) -> str:
    if status is None:
        return "error"
    if status in ABSENT_STATUSES or soft404:
        return "absent"
    if 200 <= status < 300:
        # an HTML page answering an API GET is the SPA shell, not the endpoint
        return "absent" if _main_type(content_type) == "text/html" else "reached"
    if status in (401, 403) or 300 <= status < 400:
        return "denied"
    return "error"

