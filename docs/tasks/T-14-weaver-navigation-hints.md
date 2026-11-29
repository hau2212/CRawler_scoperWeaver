---
status: todo
owner:
branch:
depends_on: [T-13]
touches: [mythcrawl/weaver/bridge.py, weaver_gateway/app.py, mythcrawl/weaver/mock_gateway.py, mythcrawl/engine/traversal.py]
---
# T-14 — Weaver pha 2 v2: AI gợi ý đường đi tới API còn thiếu

## Bối cảnh
Pha 2 hiện chỉ sửa 2 loại lỗi của thuật toán (form không qua validate, nút chưa rõ nghĩa). API trong bản đồ mà UI
không dẫn tới (sheet Coverage) vẫn chưa được AI xử lý.

## Việc cần làm
1. Endpoint gateway mới `/api/v1/fast/suggest_navigation`: input = API còn thiếu + danh sách màn hình/nút đã thấy;
   output = chuỗi bước gợi ý (url + nhãn nút). Cập nhật cả `weaver_gateway/app.py` và `mock_gateway.py`.
2. Pha 2 thử các gợi ý (vẫn qua route guard có tag), ghi kết quả vào Coverage.

## Nhật ký
