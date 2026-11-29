---
status: done
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: []
touches: [mythcrawl/network/capture.py, mythcrawl/browser/driver.py, mythcrawl/config.py, mythcrawl/analysis/tag_audit.py, mythcrawl/output/excel_builder.py]
---
# T-01 — Tag ở tầng route + upstream proxy (Burp) + Tag audit

## Mục tiêu
Mọi request trong scope mang đúng tag của tài khoản đang chạy; tag do hạ tầng gắn; đi qua Burp; có số liệu kiểm chứng.

## Tiêu chí xong
- [x] `tagging.*`, `roles[].tag_headers`, `upstream_proxy`, `roles[].proxy` trong config
- [x] Ghi đè header (không thêm chồng) trong `_handle_route`; chặn service worker
- [x] Sheet "Tag audit": thiếu tag / sai tag / lẫn phiên = 0
- [x] Test: server lab nhận đúng tag theo phiên; proxy giả lập (vai Burp) thấy mọi API request có tag

## Nhật ký
- Xong bản đầu. Giới hạn: WebSocket không gắn tag ở tầng route (→ T-09). Request bị Virtual 200 không tới Burp (→ T-03).
