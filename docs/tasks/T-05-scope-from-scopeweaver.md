---
status: todo
owner:
branch:
depends_on: []
touches: [mythcrawl/weaver/bridge.py, mythcrawl/config.py, weaver_gateway/app.py]
---
# T-05 — Lấy scope từ ScopeWeaver

## Việc cần làm
1. Xác định API thật của ScopeWeaver để lấy danh sách host trong scope theo project (hỏi mentor / đọc code ScopeWeaver).
2. `weaver.scope_from_server: true` → khi khởi động, gọi API và gộp vào `scope_hosts`. Lỗi mạng → dừng có thông báo rõ (không crawl ngoài scope).
3. Phân tích tĩnh/OpenAPI probe chạy cho mọi host trong scope, không chỉ `target_url`.

## Tiêu chí xong
- [ ] Test với server giả lập trả danh sách host
- [ ] `mythcrawl scan --dry-run` in ra scope lấy từ server

## Nhật ký
