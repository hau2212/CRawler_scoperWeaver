"""Per-role egress policy shared by the mitmproxy addon and the tests (no mitmproxy import here).

One listening port == one role. Whatever client sends through port 8081 (the role's browser, the agent's
http_request, a tester's curl) leaves with exactly that role's tags and session — the port is the identity,
the agent never chooses tags or tokens.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, MutableMapping, Optional, Tuple
from urllib.parse import urlparse


@dataclass
class RoleEgress:
    role: str
    tags: Dict[str, str] = field(default_factory=dict)
    # Session headers (JWT / API key): ALWAYS overwritten, like tags
    headers: Dict[str, str] = field(default_factory=dict)
    # Session cookie string for clients that send none (curl, scripts); browsers keep their own jar
    cookie: str = ""


@dataclass
class EgressMap:
    scope_hosts: List[str] = field(default_factory=list)
    ports: Dict[int, RoleEgress] = field(default_factory=dict)
    flow_log: str = ""

    def to_json(self) -> str:
        return json.dumps(
            {
                "scope_hosts": self.scope_hosts,
                "flow_log": self.flow_log,
                "ports": {
                    str(p): {"role": r.role, "tags": r.tags, "headers": r.headers, "cookie": r.cookie}
                    for p, r in self.ports.items()
                },
            },
            ensure_ascii=False,
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> "EgressMap":
        raw = json.loads(text or "{}")
        ports = {
            int(p): RoleEgress(role=v.get("role", ""), tags=dict(v.get("tags") or {}),
                               headers=dict(v.get("headers") or {}), cookie=str(v.get("cookie") or ""))
            for p, v in (raw.get("ports") or {}).items()
        }
        return cls(scope_hosts=list(raw.get("scope_hosts") or []), ports=ports, flow_log=str(raw.get("flow_log") or ""))

    def write(self, path: Path) -> None:
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(self.to_json(), encoding="utf-8")
        os.replace(tmp, path)


def host_in_scope(host: str, scope_hosts: List[str], port: Optional[int] = None) -> bool:
    """Same matching as CrawlerConfig.is_host_in_scope: exact host, host:port, or *.wildcard."""
    host = (host or "").lower().strip("[]")
    netloc = f"{host}:{port}" if port else host
    for allowed in scope_hosts:
        a = allowed.lower()
        if a in (host, netloc):
            return True
        if a.startswith("*.") and host.endswith(a[1:]):
            return True
    return False


def url_in_scope(url: str, scope_hosts: List[str]) -> bool:
    p = urlparse(url)
    return host_in_scope(p.hostname or "", scope_hosts, p.port)


def overwrite_headers(headers: MutableMapping[str, str], values: Dict[str, str]) -> None:
    """Case-insensitive overwrite (never append) — works on dicts and on mitmproxy's Headers."""
    for key, value in values.items():
        for existing in [k for k in list(headers.keys()) if k.lower() == key.lower()]:
            del headers[existing]
        headers[key] = value


def cookie_fingerprint(cookie: str, authorization: str = "") -> str:
    material = "|".join([authorization or "", cookie or ""]).strip("|")
    return hashlib.sha256(material.encode("utf-8", "ignore")).hexdigest()[:12] if material else ""


def apply_policy(
    emap: EgressMap, listen_port: int, method: str, url: str, host: str, port: Optional[int],
    headers: MutableMapping[str, str],
) -> Tuple[Optional[str], Dict[str, object]]:
    """Mutate `headers` for the role bound to `listen_port`.

    Returns (block_reason or None, flow-log entry).
    """
    role = emap.ports.get(int(listen_port))
    entry: Dict[str, object] = {"ts": time.time(), "port": listen_port, "method": method, "url": url}
    if role is None:
        entry.update(role="", blocked="unknown_port")
        return "mythcrawl: cổng này không gắn với role nào", entry
    entry["role"] = role.role
    if not host_in_scope(host, emap.scope_hosts, port):
        entry["blocked"] = "out_of_scope"
        return "mythcrawl: host ngoài scope", entry
    overwrite_headers(headers, {**role.headers, **role.tags})
    has_cookie = any(k.lower() == "cookie" for k in headers.keys())
    if role.cookie and not has_cookie:
        headers["Cookie"] = role.cookie
    cookie = next((v for k, v in headers.items() if k.lower() == "cookie"), "")
    auth = next((v for k, v in headers.items() if k.lower() == "authorization"), "")
    entry.update(tags={k: role.tags[k] for k in role.tags}, session_fp=cookie_fingerprint(cookie, auth), blocked="")
    return None, entry
