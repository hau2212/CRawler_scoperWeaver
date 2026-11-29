---
status: review
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: [T-17]
touches: [deploy/install.ps1, deploy/install.cmd, deploy/install.sh, mythcrawl/serve/stackctl.py, mythcrawl/cli.py, .gitattributes]
---
# T-20 — Script cài đặt một chạm + kiểm tra lỗi

## Mục tiêu
Qua máy khác không phải tải/cài từng thứ: chạy một script có menu, chọn 1 là tự làm hết, chọn 2 là kiểm tra lỗi và
hướng dẫn sửa từng bước; phần nào script không làm được (Burp, API key LLM) thì in hướng dẫn.

## Đã làm
- `deploy/install.ps1` (Windows, PowerShell 5.1+, UTF-8 BOM) + `deploy/install.cmd` (bấm đúp) + `deploy/install.sh`
  (Linux/macOS) — cùng menu 0–10, idempotent.
- Mục 1: Docker (winget cài Docker Desktop nếu thiếu, tự mở và đợi engine) → code (git clone, hoặc zip nếu không có
  Git) → `.env` mật khẩu ngẫu nhiên + hỏi 2 link Burp + có chạy lab không → `config/config.yaml` → kiểm tra trùng cổng →
  pull/build/up → đợi bootstrap → kiểm tra → việc làm tay → mở giao diện.
- Phát hiện volume của lần cài trước (mật khẩu Postgres/ScopeWeaver cũ không khớp `.env` mới) → hỏi xóa; khi bootstrap
  lỗi đọc log ScopeWeaver để nói đúng nguyên nhân.
- Lệnh trong container: `mythcrawl check-login`, `sw-status`, `sw-crawl` (`mythcrawl/serve/stackctl.py`); test
  `tests/test_stackctl.py` (ScopeWeaver giả lập có thêm `/api/llm`, `/api/conversations`).
- `.gitattributes`: `.sh` luôn LF, `.ps1/.cmd` CRLF.

## Nhật ký
- `install.sh` đã chạy thật trong sandbox (Docker + mitmproxy giả Burp): mục 1 trên repo có sẵn, mục 1 kiểu máy mới
  (chỉ có file script → clone → cài, có volume cũ → xóa → cài lại), mục 2/4/5/8/9, vòng menu. Lỗi tìm thấy và đã sửa:
  `check-login` mở lại httpx client đã dùng; volume cũ làm ScopeWeaver không vào được Postgres; `sw-crawl` để lại hội
  thoại rỗng khi chưa có LLM.
- `install.ps1` CHƯA chạy được ở sandbox (không có PowerShell) — mới kiểm tra cấu trúc. Người dùng Windows chạy thử
  mục 1 và 2, ghi lỗi (nếu có) vào đây.
- Bước tiếp: khi image GHCR public thì cho mục 1 hỏi "tải image dựng sẵn" thay vì build (nhanh hơn ~10 phút).
