---
status: todo
owner:
branch:
depends_on: [T-02]
touches: [mythcrawl/network/static_js.py, tests/test_unit_core.py]
---
# T-04 — Phân tích tĩnh nâng cao (tăng kích thước bản đồ)

## Bối cảnh
Regex hiện tại chỉ bắt chuỗi bắt đầu bằng `/api|/rest|/v1|/graphql|/auth|/admin|/internal|/services`.
Bỏ sót: `axios.create({baseURL}) + "/orders"`, template literal nhiều đoạn, source map, chunk JS lazy-load chưa tải.

## Việc cần làm
1. Đọc file `.map` (source map) nếu được phục vụ → quét source gốc.
2. Tích hợp `jsluice` (nếu có binary) làm nguồn bổ sung, fallback regex khi không có.
3. Nhận diện `baseURL` + đường dẫn tương đối; method từ `axios.post(...)`, `fetch(..., {method})`.
4. Tải các chunk JS được tham chiếu trong bundle (webpack chunk map) nhưng chưa được trình duyệt tải.

## Tiêu chí xong
- [ ] Unit test cho từng mẫu mã ở trên
- [ ] Không thêm false positive trên lab (test e2e vẫn xanh)
- [ ] Số API trong bản đồ tăng trên ít nhất 1 app benchmark (ghi số vào Nhật ký)

## Nhật ký
