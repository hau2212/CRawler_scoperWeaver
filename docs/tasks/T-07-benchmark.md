---
status: todo
owner:
branch:
depends_on: []
touches: [benchmarks/ (mới)]
---
# T-07 — Benchmark trên crAPI / VAmPI

## Mục tiêu
Số liệu cho tiêu chí hiệu quả 40%: % API tìm được trên app đã biết trước danh sách API.

## Việc cần làm
1. `benchmarks/<app>/docker-compose.yml` (hoặc hướng dẫn chạy), `config.yaml` (tài khoản lab), `ground_truth.json` (lấy từ OpenAPI chính thức của app).
2. `benchmarks/score.py`: so `master_catalog.json` với ground truth sau chuẩn hóa → recall live, recall tính cả ghost, danh sách thiếu.
3. Bảng kết quả trong `benchmarks/RESULTS.md` (ghi commit, ngày, cấu hình).

## Tiêu chí xong
- [ ] Chạy được 1 lệnh cho ít nhất 1 app
- [ ] `RESULTS.md` có số liệu đầu tiên

## Nhật ký
