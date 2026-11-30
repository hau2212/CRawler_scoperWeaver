---
status: review
owner: hau2212
branch: claude/zealous-feynman-pb9401
depends_on: []
touches: [mythcrawl/static/, mythcrawl/engine/finalize.py]
---
# T-24 — Tầng 0: bản đồ API tĩnh trong vài giây
Tải bundle JS + source map (`//# sourceMappingURL`) → phân tích AST (esprima/tree-sitter, kiểu jsluice) lấy URL,
`fetch`/XHR/axios kèm method; dò `/swagger.json`, `/openapi.json`, `/v3/api-docs`, `/api-docs`, `/graphql`
(introspection) qua cổng role; tùy chọn chạy katana (`-headless -xhr-extraction -jsluice -proxy <cổng role>`).
Mọi request đi qua cổng role (tag do hạ tầng gắn).

## Nhật ký
- Đã làm: `mythcrawl/network/js_calls.py` — đọc lời gọi API (method thật) trong bundle đã nén, nối biến tới phép gán
  gần nhất (kể cả template literal), lỗ hổng biến → `{id}`; tích hợp vào `StaticJsScanner` (bỏ GET đoán khi lời gọi
  nói method khác), source map (`sourceMappingURL`, cả data URI; bỏ `node_modules`), thêm 6 đường dẫn OpenAPI +
  `basePath`. Test `tests/test_js_calls.py`. Juice Shop: 89/129 API từ riêng bundle, 0,1 s.
- Chưa làm: GraphQL introspection (là POST — cần quyết định chính sách), katana tùy chọn, AST thật (tree-sitter) nếu
  gặp bundle mà bộ quét nhẹ không đọc được.
