"""Commands the host launcher script runs inside the mythcrawl container (`docker compose exec mythcrawl ...`).

- check_login(): fresh login of every role through the console API (real path: role port → Burp → target)
- sw_status():   is ScopeWeaver ready to crawl (LLM configured, MCP tools discovered, skill visible to the agent)?
- start_crawl(): create a ScopeWeaver conversation with the crawl agent and send the crawl instruction
Each check returns (ok, lines) where failing lines carry step-by-step guidance in Vietnamese.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from mythcrawl.serve.sw_bootstrap import ScopeWeaverAdmin

LLM_GUIDE = [
    "Mở http://localhost:8787 → đăng nhập (mật khẩu = SCOPEWEAVER_ADMIN_PASSWORD trong deploy\\.env)",
    "Menu trái: System → LLM → New",
    "Chọn mẫu GLM (Z.ai General API) hoặc nhà cung cấp bạn dùng, dán API key, chọn model",
    "Bấm Test → Save → bật (Activate) profile đó",
    "Chạy lại mục 'Kiểm tra' trong script",
]


def _console() -> Tuple[httpx.Client, str]:
    port = os.environ.get("MYTHCRAWL_PORT", "8765")
    base = f"http://127.0.0.1:{port}"
    pw = os.environ.get("MYTHCRAWL_UI_PASSWORD") or os.environ.get("SCOPEWEAVER_ADMIN_PASSWORD", "")
    client = httpx.Client(base_url=base, timeout=httpx.Timeout(240.0, connect=5.0))
    r = client.post("/ui/api/login", json={"password": pw})
    if r.status_code != 200:
        raise RuntimeError(f"Không đăng nhập được console MythCrawl ({r.status_code}: {r.text[:120]})")
    return client, base


def console_form() -> Dict[str, Any]:
    client, _ = _console()
    try:
        return client.get("/ui/api/config").json().get("form") or {}
    finally:
        client.close()


def check_login(roles: Optional[List[str]] = None) -> Tuple[bool, List[str]]:
    client, _ = _console()
    try:
        res = client.post("/ui/api/test-login", json={})
    finally:
        client.close()
    if res.status_code != 200:
        return False, [f"✗ Thử đăng nhập lỗi: {res.json().get('error', res.text[:200])}",
                       "  → Mở http://localhost:8765/ui, kiểm tra mục 1 (URL mục tiêu) và 2 (role) rồi Lưu & áp dụng"]
    data = res.json()
    lines, ok = [], True
    for r in data.get("roles", []):
        if roles and r["role"] not in roles:
            continue
        if r.get("authenticated"):
            lines.append(f"✓ {r['role']} (cổng {r['egress_port']}): {r['message']}")
            continue
        ok = False
        msg = r.get("message", "")
        lines.append(f"✗ {r['role']} (cổng {r['egress_port']}): {msg}")
        if r.get("screenshot"):
            lines.append(f"  Ảnh lúc thất bại: http://localhost:8765/ui/api/shot/{r['screenshot']} (đăng nhập console trước)")
        lines += ["  " + s for s in login_hints(msg)]
    return ok, lines


def login_hints(msg: str) -> List[str]:
    m = msg.lower()
    if "burp chặn request" in m or "dropped by burp" in m:
        return ["→ Một extension Burp đang chặn request đăng nhập:",
                "  1. Burp → tab extension đó (vd JCrawl) → tạo policy CHO QUA (ALLOW) cho host target, ưu tiên cao nhất",
                "     (hoặc Extensions → bỏ tick extension đó khi chạy MythCrawl)",
                "  2. Hủy các request đang treo trong hàng chờ của extension",
                "  3. Chạy lại 'Thử đăng nhập'"]
    if "cannot reach" in m or "502" in m or "timeout" in m:
        return ["→ Trình duyệt của role không tới được target qua Burp:",
                "  1. Burp → Proxy → Intercept: phải là 'Intercept is off'",
                "  2. Chạy mục 'Kiểm tra' — xem dòng 'Target qua Burp'",
                "  3. Thử app lab trên máy bạn: Burp → Settings → Network → Connections → Hostname resolution overrides:",
                "     host.docker.internal → 127.0.0.1"]
    if "không thấy ô" in m:
        return ["→ Selector form đăng nhập chưa đúng:",
                "  1. Mở trang đăng nhập trong trình duyệt → F12 → chuột phải ô cần điền → Inspect",
                "  2. Ưu tiên id (#txtMatKhau) hoặc name (input[name='txtTaiKhoan'])",
                "  3. http://localhost:8765/ui → role → 'Selector form đăng nhập' → điền → Lưu & áp dụng"]
    if "đã bấm đăng nhập" in m:
        tips = ["→ Đã bấm đăng nhập nhưng không xác nhận được:"]
        if "→ 30" in msg or "→ 200" in msg:
            tips.append("  · Server đã trả lời: có thể đăng nhập ĐÃ thành công nhưng 'Phần tử chỉ có khi đã đăng nhập' "
                        "không có trên trang sau đăng nhập → để TRỐNG ô đó (tool kiểm tra URL không còn 'login')")
        if "→ 401" in msg or "→ 403" in msg:
            tips.append("  · Server từ chối: kiểm tra lại username/mật khẩu")
        if "không có request" in m or "…" in msg:
            tips.append("  · Request đăng nhập không có phản hồi: extension Burp đang giữ? Intercept đang bật?")
        tips.append("  · Mở ảnh lúc thất bại để xem trang báo gì")
        return tips
    if "session check" in m:
        return ["→ Token/cookie sai hoặc hết hạn: lấy lại từ trình duyệt (F12 → Network / Application) và dán vào /ui"]
    return ["→ Mở ảnh lúc thất bại và xem thông báo trên trang; sửa ở http://localhost:8765/ui"]


def sw_status(agent: str = "pentest") -> Tuple[bool, List[str]]:
    sw = ScopeWeaverAdmin(os.environ.get("SCOPEWEAVER_URL", "http://scopeweaver:8787"),
                          os.environ.get("SCOPEWEAVER_ADMIN_PASSWORD", ""), timeout=15)
    lines: List[str] = []
    ok = True
    try:
        sw.login()
    except Exception as exc:
        return False, [f"✗ Không đăng nhập được ScopeWeaver: {exc}",
                       "  → Kiểm tra container scopeweaver (mục 'Khởi động lại') và SCOPEWEAVER_ADMIN_PASSWORD"]
    llm = sw.http.get(f"{sw.base}/api/llm").json()
    if llm.get("configured"):
        lines.append(f"✓ LLM: {llm.get('provider')} / {llm.get('model')}")
    else:
        ok = False
        lines.append("✗ ScopeWeaver chưa có LLM (agent không thể suy nghĩ). Làm theo:")
        lines += [f"  {i}. {s}" for i, s in enumerate(LLM_GUIDE, 1)]
    servers = {s["name"]: s for s in sw.http.get(f"{sw.base}/api/mcp").json().get("servers") or []}
    for name, need in (("mythcrawl", 16), ("burp", 1)):
        if name not in servers:
            ok = ok and name != "mythcrawl"
            lines.append(f"{'✗' if name == 'mythcrawl' else '!'} MCP {name}: chưa khai → chạy mục 'Cài đặt / cập nhật'")
            continue
        n = len(sw.mcp_tools(servers[name]["id"]))
        good = n >= need
        if name == "mythcrawl":
            ok = ok and good
        lines.append(f"{'✓' if good else ('✗' if name == 'mythcrawl' else '!')} MCP {name}: {n} tool"
                     + ("" if good else (" → System → MCP → " + name + " → Refresh; hoặc chạy lại bootstrap"
                                         if name == "mythcrawl" else " → bật Burp + tab MCP Enabled, rồi Refresh")))
    vis = sw.http.get(f"{sw.base}/api/agents/{agent}/visibility")
    has_skill = vis.status_code == 200 and "crawl-api-roles" in (vis.json().get("skill") or [])
    ok = ok and has_skill
    lines.append(("✓" if has_skill else "✗") + f" Skill crawl-api-roles bật cho agent '{agent}'"
                 + ("" if has_skill else " → chạy mục 'Cài đặt / cập nhật' (bootstrap)"))
    return ok, lines


def crawl_prompt(form: Dict[str, Any], note: str = "") -> str:
    """Crawl instruction for the agent. Target/scope/roles are NOT spelled out as parameters: the agent must call
    start_session without arguments so the configuration saved in the console (/ui) is what runs."""
    parts = [
        "Gọi Skill crawl-api-roles trước, rồi làm đúng quy trình trong skill. Chỉ kiểm kê API — không thử lỗ hổng, "
        "không khai thác.",
        "Mục tiêu, scope và các role: dùng ĐÚNG cấu hình tôi đã lưu trong MythCrawl console (/ui). Gọi start_session "
        "KHÔNG truyền target_url / roles / extra_scope_hosts. Đọc target và scope_hosts trong kết quả, báo lại cho tôi, "
        "và chỉ làm việc trong các host đó.",
        "1. session_status rồi start_session (không restart nếu phiên đang chạy với cấu hình hiện tại), xác nhận các role "
        "đã đăng nhập; role nào chưa thì báo nguyên văn lỗi và tiếp tục với role khác.",
        "2. auto_crawl() MỘT lần (không tham số): bản đồ API tĩnh + sweep UI mọi role song song + kiểm chứng GET hàng "
        "loạt cho từng role. Không làm tay lại những gì nó đã làm.",
        "3. get_gaps từng role và chỉ xử lý phần còn lại: form sweep không qua được, route chưa mở, API cần id thật "
        "(needs_real_id: lấy id từ UI/response), theo chuỗi API từ id/link trong response. Tìm được GET mới thì gọi "
        "auto_crawl(sweep=false) để kiểm chứng cho mọi role.",
        "4. Nếu sau đăng nhập bị chuyển vào trang bắt buộc (khảo sát, đổi mật khẩu, thông báo...) thì KHÔNG gửi gì ở "
        "đó; thử navigate thẳng tới các menu/route khác và báo lại.",
        "5. Request ghi bị giữ: chỉ gọi send_held_request khi nó mở ra API mới và vô hại, ghi rõ lý do; còn lại "
        "reject_held_request. Không bao giờ gửi đổi mật khẩu, xóa, thanh toán, đăng ký/hủy, gửi tin nhắn/email.",
        "6. Kiểm tra chéo role (role thấp thử GET của role cao) đã do auto_crawl làm; chỉ báo lại kết quả.",
        "7. Lặp get_gaps tới khi không còn mục làm được hoặc 2 lượt liên tiếp không có API mới.",
        "8. get_report, rồi tóm tắt bằng tiếng Việt: target và scope đã dùng, số API theo role, độ phủ, API đáng chú ý "
        "tìm thêm ngoài sweep, request ghi đã gửi/từ chối, kết quả Tag audit, đường dẫn Excel, những gì còn thiếu kèm lý do.",
        "Mọi request phải đi qua tool mcp__mythcrawl__*; không dùng Bash/curl tới target.",
    ]
    if note.strip():
        parts.append("Ghi chú thêm của người dùng: " + note.strip())
    return "\n".join(parts)


def start_crawl(agent: str = "pentest", note: str = "") -> Dict[str, Any]:
    form = console_form()
    if not form.get("target_url"):
        raise RuntimeError("Chưa có URL mục tiêu — cấu hình ở http://localhost:8765/ui")
    sw = ScopeWeaverAdmin(os.environ.get("SCOPEWEAVER_URL", "http://scopeweaver:8787"),
                          os.environ.get("SCOPEWEAVER_ADMIN_PASSWORD", ""), timeout=30)
    sw.login()
    if not sw.http.get(f"{sw.base}/api/llm").json().get("configured"):
        raise RuntimeError("ScopeWeaver chưa có LLM — " + "; ".join(LLM_GUIDE[:4]))
    host = urlparse(form["target_url"]).hostname or form["target_url"]
    import time

    title = f"MythCrawl · {host} · {time.strftime('%d/%m %H:%M')}"
    r = sw.http.post(f"{sw.base}/api/conversations", json={"agent_key": agent, "title": title})
    if r.status_code != 200:
        raise RuntimeError(f"Tạo hội thoại lỗi HTTP {r.status_code}: {r.text[:200]}")
    conv = r.json()
    prompt = crawl_prompt(form, note)
    m = sw.http.post(f"{sw.base}/api/conversations/{conv['id']}/messages", json={"message": prompt})
    if m.status_code != 200:
        raise RuntimeError(f"Gửi lệnh crawl lỗi HTTP {m.status_code}: {m.text[:200]}")
    return {"conversation_id": conv["id"], "title": title, "agent": agent, "prompt": prompt}
