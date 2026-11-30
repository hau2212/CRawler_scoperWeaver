# Bộ test (benchmark) — app có sẵn image, có đáp án API

Chỉ chạy trên máy của bạn / mạng lab. Các app này **cố tình có lỗ hổng**: không mở ra Internet.

## 1. OWASP crAPI — ~50 API (44 operation trong OpenAPI), role user / mechanic / admin
```bash
curl -o crapi-compose.yml https://raw.githubusercontent.com/OWASP/crAPI/main/deploy/docker/docker-compose.yml
docker compose -f crapi-compose.yml pull
docker compose -f crapi-compose.yml --compatibility up -d
```
- Web: http://localhost:8888 · hộp thư (mã OTP, xác nhận email): http://localhost:8025
- Đáp án: https://raw.githubusercontent.com/OWASP/crAPI/main/openapi-spec/crapi-openapi-spec.json
- Tài khoản: tự đăng ký trên web (user); tài khoản admin / mechanic có sẵn: xem `docs/` trong repo crAPI.
- Trong MythCrawl /ui: target `http://host.docker.internal:8888` (Burp cần override
  `host.docker.internal → 127.0.0.1` như khi chạy lab).
- Tắt: `docker compose -f crapi-compose.yml down --volumes`

## 2. OWASP Juice Shop — ~116 route, role customer / admin / deluxe / accounting
```bash
docker run -d --name juice-shop -p 127.0.0.1:3002:3000 bkimminich/juice-shop
```
- Web: http://localhost:3002 (cổng 3002 để không trùng app lab 3000)
- Trong /ui: target `http://host.docker.internal:3002`; tự đăng ký tài khoản customer; admin là thử thách của
  chính Juice Shop (xem tài liệu Juice Shop).
- Đáp án tạm: các route `app.get/post/...` trong `server.ts` của repo juice-shop (T-21 sẽ sinh file đáp án).
- Tắt: `docker rm -f juice-shop`

## 3. Nhỏ, nhanh
- VAmPI: `docker run -d -p 127.0.0.1:5005:5000 erev0s/vampi` (OpenAPI ở `/openapi.json` theo tài liệu VAmPI)

## Chấm điểm
```bash
mythcrawl auto -c juice.yaml -o output/bench --minutes 5
mythcrawl bench-score output/bench/run-<...> -t deploy/bench/truth/juice-shop.txt --missing
```
Đáp án có sẵn: `truth/juice-shop.txt` (v20.5.0), `truth/crapi.txt`, `truth/lab.txt`. Sinh lại:
`mythcrawl bench-truth server.ts -o truth/juice-shop.txt` hoặc `mythcrawl bench-truth crapi-openapi-spec.json -o ...`.

Docker Hub báo 429 (giới hạn lượt tải)? Kéo qua mirror của Google: `docker pull mirror.gcr.io/bkimminich/juice-shop`.
Ghi kết quả mỗi lần chạy vào `docs/tasks/T-21-benchmark-v2.md` (mục Nhật ký) để cả nhóm so sánh.
