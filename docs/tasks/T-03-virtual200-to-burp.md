---
status: todo
owner:
branch:
depends_on: [T-01]
touches: [mythcrawl/output/, mythcrawl/burp/ (mới), mythcrawl/cli.py]
---
# T-03 — Đưa request bị giữ lại (Virtual 200) vào Burp

## Bối cảnh
Ở `write_mode: capture_only`, request ghi (POST/PUT/DELETE) bị chặn và trả response giả → không bao giờ tới Burp.
Tester vẫn cần chúng trong Burp (có tag) để replay thủ công.

## Việc cần làm
1. Xuất toàn bộ request đã bắt (có tag, có body) ra file HAR: `output/requests_<role>.har`. Kiểm tra cách import vào Burp (extension, hoặc Burp MCP).
2. Nếu dùng Burp MCP: kiểm chứng tool tạo tab Repeater/Organizer mà **không gửi** request; ghi kết quả vào Nhật ký.
3. Cờ CLI `--export-har`.

## Tiêu chí xong
- [ ] Mọi request `VIRTUAL_200` có trong HAR kèm đủ header tag
- [ ] Test: HAR hợp lệ (parse lại được), số entry = số record
- [ ] README có hướng dẫn import vào Burp

## Nhật ký
