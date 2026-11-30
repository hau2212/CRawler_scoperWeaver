---
status: review
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: []
touches: [deploy/bench/, mythcrawl/bench/, tests/test_bench.py]
---
# T-21 — Benchmark có đáp án (crAPI, Juice Shop)
Xem `docs/PROPOSAL-V2.md` mục 5. Làm: lệnh `mythcrawl bench-score --report <xlsx> --truth <openapi|file>` →
recall theo role + tổng, thời gian, số lượt LLM, tag audit; file đáp án Juice Shop sinh từ `server.ts`;
chuẩn hóa path (`{id}` ↔ `:id` ↔ số). Test bằng app lab (đáp án lab viết tay).

## Nhật ký
- Đã làm: `mythcrawl/bench/score.py` (đáp án từ OpenAPI / danh sách / Express `server.ts` kèm REST tự sinh kiểu
  finale), lệnh `bench-score` và `bench-truth`, đáp án `deploy/bench/truth/{lab,juice-shop,crapi}.txt`, test
  `tests/test_bench.py`. Số đo: `docs/PROPOSAL-V2.md` mục 8.
- Docker Hub chặn theo lượt (429) trong sandbox → kéo Juice Shop qua `mirror.gcr.io/bkimminich/juice-shop`.
- crAPI chưa chạy trong sandbox (nhiều image); đáp án đã có — người có máy chạy và ghi số vào đây.
