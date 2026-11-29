---
status: todo
owner:
branch:
depends_on: [T-01]
touches: [tools/tag_proxy/ (mới), docs/]
---
# T-09 — Proxy riêng cho từng tài khoản (mitmproxy) + WebSocket

## Bối cảnh
Tag ở tầng route chỉ áp dụng cho trình duyệt. Khi agent dùng curl/script, hoặc với frame WebSocket, cần proxy gắn tag theo cổng.

## Việc cần làm
1. Addon mitmproxy: mỗi cổng ↔ một tài khoản, ghi đè header tag, upstream là Burp.
2. `roles[].proxy` trỏ vào cổng tương ứng (đã có sẵn trong config).
3. Ghi chú cách khóa mạng (container/firewall) cho bản sau.

## Nhật ký
