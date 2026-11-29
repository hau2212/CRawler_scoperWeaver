---
status: todo
owner:
branch:
depends_on: [T-01, T-15]
touches: [mythcrawl/proxy/ (mới), mythcrawl/cli.py]
---
# T-16 — Tool tự mở cổng proxy gắn tag cho từng role

## Bối cảnh
Hiện tại tool KHÔNG tự mở cổng: tag + phiên được gắn bên trong trình duyệt của từng role, `roles[].proxy` chỉ trỏ tới
cổng có sẵn (Burp listener). Khi tester muốn gửi request tay (Burp Repeater, curl, script) với đúng tag + phiên của
một role, cần một cổng riêng cho role đó.

## Việc cần làm
1. `mythcrawl proxy -c config.yaml`: mở `127.0.0.1:<base+i>` cho role i (HTTP + CONNECT/TLS qua mitmproxy hoặc
   tự viết), ghi đè tag + header/cookie phiên của role, upstream = Burp.
2. In bảng `role → cổng`; ghi vào Excel sheet Accounts.

## Nhật ký
