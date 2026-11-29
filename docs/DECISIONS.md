# Nhật ký quyết định (ADR)

Mỗi quyết định ảnh hưởng nhiều người ghi một mục. Không sửa mục cũ — thêm mục mới thay thế.

## D-001 — Kiến trúc kết hợp: MythCrawl là engine, ARTEX là điều phối
- **Bối cảnh**: Tài liệu ban đầu đề xuất ARTEX tự crawl bằng agent; repo đã có engine Playwright tất định chạy được.
- **Quyết định**: Giữ MythCrawl làm engine (rẻ, chạy lại ra cùng kết quả, dễ đo). ARTEX gọi `mythcrawl scan` như
  một skill, đọc Burp MCP, và chỉ dùng agent AI cho phần bản đồ còn thiếu (form khó, wizard).
- **Hệ quả**: Task ARTEX (T-06) phụ thuộc bản fork/tài liệu skill từ mentor; các task khác làm độc lập được.

## D-002 — Tag gắn ở tầng route của trình duyệt, không cần mitmproxy cho bản đầu
- **Quyết định**: `context.route` đã chặn mọi request → ghi đè header tag tại đó (`apply_tag_headers`), rồi đi qua
  `upstream_proxy` (Burp). Mỗi role một BrowserContext riêng; có thể đặt `roles[].proxy` riêng (mô hình mỗi tài khoản một cổng).
- Chặn service worker để không có request đi vòng route.
- **Giới hạn**: frame WebSocket không đi qua route → không gắn tag được ở tầng này (xem T-09).
- Tag mặc định: `X-Role-Tag: <role.label>`, `X-Account-Tag: <account_ref>`, cộng `tagging.static_headers` (header của
  quy trình hiện tại) và `roles[].tag_headers`. Cấu hình lại khi mentor cho danh sách header thật.

## D-003 — Vòng lặp độ phủ
- Vòng 1: crawl từ URL bắt đầu. Vòng n: lấy route trong JS (hash route, `path:` của router) chưa mở + (tùy chọn)
  gọi thử GET chỉ có trong bản đồ. Dừng khi `coverage.stable_rounds` vòng liên tiếp không có API mới, hết seed, hoặc hết ngân sách.
- Gọi thử GET (`coverage.probe_ghost_get`) **mặc định tắt** — chờ mentor xác nhận được phép trên target thật.

## D-004 — Pipeline 2 pha: thuật toán trước, Weaver (AI) sau; wizard `mythcrawl init`
- **Quyết định**: `weaver.phase: after` (mặc định). Pha 1 chạy hoàn toàn không LLM (`WeaverBridge.paused`), và
  đánh dấu chỗ cần AI (`TraversalEngine.ai_targets`): form không sinh request mới / request ghi; nút UNKNOWN bị bỏ qua.
  Pha 2 bật Weaver và chỉ thử lại các chỗ đó, có ngân sách riêng. `phase: inline` giữ hành vi cũ.
- Demo không cần LLM key: `mythcrawl weaver-mock` cùng hợp đồng HTTP với `weaver_gateway/app.py` (luật đơn giản,
  trả `"mock": true`) — không được trình bày nó là AI.
- Cấu hình: wizard `mythcrawl init` ↔ YAML là một. Mật khẩu mặc định lưu dạng `${MC_PASS_<ROLE>}`, `load_config`
  thay từ biến môi trường và báo lỗi rõ nếu thiếu.

## D-005 — Role bỏ qua đăng nhập (SSO/MFA), menu interactive
- `roles[].extra_headers` (JWT/API key) do **route guard** gắn, chỉ cho host trong scope (trước đây là
  `extra_http_headers` của context). Thêm `local_storage`/`session_storage` (seed trước khi app chạy, không ghi đè
  key đã có), `session_check_url` (phải 2xx nếu không thì dừng role với lý do rõ), `manual_login` (`mythcrawl login`
  mở trình duyệt thật, lưu storage_state; **không** cài scope guard lúc này vì IdP SSO ở host khác).
- Giới hạn: token/phiên thủ công không tự gia hạn; storage_state không lưu sessionStorage.
- `mythcrawl` không tham số → menu; `mythcrawl guide` = `docs/HUONG_DAN.md`.

## Câu hỏi mở (chờ mentor)
1. Quy trình hiện tại gắn header bằng cách nào, danh sách header đầy đủ?
2. Bản fork ARTEX nào, có tài liệu viết skill không?
3. Chạy trên môi trường thật hay staging; tốc độ gửi request tối đa?
4. API chỉ thấy trong code (chưa gọi thử) có được tính vào số API phát hiện không?
5. Có cho ghi thật (POST/PUT) trên staging không? Có được gửi DOM cho LLM bên ngoài không?
6. Target đánh giá và số API của quy trình hiện tại để so sánh?
