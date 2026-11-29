"""Local multi-role SPA lab app (used by tests and `python -m mythcrawl.lab.demo`)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple
from urllib.parse import parse_qs, urlparse


APP_JS = r"""
(function () {
  // Hidden ghost endpoint embedded in JS bundle (never triggered by any UI button)
  const INTERNAL_AUDIT_EXPORT_API = "/api/internal/audit-export";

  let currentUser = null;
  let currentTab = "products";

  async function apiFetch(path, opts) {
    const res = await fetch(path, Object.assign({ credentials: "same-origin" }, opts || {}));
    let data = {};
    try { data = await res.json(); } catch (e) {}
    return { status: res.status, data };
  }

  function showModal(title, bodyHtml) {
    closeModal();
    const overlay = document.createElement("div");
    overlay.id = "modal-root";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,0.4);display:flex;align-items:center;justify-content:center;z-index:999;";
    overlay.innerHTML = `
      <div style="background:#fff;padding:20px;border-radius:8px;min-width:340px;">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <h3>${title}</h3>
          <button type="button" class="btn-close" aria-label="Đóng" id="closeModalBtn">Đóng</button>
        </div>
        <div style="margin-top:12px;">${bodyHtml}</div>
      </div>`;
    document.body.appendChild(overlay);
    document.getElementById("closeModalBtn").onclick = closeModal;
  }

  function closeModal() {
    const m = document.getElementById("modal-root");
    if (m) m.remove();
  }

  async function renderLogin() {
    document.title = "Đăng nhập | LabApp";
    document.getElementById("app").innerHTML = `
      <main>
        <h1>Đăng nhập hệ thống</h1>
        <form id="loginForm">
          <label for="email">Email</label>
          <input id="email" name="email" type="email" required />
          <label for="password">Mật khẩu</label>
          <input id="password" name="password" type="password" required />
          <button id="loginButton" type="submit">Đăng nhập</button>
        </form>
      </main>`;
    document.getElementById("loginForm").onsubmit = async (e) => {
      e.preventDefault();
      const email = document.getElementById("email").value;
      const password = document.getElementById("password").value;
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password })
      });
      if (res.status === 200 && res.data.role) {
        currentUser = res.data;
        location.hash = "#/home";
        renderApp();
      }
    };
  }

  async function renderHome() {
    document.title = "Trang chủ | LabApp";
    const prods = await apiFetch("/api/products?page=1");
    const items = (prods.data && prods.data.items) || [];
    const rowsHtml = items.map((p) => `
      <tr>
        <td>${p.name}</td>
        <td>${p.price}</td>
        <td>
          <button type="button" class="btn-view" data-id="${p.id}">Xem chi tiết</button>
          <button type="button" class="icon-edit" data-id="${p.id}"><span class="fa-pencil"></span></button>
        </td>
      </tr>`).join("");

    const adminNav = currentUser.role === "admin"
      ? `<a href="#/admin" class="nav-link" id="navAdmin">Quản trị hệ thống</a>`
      : "";

    document.getElementById("app").innerHTML = `
      <header style="display:flex;gap:12px;padding:10px;border-bottom:1px solid #ddd;">
        <nav aria-label="Menu chính" style="display:flex;gap:12px;">
          <a href="#/home" class="nav-link active" aria-current="page">Trang chủ</a>
          ${adminNav}
        </nav>
        <div style="margin-left:auto;display:flex;gap:8px;">
          <span data-testid="user-menu" class="logged-in-badge">Xin chào ${currentUser.role}</span>
          <button type="button" id="logoutBtn">Đăng xuất</button>
        </div>
      </header>
      <main style="padding:16px;">
        <h1>Trang chủ</h1>
        <section>
          <h2>Danh sách sản phẩm</h2>
          <div style="display:flex;gap:8px;margin-bottom:12px;">
            <input type="search" id="searchBox" aria-label="Tìm sản phẩm" placeholder="Tìm sản phẩm..." />
            <button type="button" id="openOrderModalBtn">Tạo đơn hàng</button>
            <button type="button" id="graphqlStatsBtn">Thống kê GraphQL</button>
            <button type="button" id="auditLogBtn">Nhật ký kiểm toán</button>
            <button type="button" id="voucherModalBtn">Mã giảm giá</button>
            <div class="dropdown">
              <button type="button" id="moreMenuBtn" aria-haspopup="menu" aria-expanded="false">Thêm tùy chọn</button>
              <div id="moreDropdown" class="dropdown-menu" style="display:none;">
                <button type="button" role="menuitem" id="reportSummaryBtn">Xuất báo cáo</button>
              </div>
            </div>
          </div>
          <table id="productsTable">
            <thead><tr><th>Tên</th><th>Giá</th><th>Thao tác</th></tr></thead>
            <tbody>${rowsHtml}</tbody>
          </table>
          <nav aria-label="Pagination" class="pagination" style="margin-top:10px;">
            <button type="button" class="page-btn" id="page2Btn">Trang 2</button>
          </nav>
        </section>
      </main>`;

    document.getElementById("logoutBtn").onclick = async () => {
      await apiFetch("/api/auth/logout", { method: "POST" });
      currentUser = null;
      location.hash = "#/login";
      renderLogin();
    };

    document.getElementById("searchBox").onkeydown = async (e) => {
      if (e.key === "Enter") {
        await apiFetch("/api/products?q=" + encodeURIComponent(e.target.value));
      }
    };

    document.querySelectorAll(".btn-view").forEach((btn) => {
      btn.onclick = async () => {
        await apiFetch("/api/products/" + btn.getAttribute("data-id"));
      };
    });

    document.querySelectorAll(".icon-edit").forEach((btn) => {
      btn.onclick = async () => {
        const id = btn.getAttribute("data-id");
        await apiFetch("/api/products/" + id, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: "Updated Product", price: 150 })
        });
      };
    });

    document.getElementById("page2Btn").onclick = async () => {
      await apiFetch("/api/products?page=2");
    };

    document.getElementById("graphqlStatsBtn").onclick = async () => {
      await apiFetch("/graphql", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          operationName: "GetOrderSummary",
          query: "query GetOrderSummary { ordersCount totalRevenue }",
          variables: {}
        })
      });
    };

    document.getElementById("auditLogBtn").onclick = async () => {
      await apiFetch("/api/staff/audit-log");
    };

    document.getElementById("moreMenuBtn").onclick = () => {
      const dd = document.getElementById("moreDropdown");
      const open = dd.style.display === "block";
      dd.style.display = open ? "none" : "block";
      document.getElementById("moreMenuBtn").setAttribute("aria-expanded", String(!open));
    };

    document.getElementById("reportSummaryBtn").onclick = async () => {
      await apiFetch("/api/reports/summary");
    };

    // Voucher form with strict client-side validation: generic auto-filled data never passes it,
    // so no request is sent until a smarter filler (Weaver / AI) reads the placeholder example.
    document.getElementById("voucherModalBtn").onclick = () => {
      showModal("Áp mã giảm giá", `
        <form id="voucherForm" novalidate>
          <div><label for="voucherCode">Mã voucher</label>
            <input id="voucherCode" name="voucher_code" placeholder="VD: SALE-2026" required /></div>
          <p id="voucherError" style="color:#b91c1c"></p>
          <button type="submit" id="applyVoucherBtn">Áp dụng mã</button>
        </form>`);
      document.getElementById("voucherForm").onsubmit = async (e) => {
        e.preventDefault();
        const code = document.getElementById("voucherCode").value.trim();
        if (!/^[A-Z]{4}-[0-9]{4}$/.test(code)) {
          document.getElementById("voucherError").textContent = "Mã phải có dạng ABCD-1234";
          return;
        }
        await apiFetch("/api/vouchers/apply", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ voucher_code: code })
        });
        closeModal();
      };
    };

    document.getElementById("openOrderModalBtn").onclick = () => {
      showModal("Đặt hàng mới", `
        <form id="orderForm">
          <div><label for="custName">Tên khách hàng</label><input id="custName" name="customer_name" required /></div>
          <div><label for="custEmail">Email nhận</label><input id="custEmail" name="email" type="email" required /></div>
          <div><label for="qty">Số lượng</label><input id="qty" name="quantity" type="number" min="1" required /></div>
          <button type="submit" id="submitOrderBtn">Xác nhận đặt</button>
        </form>`);
      document.getElementById("orderForm").onsubmit = async (e) => {
        e.preventDefault();
        await apiFetch("/api/orders", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            customer_name: document.getElementById("custName").value,
            email: document.getElementById("custEmail").value,
            quantity: Number(document.getElementById("qty").value)
          })
        });
        closeModal();
      };
    };

    // Attempt out-of-scope analytics ping to verify Scope Guard aborts it
    fetch("https://analytics.external-invalid.example/collect", { mode: "no-cors" }).catch(() => {});
  }

  async function renderAdmin() {
    document.title = "Quản trị hệ thống | LabApp";
    await apiFetch("/api/admin/users");
    document.getElementById("app").innerHTML = `
      <header style="display:flex;gap:12px;padding:10px;border-bottom:1px solid #ddd;">
        <nav aria-label="Menu chính" style="display:flex;gap:12px;">
          <a href="#/home" class="nav-link">Trang chủ</a>
          <a href="#/admin" class="nav-link active" aria-current="page">Quản trị hệ thống</a>
        </nav>
        <div style="margin-left:auto;">
          <span data-testid="user-menu" class="logged-in-badge">Xin chào ${currentUser.role}</span>
        </div>
      </header>
      <main style="padding:16px;">
        <h1>Quản trị hệ thống</h1>
        <div role="tablist" style="display:flex;gap:8px;margin-bottom:12px;">
          <button type="button" role="tab" id="tabUsers">Quản lý người dùng</button>
          <button type="button" role="tab" id="tabConfig">Cấu hình hệ thống</button>
        </div>
        <div id="adminTabBody">
          <table id="usersTable">
            <thead><tr><th>User</th><th>Hành động</th></tr></thead>
            <tbody>
              <tr>
                <td>customer@lab.local</td>
                <td><button type="button" id="deleteUserBtn">Xóa người dùng</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </main>`;

    document.getElementById("tabConfig").onclick = async () => {
      await apiFetch("/api/admin/settings");
    };
    document.getElementById("deleteUserBtn").onclick = async () => {
      // Trigger native confirm dialog to verify A6 non-hanging dialog handling!
      window.confirm("Bạn có chắc muốn xóa người dùng?");
      await apiFetch("/api/admin/users/42", { method: "DELETE" });
    };
  }

  // Router table: "#/reports/monthly" is a real screen but NO link/button in the UI points to it.
  // Only the coverage loop (routes harvested from this bundle) can reach it.
  const ROUTES = ["#/home", "#/admin", "#/reports/monthly"];

  async function renderMonthly() {
    document.title = "Báo cáo tháng | LabApp";
    await apiFetch("/api/reports/monthly");
    document.getElementById("app").innerHTML = `
      <header style="display:flex;gap:12px;padding:10px;border-bottom:1px solid #ddd;">
        <nav aria-label="Menu chính"><a href="#/home" class="nav-link">Trang chủ</a></nav>
        <span data-testid="user-menu" class="logged-in-badge">Xin chào ${currentUser.role}</span>
      </header>
      <main style="padding:16px;">
        <h1>Báo cáo tháng</h1>
        <button type="button" id="monthlyDetailBtn">Xem chi tiết theo ngày</button>
      </main>`;
    document.getElementById("monthlyDetailBtn").onclick = async () => {
      await apiFetch("/api/reports/monthly/daily");
    };
  }

  async function renderApp() {
    const me = await apiFetch("/api/auth/me");
    if (me.status !== 200 || !me.data.role) {
      currentUser = null;
      return renderLogin();
    }
    currentUser = me.data;
    const h = location.hash || "#/home";
    if (h.startsWith("#/admin") && currentUser.role === "admin") {
      return renderAdmin();
    }
    if (h.startsWith(ROUTES[2])) {
      return renderMonthly();
    }
    return renderHome();
  }

  // Periodic background polling every 650ms to verify baseline polling filter
  setInterval(() => {
    if (currentUser) {
      fetch("/api/heartbeat", { credentials: "same-origin" }).catch(() => {});
    }
  }, 650);

  window.addEventListener("hashchange", renderApp);
  renderApp();
})();
"""

INDEX_HTML = """<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <title>LabApp SPA</title>
</head>
<body>
  <div id="app">Loading...</div>
  <script src="/app.js"></script>
</body>
</html>
"""


class LabState:
    def __init__(self) -> None:
        self.products = [
            {"id": 101, "name": "Laptop Pro", "price": 1200},
            {"id": 102, "name": "Mechanical Keyboard", "price": 120},
            {"id": 103, "name": "USB-C Dock", "price": 80},
        ]
        self.orders: list[dict[str, Any]] = []
        self.users = [
            {"id": 1, "email": "admin@lab.local", "role": "admin"},
            {"id": 42, "email": "customer@lab.local", "role": "customer"},
        ]
        self.logout_called = False
        self.vouchers_applied: list[dict[str, Any]] = []
        # (method, path, cookie role, X-Role-Tag, X-Account-Tag) of every API request the server received
        self.seen_api_requests: list[tuple[str, str, str, str, str]] = []


def start_lab_server(host: str = "127.0.0.1", port: int = 0,
                     public_host: str = "") -> Tuple[ThreadingHTTPServer, LabState, str]:
    state = LabState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _role_from_cookie(self) -> str:
            # Token auth (stands in for a JWT obtained via SSO): "Authorization: Bearer lab-<role>-token"
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:].strip()
                return {"lab-admin-token": "admin", "lab-customer-token": "customer"}.get(token, "")
            cookie = self.headers.get("Cookie", "")
            for part in cookie.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    if k == "session_role":
                        return v.strip()
            return ""

        def _send_json(self, code: int, payload: Any, extra_headers: Dict[str, str] | None = None) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _log_seen(self) -> None:
            path = urlparse(self.path).path
            if path.startswith("/api/") or path == "/graphql":
                state.seen_api_requests.append(
                    (
                        self.command,
                        path,
                        self._role_from_cookie(),
                        self.headers.get("X-Role-Tag", ""),
                        self.headers.get("X-Account-Tag", ""),
                    )
                )

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b""
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def do_GET(self) -> None:
            self._log_seen()
            parsed = urlparse(self.path)
            path = parsed.path
            role = self._role_from_cookie()

            if path in ("/", "/index.html"):
                body = INDEX_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/app.js":
                body = APP_JS.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/auth/me":
                if role:
                    self._send_json(200, {"role": role})
                else:
                    self._send_json(401, {"error": "unauthenticated"})
                return

            if path == "/api/heartbeat":
                self._send_json(200, {"alive": True})
                return

            if path == "/api/products":
                qs = parse_qs(parsed.query)
                self._send_json(200, {"items": state.products, "query": qs})
                return

            if path.startswith("/api/products/"):
                pid = path.rsplit("/", 1)[-1]
                item = next((p for p in state.products if str(p["id"]) == pid), state.products[0])
                self._send_json(200, item)
                return

            if path == "/api/reports/monthly":
                self._send_json(200, {"month": "2026-11", "orders": len(state.orders)})
                return

            if path == "/api/reports/monthly/daily":
                self._send_json(200, {"days": [{"day": 1, "orders": 0}]})
                return

            if path == "/api/internal/audit-export":
                if role == "admin":
                    self._send_json(200, {"rows": 0})
                else:
                    self._send_json(403, {"error": "admin_only"})
                return

            if path == "/api/reports/summary":
                self._send_json(200, {"totalOrders": len(state.orders), "totalProducts": len(state.products)})
                return

            if path == "/api/staff/audit-log":
                if role == "admin":
                    self._send_json(200, {"entries": [{"id": 1, "action": "init"}]})
                else:
                    self._send_json(403, {"error": "forbidden"})
                return

            if path == "/api/admin/users":
                if role == "admin":
                    self._send_json(200, {"users": state.users})
                else:
                    self._send_json(403, {"error": "admin_only"})
                return

            if path == "/api/admin/settings":
                if role == "admin":
                    self._send_json(200, {"maintenance": False})
                else:
                    self._send_json(403, {"error": "admin_only"})
                return

            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            self._log_seen()
            path = urlparse(self.path).path
            body = self._read_json()

            if path == "/api/auth/login":
                email = str(body.get("email", "")).lower()
                pw = str(body.get("password", ""))
                if email == "admin@lab.local" and pw == "admin123":
                    self._send_json(200, {"role": "admin"}, {"Set-Cookie": "session_role=admin; Path=/"})
                    return
                if email == "customer@lab.local" and pw == "user123":
                    self._send_json(200, {"role": "customer"}, {"Set-Cookie": "session_role=customer; Path=/"})
                    return
                self._send_json(401, {"error": "invalid_credentials"})
                return

            if path == "/api/auth/logout":
                state.logout_called = True
                self._send_json(200, {"ok": True}, {"Set-Cookie": "session_role=; Max-Age=0; Path=/"})
                return

            if path == "/api/orders":
                new_order = {"id": 500 + len(state.orders) + 1, **body}
                state.orders.append(new_order)
                self._send_json(201, new_order)
                return

            if path == "/api/vouchers/apply":
                state.vouchers_applied.append(body)
                self._send_json(200, {"applied": True, "discount": 10})
                return

            if path == "/graphql":
                self._send_json(200, {"data": {"ordersCount": len(state.orders), "totalRevenue": 4200}})
                return

            self._send_json(404, {"error": "not_found"})

        def do_PUT(self) -> None:
            self._log_seen()
            path = urlparse(self.path).path
            if path.startswith("/api/products/"):
                body = self._read_json()
                self._send_json(200, {"updated": True, "body": body})
                return
            self._send_json(404, {"error": "not_found"})

        def do_DELETE(self) -> None:
            self._log_seen()
            path = urlparse(self.path).path
            if path.startswith("/api/admin/users/"):
                uid = path.rsplit("/", 1)[-1]
                state.users = [u for u in state.users if str(u["id"]) != uid]
                self._send_json(200, {"deleted": uid})
                return
            self._send_json(404, {"error": "not_found"})

    server = ThreadingHTTPServer((host, port), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    shown = public_host or ("127.0.0.1" if host in ("0.0.0.0", "") else host)
    return server, state, f"http://{shown}:{port}"
