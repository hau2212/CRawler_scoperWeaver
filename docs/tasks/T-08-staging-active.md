---
status: blocked
owner:
branch:
depends_on: [T-01]
touches: [mythcrawl/network/capture.py, mythcrawl/config.py]
---
# T-08 — Chế độ `staging_active`

## Bị chặn bởi
Câu hỏi mở số 5 (có cho ghi thật trên staging không).

## Ý tưởng
Cho request ghi đi thật để wizard nhiều bước nhận id thật, nhưng vẫn chặn: danh sách từ khóa nguy hiểm, giới hạn số request ghi/phút, allowlist đường dẫn.

## Nhật ký
