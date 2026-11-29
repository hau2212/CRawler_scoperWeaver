---
status: done
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: [T-15]
touches: [mythcrawl/serve/, mythcrawl/network/capture.py, mythcrawl/engine/finalize.py, Dockerfile, deploy/]
---
# T-17 — ScopeWeaver làm não: MCP server, cổng role, hàng chờ duyệt, bộ Docker

## Đã làm
- `mythcrawl serve`: 15 tool MCP; `CrawlSession` giữ trình duyệt từng role; hàng chờ request ghi.
- `egress.py` + `mitm_addon.py`: cổng theo role, ghi đè tag + phiên, chặn ngoài scope, nhật ký flow.
- `burp_bridge.py`, `doctor.py`, `sw_bootstrap.py` (API ScopeWeaver đọc từ mã nguồn), skill `crawl-api-roles`.
- `Dockerfile`, `deploy/docker-compose.yml`, workflow GHCR.

## Nhật ký
- Test: test_egress, test_serve_mcp (MCP client thật), test_burp_bridge, test_sw_bootstrap.
- Đã chạy cả stack bằng Docker: bootstrap khai được MCP (ScopeWeaver thấy 15 tool mythcrawl + 2 tool burp qua cầu nối),
  rule, proxy, skill; mô phỏng agent trong mạng Docker → Burp giả ghi 198 API request đều có tag đúng role.
- Chưa làm được ở sandbox: chạy agent với LLM thật (cần key GLM) → T-18.
