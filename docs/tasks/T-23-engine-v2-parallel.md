---
status: todo
owner:
branch:
depends_on: [T-21]
touches: [mythcrawl/engine/, mythcrawl/serve/session.py]
---
# T-23 — Engine v2: nhiều tab mỗi role, các role song song, không quay lui
Hàng đợi trạng thái dùng chung; N worker (tab) mỗi role (mặc định 4); worker mở thẳng URL/route của trạng thái
(chỉ replay khi trạng thái nằm trong modal/tab cùng URL); các role chạy đồng thời (context riêng, cổng riêng).
Giữ nguyên route guard / tag / write hold. Đo bằng T-21 trước và sau.

## Nhật ký
