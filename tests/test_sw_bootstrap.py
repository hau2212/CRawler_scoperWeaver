"""ScopeWeaver bootstrap against a fake ScopeWeaver implementing the endpoints read from its source (idempotency)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

from mythcrawl.serve.sw_bootstrap import bootstrap


def start_fake_scopeweaver():
    st: Dict[str, Any] = {"hash": "", "mcp": [], "rules": [], "skills": {}, "settings": {}, "next": 1,
                          "llm": {"configured": False}, "conversations": [],
                          "vis": {"pentest": {"mcp": [99], "skill": ["api-recon"]}, "worker": {"mcp": [], "skill": []}, "auto": {"mcp": [], "skill": []}}}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            return

        def _json(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self) -> Any:
            n = int(self.headers.get("Content-Length", "0") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def _authed(self) -> bool:
            if self.headers.get("Authorization") != "Bearer jwt-1":
                self._json(401, {"error": "unauthorized"})
                return False
            return True

        def do_GET(self) -> None:
            if self.path == "/api/auth/status":
                return self._json(200, {"initialized": bool(st["hash"])})
            if not self._authed():
                return
            if self.path == "/api/mcp":
                return self._json(200, {"servers": st["mcp"]})
            if self.path.startswith("/api/mcp/") and self.path.endswith("/tools"):
                mid = int(self.path.split("/")[3])
                m = next(x for x in st["mcp"] if x["id"] == mid)
                tools = ([f"tool_{i}" for i in range(16)] if m["name"] == "mythcrawl"
                         else ["get_proxy_http_history"])
                return self._json(200, {"tools": [{"name": t} for t in tools]})
            if self.path == "/api/intercept/rules":
                return self._json(200, {"rules": st["rules"]})
            if self.path == "/api/llm":
                return self._json(200, st["llm"])
            if self.path == "/api/skills":
                return self._json(200, {"skills": [{"name": n} for n in st["skills"]]})
            if self.path.startswith("/api/agents/") and self.path.endswith("/visibility"):
                key = self.path.split("/")[3]
                return self._json(200, st["vis"][key]) if key in st["vis"] else self._json(404, {})
            self._json(404, {})

        def do_POST(self) -> None:
            b = self._body()
            if self.path == "/api/auth/init":
                if st["hash"] or len(b.get("password", "")) < 8:
                    return self._json(403, {"error": "Password is already set"})
                st["hash"] = b["password"]
                return self._json(200, {"token": "jwt-1"})
            if self.path == "/api/auth/login":
                ok = b.get("username") == "ARTEX" and b.get("password") == st["hash"]
                return self._json(200 if ok else 401, {"token": "jwt-1"} if ok else {"error": "bad"})
            if not self._authed():
                return
            if self.path == "/api/mcp":
                assert b["transport"] == "http" and isinstance(b["env"], dict)
                if b.get("id"):
                    st["mcp"] = [b if x["id"] == b["id"] else x for x in st["mcp"]]
                    return self._json(200, {"id": b["id"]})
                b["id"] = st["next"]
                st["next"] += 1
                st["mcp"].append(b)
                return self._json(200, {"id": b["id"]})
            if self.path.endswith("/refresh"):
                return self._json(200, {})
            if self.path == "/api/conversations":
                conv = {"id": len(st["conversations"]) + 1, "agent_key": b["agent_key"], "title": b["title"], "msgs": []}
                st["conversations"].append(conv)
                return self._json(200, conv)
            if self.path.startswith("/api/conversations/") and self.path.endswith("/messages"):
                if not st["llm"]["configured"]:
                    return self._json(503, {"error": "No LLM is configured."})
                st["conversations"][int(self.path.split("/")[3]) - 1]["msgs"].append(b["message"])
                return self._json(200, {"ok": True})
            if self.path == "/api/intercept/rules":
                assert b["match_target"] in ("tool_name", "tool_input") and b["match_type"] in ("string", "regex")
                assert b["action"] in ("allow", "deny", "ask")
                b["id"] = st["next"]
                st["next"] += 1
                st["rules"].append(b)
                return self._json(200, b)
            if self.path == "/api/skills":
                if b["name"] in st["skills"]:
                    return self._json(409, {"error": "skill already exists"})
                st["skills"][b["name"]] = {"mcps": b["mcps"]}
                return self._json(201, {"name": b["name"]})
            self._json(404, {})

        def do_PUT(self) -> None:
            b = self._body()
            if not self._authed():
                return
            if self.path.startswith("/api/intercept/rules/"):
                rid = int(self.path.rsplit("/", 1)[1])
                st["rules"] = [dict(b, id=rid) if x["id"] == rid else x for x in st["rules"]]
                return self._json(200, b)
            if self.path == "/api/settings":
                st["settings"].update(b)
                return self._json(200, {})
            if self.path.startswith("/api/agents/") and self.path.endswith("/visibility"):
                st["vis"][self.path.split("/")[3]] = b
                return self._json(200, {"ok": True})
            if self.path.startswith("/api/skills/") and self.path.endswith("/files/SKILL.md"):
                st["skills"][self.path.split("/")[3]]["content"] = b["content"]
                return self._json(200, {})
            self._json(404, {})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, st, f"http://127.0.0.1:{srv.server_address[1]}"


def test_bootstrap_registers_everything_and_is_idempotent() -> None:
    srv, st, url = start_fake_scopeweaver()
    try:
        for run in range(2):
            res = bootstrap(url, "admin-pass-123", "http://mythcrawl:8765/mcp", "tok",
                            burp_mcp_url="http://burp-bridge:9877/mcp", global_proxy="http://host.docker.internal:8080",
                            wait_seconds=5, target_hosts=["host.docker.internal", "api.example.com"])
            assert res.ok, res.warnings
        assert sorted(m["name"] for m in st["mcp"]) == ["burp", "mythcrawl"]            # no duplicates on re-run
        mc = next(m for m in st["mcp"] if m["name"] == "mythcrawl")
        assert mc["env"] == {"Authorization": "Bearer tok"} and mc["url"].endswith("/mcp")
        names = {r["name"]: r for r in st["rules"]}
        assert len(st["rules"]) == 3
        block = next(r for r in names.values() if r["match_target"] == "tool_input")
        import re as _re
        rx = _re.compile(block["pattern"])
        # the exact bypass the GLM agent tried
        assert rx.search("mkdir -p /app/data/x && curl -s -m 15 http://host.docker.internal:3000 | head -60")
        assert rx.search("python3 -c \"import requests; requests.get('https://api.example.com/v1/users')\"")
        # MythCrawl's own tools and the Skill call must still pass
        assert not rx.search('{"role": "admin", "url": "http://host.docker.internal:3000/#/home"}')
        assert not rx.search('{"name": "crawl-api-roles", "args": "crawl http://host.docker.internal:3000 for admin"}')
        assert not rx.search("curl -s https://pypi.org/simple/")
        assert rx.search("node -e \"fetch('http://host.docker.internal:3000/api/x')\"")
        # plain English in a Skill call must not be blocked
        assert not rx.search('{"name": "crawl-api-roles", "args": "follow API requests and fetch data from '
                             'http://host.docker.internal:3000 for each role"}')
        ask = next(r for r in names.values() if r["action"] == "ask")
        assert ask["pattern"] == "send_held_request" and ask["timeout_action"] == "deny"
        deny = next(r for r in names.values() if r["action"] == "deny")
        import re
        assert re.search(deny["pattern"], "mcp__burp__send_http1_request")
        assert not re.search(deny["pattern"], "mcp__burp__get_proxy_http_history")
        assert st["settings"] == {"global_proxy": "http://host.docker.internal:8080"}
        skill = st["skills"]["crawl-api-roles"]
        assert skill["mcps"] == ["mythcrawl", "burp"] and "mcps: mythcrawl, burp" in skill["content"]
        ids = sorted(m["id"] for m in st["mcp"])
        # merged with what the agent already had, not replaced
        assert st["vis"]["pentest"] == {"mcp": sorted([99] + ids), "skill": ["api-recon", "crawl-api-roles"]}
        assert st["vis"]["worker"] == {"mcp": ids, "skill": ["crawl-api-roles"]}
        assert st["vis"]["auto"] == {"mcp": ids, "skill": ["crawl-api-roles"]}
    finally:
        srv.shutdown()
