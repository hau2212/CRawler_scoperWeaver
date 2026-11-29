"""mitmproxy addon loaded by `mitmdump -s` — thin shell around mythcrawl.serve.egress.

Env MYTHCRAWL_EGRESS_MAP points at the JSON map; it is re-read whenever it changes (new roles, refreshed cookies).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from mitmproxy import http

from mythcrawl.serve.egress import EgressMap, apply_policy, host_in_scope


class RoleEgressAddon:
    def __init__(self) -> None:
        self.path = Path(os.environ.get("MYTHCRAWL_EGRESS_MAP", "egress_map.json"))
        self._mtime = 0.0
        self.emap = EgressMap()
        self._reload()

    def _reload(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return
        if mtime != self._mtime:
            self.emap = EgressMap.from_json(self.path.read_text(encoding="utf-8"))
            self._mtime = mtime

    @staticmethod
    def _listen_port(flow) -> int:
        sock = flow.client_conn.sockname
        return int(sock[1]) if sock else 0

    def _log(self, entry: dict) -> None:
        if not self.emap.flow_log:
            return
        try:
            with open(self.emap.flow_log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def http_connect(self, flow: http.HTTPFlow) -> None:
        # Refuse to even open a tunnel to an out-of-scope host
        self._reload()
        if not host_in_scope(flow.request.host, self.emap.scope_hosts, flow.request.port):
            flow.response = http.Response.make(403, "mythcrawl: host ngoài scope".encode(),
                                               {"X-MythCrawl-Blocked": "out_of_scope"})

    def request(self, flow: http.HTTPFlow) -> None:
        self._reload()
        req = flow.request
        reason, entry = apply_policy(self.emap, self._listen_port(flow), req.method, req.pretty_url,
                                     req.host, req.port, req.headers)
        self._log(entry)
        if reason:
            flow.response = http.Response.make(403, reason.encode(), {"X-MythCrawl-Blocked": str(entry.get("blocked"))})


addons = [RoleEgressAddon()]
