---
status: done
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: []
touches: [mythcrawl/engine/traversal.py, mythcrawl/network/static_js.py, mythcrawl/analysis/coverage.py]
---
# T-02 — Vòng lặp độ phủ v1

## Mục tiêu
Crawl → so với bản đồ (JS/OpenAPI/route) → tạo seed mới → lặp tới khi không còn API mới. Mọi mục chưa phủ có lý do.

## Tiêu chí xong
- [x] Thu route từ JS (hash route, `path:` của router), URL API tuyệt đối trên host trong scope
- [x] `coverage.max_rounds`, `stable_rounds`, `seed_routes_from_js`, `probe_ghost_get` (mặc định tắt)
- [x] Sheet "Coverage": % bản đồ đã phủ, thống kê từng vòng, danh sách chưa phủ + lý do
- [x] Test: màn hình chỉ có trong router JS được crawl ở vòng 2 (kể cả API sau nút trên màn hình đó)

## Nhật ký
- Bỏ qua route có tham số (`/orders/:id`) và màn hình trùng DOM với màn đã crawl. Hướng tiếp: T-04, T-12.
