---
status: done
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: [T-13]
touches: [mythcrawl/config.py, mythcrawl/network/capture.py, mythcrawl/browser/driver.py, mythcrawl/engine/traversal.py, mythcrawl/wizard.py, mythcrawl/cli.py, mythcrawl/guide.py]
---
# T-15 — Role bỏ qua đăng nhập, menu interactive, hướng dẫn

## Đã làm
- 4 cách xác thực mỗi role: matkhau / token (header, cookie, localStorage) / thucong (`mythcrawl login`) / khong.
- Header phiên do route guard gắn, chỉ host trong scope; `session_check_url` chặn crawl khi token sai/hết hạn.
- Token/cookie lưu `${MC_TOKEN_<ROLE>_...}` trong YAML như mật khẩu.
- `mythcrawl` → menu; `mythcrawl guide`; `docs/HUONG_DAN.md`.

## Nhật ký
- Test: `tests/test_session_auth.py` (header, cookie, phiên lưu, token sai), test wizard chế độ token.
- Chưa test tự động: `manual_login_live` (cần trình duyệt có màn hình) và seed localStorage trên app thật — thử
  tay trên app có SSO rồi ghi kết quả vào đây.
