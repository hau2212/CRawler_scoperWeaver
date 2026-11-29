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

## D-006 — ScopeWeaver làm agent chính, MythCrawl là MCP server, cổng mitmproxy theo role, bộ Docker
- ScopeWeaver = ARTEX (bản dịch). Nó là **não** (planner/worker + LLM), gọi MythCrawl qua **MCP Streamable HTTP**
  (`mythcrawl serve`, 15 tool). MythCrawl giữ trình duyệt đã đăng nhập của từng role; mật khẩu nằm trong config của
  MythCrawl, không qua LLM.
- **Cổng = danh tính role**: mitmproxy mở 8081, 8082… (một cổng mỗi role), ghi đè tag + header phiên, chặn ngoài
  scope, upstream = Burp. Trình duyệt của role và `http_request` của agent đều đi qua cổng của role; tester dùng
  được cổng đó cho curl/Repeater. Route guard trong trình duyệt vẫn gắn tag (hai lớp).
- **Request ghi bị giữ** (hàng chờ). Chỉ gửi qua tool `send_held_request` — ScopeWeaver interception rule `ask`
  (tool_name chứa `send_held_request`, timeout 900 s → deny) bắt người duyệt. Rule `deny` cho
  `mcp__burp__send_*`/`set_*` để agent không gửi traffic bỏ qua cổng role.
- Burp MCP chỉ nhận `Host` localhost/127.0.0.1 (KtorServerManager) → `burp-bridge` đổi Host cho container.
- `global_proxy` của ScopeWeaver (MITM 8788) → Burp, để traffic của worker ScopeWeaver cũng vào Burp.
- Skill `crawl-api-roles` (frontmatter `mcps: mythcrawl, burp`) đóng trong gói, bootstrap đẩy lên qua API.
- Đóng gói: `deploy/docker-compose.yml` (postgres, scopeweaver, mythcrawl, burp-bridge, bootstrap, lab). Image
  `ghcr.io/<owner>/mythcrawl` build bằng workflow `docker.yml`. Đã chạy thử cả stack với ScopeWeaver build từ mã nguồn.
- Giới hạn: agent chạy tool Bash riêng của ScopeWeaver vẫn có thể gửi request không tag → skill cấm + nên giới hạn
  tool của agent; khóa mạng thật cần firewall (chưa làm). README ScopeWeaver ghi chỉ dùng cho nghiên cứu/lab — hỏi
  mentor trước khi dùng trên hệ thống thật.

## D-007 — Skill bền vững + chặn Bash/curl tới target
- Lần chạy thật đầu tiên: skill do bootstrap tạo nằm trong `/app/skills` của container (không có volume) → mất khi
  container scopeweaver bị tạo lại; agent GLM báo "skill doesn't exist", tự chuyển sang `api-recon` và gọi `curl`
  thẳng vào target (request không có tag). Sửa: named volume `swskills:/app/skills`; bootstrap đọc target/scope từ
  config và tạo rule `deny` (tool_input regex: lệnh/ code HTTP client + host target). Đã kiểm trên ScopeWeaver thật.

## D-008 — Giao diện cấu hình thay cho sửa YAML; chẩn đoán đăng nhập theo từng role
- `mythcrawl serve` phục vụ `/ui` (cùng cổng 8765, publish 127.0.0.1). Form lưu ở `<workdir>/console/form.json`,
  bí mật ở `secrets.json` (0600), không bao giờ trả về trình duyệt; trống = giữ. Lưu → validate qua CrawlerConfig →
  thay `session.base_config` (đóng phiên đang chạy) → cập nhật rule chặn curl trong ScopeWeaver. Lần đầu seed từ YAML.
- "Thử đăng nhập" = `start_session(restart=True)` → kiểm tra đúng đường thật.
- `start_session` bắt lỗi từng role; trước khi đăng nhập kiểm tra target tới được qua cổng role (báo rõ: không tới
  được / 502 từ chuỗi proxy / bị chặn scope / sai mật khẩu-selector). `doctor` thêm "Target (đi thẳng)" và "Target qua Burp".

## Câu hỏi mở (chờ mentor)
1. Quy trình hiện tại gắn header bằng cách nào, danh sách header đầy đủ?
2. Bản fork ARTEX nào, có tài liệu viết skill không?
3. Chạy trên môi trường thật hay staging; tốc độ gửi request tối đa?
4. API chỉ thấy trong code (chưa gọi thử) có được tính vào số API phát hiện không?
5. Có cho ghi thật (POST/PUT) trên staging không? Có được gửi DOM cho LLM bên ngoài không?
6. Target đánh giá và số API của quy trình hiện tại để so sánh?
