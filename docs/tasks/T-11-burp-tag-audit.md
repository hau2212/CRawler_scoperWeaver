---
status: todo
owner:
branch:
depends_on: [T-01]
touches: [mythcrawl/burp/ (mới), mythcrawl/analysis/tag_audit.py]
---
# T-11 — Tag audit đọc lại từ lịch sử Burp

## Bối cảnh
Tag audit hiện đọc từ log của crawler. Kiểm chứng mạnh hơn: đọc lại chính lịch sử Burp (nguồn mà tester dùng).

## Việc cần làm
1. Đọc lịch sử Burp: qua Burp MCP, hoặc file XML "Save items" của Burp.
2. Áp lại `audit_tags` lên dữ liệu đó; so số request Burp thấy với số request crawler ghi.

## Nhật ký
