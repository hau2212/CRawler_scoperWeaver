---
status: todo
owner:
branch:
depends_on: [T-02]
touches: [mythcrawl/engine/traversal.py, mythcrawl/network/static_js.py]
---
# T-12 — Vòng độ phủ v2: gọi thử API có `{id}` bằng id thật

## Bối cảnh
Ghost có `{id}` hiện bị bỏ qua ("cần id thật"). `NetworkCaptureManager` đã thu id thật từ response (LiveIdPool).

## Việc cần làm
1. Ghép ghost `GET /api/x/{id}` với id cùng loại tài nguyên (`resource_hint`) mà chính role đó đã thấy.
2. Chỉ GET, không phá hủy, giới hạn số lần; vẫn đi qua route guard (có tag).
3. Route có tham số (`/orders/:id`) → mở bằng id thật.

## Nhật ký
