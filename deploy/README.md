# Bộ Docker: ScopeWeaver làm não, MythCrawl làm tay chân

Hướng dẫn đầy đủ: mục **"Bộ Docker: ScopeWeaver làm não"** trong [`../docs/HUONG_DAN.md`](../docs/HUONG_DAN.md)
(hoặc `mythcrawl guide docker`).

```bash
cp .env.example .env                              # mật khẩu + 2 link Burp (BURP_PROXY, BURP_MCP_URL)
cp config/config.example.yaml config/config.yaml  # target, role, tài khoản
docker compose build mythcrawl                    # lần đầu (hoặc đặt MYTHCRAWL_IMAGE=ghcr.io/... trong .env)
docker compose up -d
docker compose logs bootstrap                     # phải thấy các dòng ✓
```

Rồi mở http://localhost:8787 → LLM (GLM…) → tạo task dùng skill `crawl-api-roles`.

| Service | Vai trò |
|---|---|
| `scopeweaver` + `postgres` | Não: planner/worker + LLM, duyệt request ghi |
| `mythcrawl` | MCP `:8765` (nội bộ) + cổng role `127.0.0.1:18081-18085` (đổi bằng `ROLE_PORTS_HOST`) → Burp |
| `burp-bridge` | Cho ScopeWeaver dùng Burp MCP trên máy host (Burp MCP chỉ nhận Host=127.0.0.1) |
| `bootstrap` | Chạy một lần mỗi lần `up`: khai MCP, rule, skill, proxy trong ScopeWeaver |
| `lab` (profile `lab`) | App mẫu 2 role để thử |

Burp + Logger++ + Burp MCP chạy trên máy host (không đóng gói được vì giấy phép Burp).
