---
status: todo
owner:
branch:
depends_on: [T-25]
touches: [mythcrawl/recipes/, mythcrawl/serve/mcp_server.py, mythcrawl/serve/skills/]
---
# T-26 — Tầng 3: AI viết recipe, lưu và chạy lại không cần LLM
Tool `run_recipe(role, steps)`: DSL JSON (navigate/click/fill/select/wait/expect/eval_js-trong-trang). Recipe chạy
thành công (mở ra API mới) được lưu theo target; lần sau `auto_crawl` tự replay, và replay cho role khác (đo
reached/denied). Không cho Python tùy ý (xem PROPOSAL-V2 mục 4). Cập nhật skill + test trên lab (form voucher).

## Nhật ký
