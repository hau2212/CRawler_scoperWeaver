# Đề xuất MythCrawl v2 — nhanh trước, AI sau, AI viết "recipe"

Trạng thái: **đề xuất** (chưa phải quyết định). Khi được duyệt → chép phần "Quyết định" thành D-009 trong
`docs/DECISIONS.md`, các việc ở mục 7 đã có file `docs/tasks/T-21..T-26`.

## 1. Đo được gì (app lab, 2 role, không LLM — `scratchpad` profile, 30/11/2026)

| Phần | Thời gian | Ghi chú |
|---|---|---|
| Tổng | **76,6 s** | 71 thao tác, 23 màn hình, 18 API |
| Chờ trang "yên" (`wait_settled`) | 62,4 s (157 lần, ~400 ms/lần) | `networkidle` + ngủ cố định 500 ms |
| Khôi phục trạng thái (`restore_state`) | 38,4 s (50 lần) | quay lại / tải lại / bấm lại chuỗi click |
| Điều hướng | 24,4 s | |
| Bấm + đọc DOM (việc thật) | **~8 s** | |

→ ~80% thời gian là **ngồi chờ**. App lab chạy cục bộ nên đây là trường hợp *tốt nhất*: site thật có polling /
analytics làm `networkidle` không bao giờ đạt → mỗi lần chờ chạm trần 3 s → cùng số thao tác mất 8–10 phút/role.

Phía agent (ScopeWeaver + GLM) còn chậm hơn: mỗi tool call là một lượt LLM (5–30 s), agent tự gọi
`click`/`fill_form` từng cái một, và `crawl_sweep` chạy tuần tự từng role.

**Đã sửa ngay (bước 1, đo lại):** thay `networkidle` + ngủ cố định bằng *bộ phát hiện trang yên* — đếm request
UI-liên-quan đang bay (document/script/xhr/fetch; bỏ qua ảnh, font, websocket, request treo > 2 s như long-poll) +
đồng hồ MutationObserver; trả về khi 150 ms không có request và 120 ms DOM không đổi. Cùng kết quả (state, API,
độ phủ, tag audit PASS) trong **48,7 s (−36%)**. Trên site có polling, mức giảm lớn hơn nhiều (trần cũ 3 s/lần).

## 2. Vì sao chậm — 3 nguyên nhân gốc

1. **Chờ theo giờ, không theo sự kiện** (đã sửa phần lớn ở bước 1).
2. **Một tab, tuần tự, quay lui**: mỗi role chỉ có 1 trang; sau mỗi thao tác phải khôi phục trạng thái cũ (back /
   reload / replay chuỗi click) rồi mới thử nút tiếp theo. Các role chạy lần lượt.
3. **LLM ngồi ghế lái**: agent quyết định từng click → mỗi click = một lượt LLM. LLM giỏi *hiểu* (form khó, luồng
   nghiệp vụ, dữ liệu hợp lệ), dở và đắt khi *lái* từng bước.

## 3. Học được gì từ bên ngoài

| Nguồn | Ý tưởng lấy về |
|---|---|
| [katana](https://github.com/projectdiscovery/katana) (ProjectDiscovery) | Crawl tĩnh + headless, `-xhr-extraction`, `-jsluice`: lấy endpoint cực nhanh *không cần bấm* — chạy như **nguồn phụ** qua cổng role (tag do cổng gắn) |
| [jsluice](https://bishopfox.com/blog/jsluice-javascript-technical-deep-dive) (BishopFox) | Phân tích **AST** JS (bắt cả URL ghép chuỗi, `fetch`, XHR) thay cho regex; kết hợp **source map** để lấy lại mã gốc |
| [crawlergo](https://github.com/Qianlitp/crawlergo) | Thu **mọi DOM event listener** rồi kích hoạt hàng loạt (không chỉ nút), điền form theo loại trường |
| [Stagehand caching](https://docs.stagehand.dev/best-practices/caching) | AI giải một lần → **lưu hành động** → lần sau chạy lại *không cần LLM* (nhanh 10–100× theo nhà phát triển) |
| [YuraScanner, NDSS 2025](https://www.ndss-symposium.org/wp-content/uploads/2025-388-paper.pdf) | LLM đặt *mục tiêu nghiệp vụ* (task) để đi sâu vào trạng thái mà crawler thường không tới |
| [Crawlee](https://terminalskills.io/skills/crawlee) | Hàng đợi request, nhiều worker song song, retry — thay vì một vòng lặp tuần tự |
| Mẫu "planner–executor" ([Strobes](https://strobes.co/blog/ai-powered-pentesting-crawling-attack-surface-discovery/), [L. Berton](https://lucaberton.com/blog/llm-end-to-end-testing-playwright/)) | Code thường crawl; model đề xuất kịch bản; code chạy song song; model xử lý phần thất bại |
| Mẹo Playwright ([chặn tài nguyên](https://www.zenrows.com/blog/blocking-resources-in-playwright)) | Chặn ảnh/font/media (giữ JS); route ở cấp context; `service_workers: block` (đã có) |

## 4. Kiến trúc đề xuất

```
                 ┌──────────── 1 tool call: auto_crawl(roles=all) ─────────────┐
Tầng 0 (giây)    │ Thu bản đồ tĩnh: bundle JS + source map → AST (kiểu jsluice) │
                 │ + dò /swagger.json /openapi.json /v3/api-docs /graphql       │
                 │ + katana (tùy chọn) qua cổng role                            │
Tầng 1 (phút)    │ Trình duyệt song song: mỗi role N tab (mặc định 4), các role │
                 │ chạy cùng lúc; chờ theo sự kiện; KHÔNG quay lui: mỗi worker  │
                 │ mở thẳng URL/route của trạng thái; gộp phần tử cùng khuôn    │
                 │ (hàng của bảng), kích hoạt event listener, chặn ảnh/font     │
Tầng 2 (giây)    │ Kiểm chứng trực tiếp: GET mọi endpoint trong bản đồ cho từng │
                 │ role qua cổng role (httpx async, 20 song song) → reached /   │
                 │ denied / 404 → ma trận role & ứng viên BFLA                  │
                 └──────────────── trả về: báo cáo + GAP REPORT gọn ────────────┘
Tầng 3 (AI)       Agent chỉ đọc gap report (form không qua, luồng nhiều bước,
                  endpoint cần id thật) và VIẾT RECIPE:
                  run_recipe(role, steps=[navigate, click, fill, wait, expect, eval_js])
                  → recipe chạy được được LƯU vào thư viện của target → lần sau và
                  cho role khác được chạy lại tự động, không tốn LLM.
```

### AI can thiệp tới đâu (và vì sao không cho "tự sửa code lúc chạy")
- **Recipe (DSL JSON)**: điều hướng, bấm, điền, chờ, kiểm tra, và `eval_js` chạy *trong trang* — mọi request vẫn đi
  qua route guard + cổng role nên **tag vẫn do hạ tầng gắn** (nguyên tắc số 2 trong CLAUDE.md giữ nguyên).
- **Extractor plugin**: AI viết quy tắc trích endpoint riêng cho target (regex / AST pattern / JS chạy trong trang),
  lưu cạnh recipe, bật cho lần chạy sau.
- **Không cho chạy Python tùy ý do AI viết trong container**: Python có thể gửi request đi thẳng, bỏ qua cổng role
  → mất tag, mất kiểm soát ghi. Đây là ranh giới an toàn.
- **"Tự nâng cấp bản thân" theo cách kiểm chứng được**: coding agent (Claude Code của từng người trong nhóm) sửa
  engine trên nhánh, chạy **benchmark** (mục 5); chỉ merge khi điểm tăng (độ phủ ↑, thời gian ↓, tag audit PASS).
  Đây là vòng tự cải tiến có thước đo — khác với tự sửa code lúc đang crawl target thật (không kiểm chứng được và
  có thể phá các bảo đảm an toàn).

## 5. Bộ test (benchmark) có đáp án

| App | API | Role | Vì sao chọn | Chạy |
|---|---|---|---|---|
| **OWASP crAPI** | **44 operation** trong OpenAPI spec chính thức (đếm từ `openapi-spec/crapi-openapi-spec.json`) | user, mechanic, admin | Đúng cỡ ~50 API, SPA React, nhiều service, có đáp án | compose chính thức, cổng 8888 (+ mailhog 8025) |
| **OWASP Juice Shop** | ~116 route khai báo trong `server.ts` + REST tự sinh | customer, admin, deluxe, accounting | SPA Angular, 1 container, rất phổ biến | `bkimminich/juice-shop`, cổng 3000 |
| Damn Vulnerable RESTaurant | ~30, có `/docs` | Customer, Employee, Chef | Chỉ API (không UI) → thử tầng 0/2 | build từ repo (cần privileged) |
| VAmPI | ~12, OpenAPI | user, admin | Nhỏ, kiểm tra nhanh | `erev0s/vampi` |
| App lab có sẵn | 16 | admin, customer | Test CI | `mythcrawl lab-serve` |

Thước đo: **recall** (API tìm được / API trong đáp án, theo từng role), thời gian tới 90% recall, số lượt LLM,
tag audit. Hướng dẫn chạy: `deploy/bench/README.md`.

Mục tiêu đề xuất (để kiểm chứng, chưa phải cam kết): crAPI 3 role, không LLM → ≥ 80% operation GET trong ≤ 5 phút;
có AI + recipe → ≥ 90% tổng operation; lần chạy thứ hai (recipe đã lưu) không cần LLM.

## 6. Viết lại hay nâng cấp?

**Giữ hạ tầng, viết lại lõi khám phá.**
- Giữ (đã có test, đúng nguyên tắc): route guard + tag, cổng role mitmproxy, hàng chờ ghi + duyệt, MCP server,
  console /ui, Excel 8 sheet, tag audit, script cài đặt.
- Viết lại: `engine/traversal.py` + `engine/state_manager.py` → engine v2 (hàng đợi trạng thái, worker song song,
  không quay lui), tầng 0 + tầng 2 mới, tool `auto_crawl` / `run_recipe`.
- Không chuyển hẳn sang Go/katana: katana không đăng nhập theo role, không giữ trạng thái SPA, không điền form khó —
  dùng nó làm nguồn phụ là đủ.

## 7. Lộ trình (mỗi việc một file task, làm song song được)

| Task | Việc | Phụ thuộc |
|---|---|---|
| T-21 | **Benchmark**: profile `bench` (Juice Shop, crAPI), script chấm recall theo OpenAPI/đáp án, in bảng điểm | — |
| T-22 | Chờ theo sự kiện (bước 1, **đã làm**) + chặn ảnh/font/media + gộp phần tử cùng khuôn | — |
| T-23 | Engine v2: N tab/role + các role song song + không quay lui (mở thẳng route) | T-21 để đo |
| T-24 | Tầng 0: source map + AST JS + dò OpenAPI/GraphQL + katana tùy chọn qua cổng role | — |
| T-25 | Tầng 2: kiểm chứng GET hàng loạt qua cổng role + `auto_crawl` (1 tool call cho tầng 0–2) | T-24 |
| T-26 | Tầng 3: `run_recipe` (DSL), thư viện recipe theo target, replay cho role khác, skill cập nhật | T-25 |

Thứ tự khuyên dùng: **T-21 trước** (không có thước đo thì không biết nhanh hơn thật hay không), rồi T-24/T-25 (lợi
lớn nhất: phần lớn API lấy được trong vài giây không cần bấm), rồi T-23, T-26.

## 8. Kết quả đợt 1 (T-21 + T-24 + T-25, đo 30/11/2026 trong sandbox)

OWASP Juice Shop v20.5.0, 2 role (admin, customer), đáp án 129 API (`deploy/bench/truth/juice-shop.txt`, 60 GET),
chấm bằng `mythcrawl bench-score`. Không LLM.

| Cách chạy | Thời gian (2 role) | Gọi thật | GET gọi thật | Tính cả bản đồ tĩnh | Tag audit |
|---|---|---|---|---|---|
| `scan` cũ (tuần tự, 5 phút/role) | 611 s | 20 (15,5%) | 16/60 (26,7%) | 36 (27,9%) | FAIL (báo động giả*) |
| `auto --no-sweep` (mới) | **7 s** | 47 (36,4%) | 46/60 (76,7%) | **96 (74,4%)** | PASS |
| `auto` 5 phút/role, song song (mới) | 313 s | **51 (39,5%)** | **47/60 (78,3%)** | **96 (74,4%)** | PASS |

App lab: `auto` 29 s cho 2 role (cũ 85 s), GET 10/10 cho cả hai role (customer cũ 7/10), tag audit PASS.

\* Hai role gửi cùng cookie giao diện trước đăng nhập (`welcomebanner_status=dismiss`) → bị tính là "dùng chung phiên".
Đã sửa: dấu vân tay phiên chỉ tính Authorization + cookie dạng phiên.

Đọc kết quả:
- Bản đồ tĩnh mới (đọc lời gọi `http.get/post/put/delete`, `fetch`, `axios`, `$.ajax`, nối biến `this.host + "/x"`)
  một mình đã lấy 89/129 API trong 0,1 s trên bundle 1,3 MB; regex cũ chỉ ra 34 mục và luôn đoán GET.
- Sweep UI 5 phút thêm rất ít so với bản đồ + kiểm chứng → ưu tiên tiếp theo là T-26 (AI viết recipe cho form/luồng
  ghi) và T-23 (engine song song) thay vì tăng thời gian sweep.
- Còn thiếu (33/129): gần hết là PUT/DELETE/POST của REST tự sinh mà giao diện không gọi — cố ý không tự gửi
  (capture_only); 7 GET cần dữ liệu tạo trước (Complaints, PrivacyRequests, SecurityAnswers...).
- Kiểm chứng hàng loạt không bao giờ gửi GET có dạng hành động (delete, reset, change, cancel, checkout, logout...).
