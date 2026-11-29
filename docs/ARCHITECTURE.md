# Kiến trúc & bản đồ module

```
ScopeWeaver (scope, T-05) ──► mythcrawl scan  ◄── ARTEX skill (T-06)
                                  │
             mỗi role: BrowserContext riêng (cookie/phiên riêng, service worker bị chặn)
                                  │
             context.route  ─►  scope guard ─► ghi đè TAG ─► an toàn ghi (Virtual 200)
                                  │
                        upstream_proxy (Burp) ──► target
                                  │
   capture records ─► normalizer ─► reconciler ─► coverage + tag audit ─► Excel / JSON
```

## Chế độ chính: ScopeWeaver làm não (D-006)

```
ScopeWeaver (planner/worker + LLM + skill crawl-api-roles + rule duyệt)
   │ MCP /mcp (Bearer)                    │ MCP qua burp-bridge (Host → 127.0.0.1)
   ▼                                      ▼
mythcrawl serve ── CrawlSession ──► trình duyệt mỗi role ──► cổng role (mitmproxy: tag + phiên + scope) ──► Burp ──► target
                    └─ hàng chờ request ghi ── send_held_request (người duyệt) ─┘
```

| Module | Trách nhiệm |
|---|---|
| `mythcrawl/serve/mcp_server.py` | 16 tool MCP, xác thực Bearer, `/health` |
| `mythcrawl/serve/session.py` | `CrawlSession`: trình duyệt + đăng nhập từng role, sweep, snapshot/click/fill, http_request, hàng chờ, report |
| `mythcrawl/serve/egress.py`, `mitm_addon.py`, `egress_runner.py` | Cổng theo role (mitmproxy): ghi đè tag/phiên, chặn scope, nhật ký |
| `mythcrawl/serve/burp_bridge.py` | Cầu nối Burp MCP cho container |
| `mythcrawl/serve/sw_bootstrap.py` | Cài đặt ScopeWeaver qua API (MCP, rule, skill, global_proxy) |
| `mythcrawl/serve/doctor.py` | Kiểm tra kết nối từng chặng |
| `mythcrawl/serve/skills/crawl-api-roles/SKILL.md` | Quy trình cho agent |
| `deploy/` | docker-compose trọn gói |

## Module lõi

| Module | Trách nhiệm | Task liên quan |
|---|---|---|
| `mythcrawl/config.py` | Cấu hình (hợp đồng chung — chỉ thêm field) | mọi task |
| `mythcrawl/models.py` | Mô hình dữ liệu (hợp đồng chung — chỉ thêm field) | mọi task |
| `mythcrawl/browser/driver.py` | Trình duyệt, context theo role, đăng nhập, proxy | T-01, T-09 |
| `mythcrawl/network/capture.py` | Route guard: scope, **gắn tag**, Virtual 200, ghi request | T-01, T-03, T-08 |
| `mythcrawl/network/static_js.py` | Bản đồ tĩnh: API trong JS, OpenAPI, route router, ứng viên gọi thử | T-02, T-04, T-12 |
| `mythcrawl/network/safety.py` | Phân loại nút nguy hiểm | — |
| `mythcrawl/engine/traversal.py` | DFS theo state + **vòng lặp độ phủ** | T-02, T-12 |
| `mythcrawl/engine/state_manager.py` | Định danh state, khôi phục state | — |
| `mythcrawl/analysis/normalizer.py` | Chuẩn hóa API (`{id}`, GraphQL op) | — |
| `mythcrawl/analysis/reconciler.py` | Gộp nhiều role, ma trận role, BFLA/BOLA | — |
| `mythcrawl/analysis/coverage.py` | Độ phủ theo role + lý do chưa phủ | T-02 |
| `mythcrawl/analysis/tag_audit.py` | Kiểm tra tag (thiếu / sai / lẫn phiên) | T-01, T-11 |
| `mythcrawl/output/excel_builder.py` | Excel 8 sheet (sheet mới thêm vào cuối) | T-03 |
| `mythcrawl/weaver/`, `weaver_gateway/` | ScopeWeaver + LLM gateway tùy chọn | T-05, T-10 |
| `mythcrawl/lab/` | App lab nhiều role + demo; mở rộng khi cần màn hình test mới | mọi task |

Excel: `APIs`, `Role matrix`, `BFLA candidates`, `UI map`, `Raw requests` (thêm cột Applied Tags, Round), `Accounts`,
`Coverage`, `Tag audit`.
