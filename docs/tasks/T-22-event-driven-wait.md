---
status: in_progress
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: []
touches: [mythcrawl/browser/driver.py, mythcrawl/engine/traversal.py]
---
# T-22 — Chờ theo sự kiện + chặn tài nguyên nặng + gộp phần tử cùng khuôn

## Đã làm
- `BrowserDriver.wait_settled`: đếm request UI-liên-quan đang bay + đồng hồ MutationObserver thay cho `networkidle`
  + ngủ cố định. Lab 2 role: 76,6 s → 48,7 s, kết quả giống hệt (state/API/độ phủ/tag audit).

## Còn lại
- Chặn image/font/media (trả 200 rỗng để layout không vỡ) — cấu hình bật/tắt, mặc định bật.
- Gộp phần tử cùng khuôn (các hàng của bảng/danh sách) → chỉ bấm 1–2 mẫu.

## Nhật ký
- Profile: script trong PROPOSAL-V2 mục 1 (bọc `wait_settled`, `restore_state`, `navigate_safely`, `click_element`).
