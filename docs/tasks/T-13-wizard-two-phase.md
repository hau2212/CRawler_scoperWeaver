---
status: done
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: [T-01, T-02]
touches: [mythcrawl/wizard.py, mythcrawl/cli.py, mythcrawl/engine/traversal.py, mythcrawl/weaver/, mythcrawl/config.py]
---
# T-13 — Wizard `mythcrawl init` + pipeline 2 pha + weaver-mock

## Đã làm
- `mythcrawl init` hỏi 7 bước, lưu YAML gọn (chỉ giá trị khác mặc định), `--from` để sửa file có sẵn, thử đăng nhập
  từng tài khoản, kiểm tra Burp/Weaver, chạy luôn.
- Mật khẩu lưu `${MC_PASS_<ROLE>}`; `load_config` thay từ env, thiếu thì báo lỗi rõ.
- Pha 1 (thuật toán, không LLM) đánh dấu chỗ cần AI; pha 2 (Weaver) chỉ thử lại các chỗ đó. Cột `Found by` trong Excel.
- `mythcrawl weaver-mock` + lab có form voucher validate chặt để demo pha 2.

## Nhật ký
- Test: `tests/test_wizard_and_weaver.py`. Hướng tiếp: T-14 (AI gợi ý đường đi tới API còn thiếu).
