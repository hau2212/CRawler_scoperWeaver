"""Rule-based stand-in for the Weaver AI gateway — for demos/tests when no LLM key is available.

It speaks exactly the same HTTP contract as `weaver_gateway/app.py` (/health, /api/v1/fast/*, /api/v1/runs/sync),
so switching to the real gateway (real LLM) is only a change of `weaver.server_url`. It is NOT an AI: answers come
from simple rules (e.g. copy the example shown in a field's placeholder), and every response says `"mock": true`.

    mythcrawl weaver-mock --port 8088
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple

EXAMPLE_RE = re.compile(r"(?:VD|Ví\s*dụ|Vi\s*du|e\.g\.|eg|Example|Mẫu)\s*[:：]?\s*([^\s,;]+)", re.IGNORECASE)
DANGEROUS_RE = re.compile(
    r"(xóa|xoá|delete|remove|thanh\s*toán|pay|checkout|đăng\s*xuất|logout|sign\s*out|mật\s*khẩu|password|"
    r"deactivate|ban|transfer|chuyển\s*tiền|refund|hủy|huỷ)",
    re.IGNORECASE,
)
ICON_HINTS = [
    (r"edit|pencil|pen", "Sửa (icon)"),
    (r"trash|delete|remove|bin", "Xóa (icon)"),
    (r"download|export", "Tải xuống (icon)"),
    (r"upload|import", "Tải lên (icon)"),
    (r"search|magnif", "Tìm kiếm (icon)"),
    (r"eye|view|preview", "Xem (icon)"),
    (r"plus|add|create", "Thêm (icon)"),
    (r"filter|funnel", "Lọc (icon)"),
    (r"refresh|reload|sync", "Làm mới (icon)"),
]


def mock_form_value(field: Dict[str, Any]) -> str:
    for hint in (field.get("placeholder"), field.get("label"), field.get("title")):
        if hint:
            m = EXAMPLE_RE.search(str(hint))
            if m:
                return m.group(1)
    ftype = str(field.get("type") or "text").lower()
    name = f"{field.get('name', '')} {field.get('label', '')}".lower()
    options = [o for o in (field.get("options") or []) if o]
    if options:
        return str(options[0])
    if ftype == "email" or "email" in name:
        return "weaver.demo@example.local"
    if ftype == "number" or any(k in name for k in ("qty", "quantity", "số lượng", "amount")):
        return "2"
    if ftype == "tel" or "phone" in name:
        return "0912345678"
    if ftype == "date":
        return "2026-12-01"
    return "Weaver demo"


def mock_answer(fn_name: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if fn_name == "generate_form_data":
        values = {}
        for f in payload.get("fields") or []:
            if f.get("name"):
                values[str(f["name"])] = mock_form_value(f)
        return {"values": values}
    if fn_name == "classify_element":
        text = " ".join(str(payload.get(k) or "") for k in ("label", "aria_label", "title"))
        return {"danger": "dangerous" if DANGEROUS_RE.search(text) else "safe"}
    if fn_name == "name_icon_element":
        hay = f"{payload.get('css_selector', '')} {payload.get('signature', '')}".lower()
        for pat, label in ICON_HINTS:
            if re.search(pat, hay):
                return {"label": label}
        return {"label": "Nút (icon)"}
    if fn_name == "is_same_state":
        return {"same": False}
    raise KeyError(fn_name)


def start_mock_gateway(host: str = "127.0.0.1", port: int = 0) -> Tuple[ThreadingHTTPServer, str, Dict[str, int]]:
    stats: Dict[str, int] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, code: int, body: Dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path.rstrip("/") == "/health":
                self._send(200, {"status": "ok", "mock": True, "calls": stats})
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self._send(400, {"error": "bad_json"})
                return
            if self.path.startswith("/api/v1/fast/"):
                fn_name = self.path.rsplit("/", 1)[-1]
                try:
                    result = mock_answer(fn_name, payload)
                except KeyError:
                    self._send(404, {"error": f"unknown function {fn_name}"})
                    return
                stats[fn_name] = stats.get(fn_name, 0) + 1
                self._send(200, {"result": result, "tokens_used": 0, "mock": True})
                return
            if self.path == "/api/v1/runs/sync":
                self._send(200, {"status": "stored_on_mock", "dashboard_url": ""})
                return
            self._send(404, {"error": "not_found"})

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{host}:{server.server_address[1]}", stats
