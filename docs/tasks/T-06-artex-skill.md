---
status: blocked
owner:
branch:
depends_on: [T-01, T-02]
touches: [integrations/artex/ (mới)]
---
# T-06 — Bọc MythCrawl thành skill ARTEX + Burp MCP

## Bị chặn bởi
Câu hỏi mở số 2 trong `docs/DECISIONS.md` (bản fork ARTEX, tài liệu viết skill).

## Việc cần làm (khi được mở)
1. Skill `crawl-api`: nhận URL + file tài khoản → chạy `mythcrawl scan -c ... --no-llm --burp ...` → trả `master_catalog.json` + sheet Coverage.
2. Kết nối Burp MCP; ARTEX đọc lịch sử để kiểm tra lại số API/tag.
3. Phần agent: lấy danh sách `uncovered` (Coverage) → giao cho agent thử đi tới bằng trình duyệt (vẫn dùng context đã gắn tag).

## Nhật ký
