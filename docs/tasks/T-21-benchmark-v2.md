---
status: todo
owner:
branch:
depends_on: []
touches: [deploy/bench/, mythcrawl/bench/, tests/test_bench.py]
---
# T-21 — Benchmark có đáp án (crAPI, Juice Shop)
Xem `docs/PROPOSAL-V2.md` mục 5. Làm: lệnh `mythcrawl bench-score --report <xlsx> --truth <openapi|file>` →
recall theo role + tổng, thời gian, số lượt LLM, tag audit; file đáp án Juice Shop sinh từ `server.ts`;
chuẩn hóa path (`{id}` ↔ `:id` ↔ số). Test bằng app lab (đáp án lab viết tay).

## Nhật ký
