---
status: review
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: [T-24]
touches: [mythcrawl/serve/session.py, mythcrawl/serve/mcp_server.py, mythcrawl/serve/skills/]
---
# T-25 — Tầng 2 + tool `auto_crawl`
Kiểm chứng GET hàng loạt mọi endpoint trong bản đồ cho từng role qua cổng role (httpx async, giới hạn song song,
lịch sự) → reached/denied/404 vào Role matrix. Tool MCP `auto_crawl(roles?)` chạy tầng 0→1→2 cho mọi role trong
MỘT lần gọi, trả gap report gọn cho agent. Cập nhật skill: agent gọi `auto_crawl` trước, sau đó chỉ xử lý gap.

## Nhật ký
- Đã làm: `CrawlSession.auto_crawl` (bản đồ tĩnh → sweep mọi role song song → kiểm chứng GET 2 lượt), module
  `mythcrawl/serve/verify.py` (ứng viên từ bản đồ / role khác / anh em REST, điền id thật — của mình trước rồi role
  khác, không đoán mù; nhận diện "404 mềm" theo chữ ký trang lỗi; bộ lọc từ khóa hành động chặt hơn guard UI),
  tool MCP `auto_crawl`, lệnh `mythcrawl auto`, skill + prompt `sw-crawl` cập nhật. Test `tests/test_verify_plan.py`,
  `tests/test_serve_mcp.py` (gọi `auto_crawl` qua MCP thật: customer bị chặn ở API admin được ghi nhận tự động).
- Kết quả Juice Shop: `docs/PROPOSAL-V2.md` mục 8.
