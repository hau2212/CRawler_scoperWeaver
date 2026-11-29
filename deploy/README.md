# Bộ Docker: ScopeWeaver làm não, MythCrawl làm tay chân

Hướng dẫn đầy đủ: mục **"Bộ Docker: ScopeWeaver làm não"** trong [`../docs/HUONG_DAN.md`](../docs/HUONG_DAN.md)
(hoặc `mythcrawl guide docker`).

**Cách nhanh nhất — script cài đặt (menu: 1 = làm hết, 2 = kiểm tra lỗi, 5 = bắt đầu crawl…):**

Windows (PowerShell), máy chưa có gì:
```powershell
iwr https://raw.githubusercontent.com/hau2212/CRawler_scoperWeaver/claude/zealous-feynman-pb9401/deploy/install.ps1 -OutFile $env:TEMP\mc-install.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\mc-install.ps1
```
Đã có repo: bấm đúp `deploy\install.cmd`. Linux/macOS: `bash deploy/install.sh`.

Cài tay:
```bash
cp .env.example .env                              # mật khẩu + 2 link Burp (BURP_PROXY, BURP_MCP_URL)
cp config/config.example.yaml config/config.yaml  # target, role, tài khoản
docker compose build mythcrawl                    # lần đầu (hoặc đặt MYTHCRAWL_IMAGE=ghcr.io/... trong .env)
docker compose up -d
docker compose logs bootstrap                     # phải thấy các dòng ✓
```

Rồi mở http://localhost:8787 → LLM (GLM…) → tạo task dùng skill `crawl-api-roles`.

**Đổi target / scope / role / tài khoản:** giao diện **http://localhost:8765/ui** (mật khẩu = `SCOPEWEAVER_ADMIN_PASSWORD`),
lưu là áp dụng ngay, có nút thử đăng nhập từng role. `config/config.yaml` chỉ dùng để khởi tạo lần đầu.

| Service | Vai trò |
|---|---|
| `scopeweaver` + `postgres` | Não: planner/worker + LLM, duyệt request ghi |
| `mythcrawl` | MCP + giao diện cấu hình `127.0.0.1:8765/ui` + cổng role `127.0.0.1:18081-18085` (đổi bằng `ROLE_PORTS_HOST`) → Burp |
| `burp-bridge` | Cho ScopeWeaver dùng Burp MCP trên máy host (Burp MCP chỉ nhận Host=127.0.0.1) |
| `bootstrap` | Chạy một lần mỗi lần `up`: khai MCP, rule, skill, proxy trong ScopeWeaver |
| `lab` (profile `lab`) | App mẫu 2 role để thử |

Burp + Logger++ + Burp MCP chạy trên máy host (không đóng gói được vì giấy phép Burp).
