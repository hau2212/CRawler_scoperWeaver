---
status: todo
owner:
branch:
depends_on: [T-24]
touches: [mythcrawl/serve/session.py, mythcrawl/serve/mcp_server.py, mythcrawl/serve/skills/]
---
# T-25 — Tầng 2 + tool `auto_crawl`
Kiểm chứng GET hàng loạt mọi endpoint trong bản đồ cho từng role qua cổng role (httpx async, giới hạn song song,
lịch sự) → reached/denied/404 vào Role matrix. Tool MCP `auto_crawl(roles?)` chạy tầng 0→1→2 cho mọi role trong
MỘT lần gọi, trả gap report gọn cho agent. Cập nhật skill: agent gọi `auto_crawl` trước, sau đó chỉ xử lý gap.

## Nhật ký
