---
status: todo
owner:
branch:
depends_on: []
touches: [mythcrawl/static/, mythcrawl/engine/finalize.py]
---
# T-24 — Tầng 0: bản đồ API tĩnh trong vài giây
Tải bundle JS + source map (`//# sourceMappingURL`) → phân tích AST (esprima/tree-sitter, kiểu jsluice) lấy URL,
`fetch`/XHR/axios kèm method; dò `/swagger.json`, `/openapi.json`, `/v3/api-docs`, `/api-docs`, `/graphql`
(introspection) qua cổng role; tùy chọn chạy katana (`-headless -xhr-extraction -jsluice -proxy <cổng role>`).
Mọi request đi qua cổng role (tag do hạ tầng gắn).

## Nhật ký
