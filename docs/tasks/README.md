# Bảng việc

Mỗi việc là một file `T-xx-*.md` (mỗi người sửa file riêng → không conflict). Quy trình nhận/bàn giao: `CLAUDE.md` mục 2.

Front-matter của mỗi file:
```
status: todo | in_progress | review | done | blocked
owner:            # tên người đang giữ (trống = ai cũng nhận được)
branch:           # feat/T-xx-...
depends_on:       # task phải xong trước
touches:          # file/module dự kiến sửa (để tránh hai người cùng sửa một chỗ)
```

| ID | Việc | Giai đoạn | Trạng thái lúc tạo |
|---|---|---|---|
| T-01 | Tag ở tầng route + upstream proxy (Burp) + Tag audit | 1 | done |
| T-02 | Vòng lặp độ phủ v1 (route JS, gọi thử ghost, sheet Coverage) | 3 | done |
| T-03 | Đưa request bị Virtual 200 vào Burp (HAR / Burp MCP) | 2 | todo |
| T-04 | Phân tích tĩnh nâng cao: source map, jsluice, baseURL ghép chuỗi | 3 | todo |
| T-05 | Lấy scope từ ScopeWeaver | 3 | todo |
| T-06 | Bọc MythCrawl thành skill ARTEX + Burp MCP | 4 | done (qua T-17: ScopeWeaver = ARTEX) |
| T-07 | Benchmark trên crAPI / VAmPI (có danh sách API thật) | 4 | todo |
| T-08 | Chế độ `staging_active`: cho ghi thật trên staging | 2 | blocked (chờ mentor) |
| T-09 | Proxy riêng cho từng tài khoản cho công cụ ngoài trình duyệt + tag WebSocket | 1 | phần cổng: done (T-17); WebSocket: todo |
| T-10 | Mặc định không gửi DOM ra LLM ngoài; hỗ trợ LLM tự host | — | todo |
| T-11 | Tag audit đọc lại từ lịch sử Burp (qua Burp MCP / file export) | 4 | todo |
| T-12 | Vòng độ phủ v2: dùng id thật đã thu (LiveIdPool) để gọi thử API có `{id}` | 3 | todo |
| T-13 | Wizard `mythcrawl init` + pipeline 2 pha (thuật toán → Weaver) + weaver-mock | — | done |
| T-15 | Role bỏ qua đăng nhập (header/cookie/localStorage, đăng nhập thủ công), menu interactive, hướng dẫn | — | done |
| T-16 | Proxy gắn tag tự mở cổng riêng cho từng role (cho Burp Repeater / curl / script) | 1 | done (T-17) |
| T-17 | `mythcrawl serve` (MCP) + cổng mitmproxy theo role + hàng chờ duyệt + Burp MCP bridge + bộ Docker | — | done |
| T-18 | Chạy thật với LLM (GLM) trên ScopeWeaver + Burp/Logger++ thật; tinh chỉnh skill theo kết quả | 4 | todo |
| T-19 | Thu nhỏ image mythcrawl (chỉ Chromium thay vì cả 3 trình duyệt) | — | todo |
| T-20 | Script cài đặt menu (`deploy/install.ps1/.cmd/.sh`) + lệnh `check-login` / `sw-status` / `sw-crawl` | — | review |
| T-21 | Benchmark có đáp án (crAPI ~50 API, Juice Shop) + lệnh chấm recall — xem `docs/PROPOSAL-V2.md` | — | review |
| T-22 | Chờ theo sự kiện (đã làm: −36% thời gian lab) + chặn ảnh/font + gộp phần tử cùng khuôn | — | in_progress |
| T-23 | Engine v2: nhiều tab/role, các role song song, không quay lui | — | todo |
| T-24 | Tầng 0: bản đồ API tĩnh (lời gọi JS có method, source map, OpenAPI; còn GraphQL, katana) | — | review |
| T-25 | Tầng 2: kiểm chứng GET hàng loạt + tool `auto_crawl` / lệnh `mythcrawl auto` | — | review |
| T-26 | Tầng 3: AI viết recipe, lưu & chạy lại không cần LLM | — | todo |
| T-14 | Weaver pha 2 v2: AI gợi ý đường đi tới API còn thiếu trong Coverage (endpoint gateway mới) | 4 | todo |

Thứ tự gợi ý khi nhiều người làm song song (không đụng file của nhau):
- Người A: T-04 (`network/static_js.py`) → T-12
- Người B: T-03 + T-11 (`output/`, module mới `mythcrawl/burp/`)
- Người C: T-07 (`benchmarks/`) — làm ngay được, cho số liệu tiêu chí 40%
- Người D: T-05 (`weaver/`) → T-10
- T-06, T-08 nhận khi mentor đã trả lời.
