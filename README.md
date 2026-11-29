# MythCrawl CLI (`CRawler_scoperWeaver`)

Công cụ dòng lệnh (CLI) **Deterministic-First Hybrid Multi-Role Web API Crawler** (Python + Playwright async), tách lõi dò giao diện từ `crawler-agent.js`, chuẩn hóa đường dẫn UI 3 lớp theo đúng tên hiển thị trên giao diện người dùng cho file Excel đầu ra (`STT | Method | Path | Name`), và tích hợp **Central ScopeWeaver + Thin AI Gateway**.

---

## Làm việc nhóm (nhiều người, mỗi người một Claude)
Đọc **`CLAUDE.md`** trước tiên (Claude Code tự đọc file này). Bảng việc: `docs/tasks/`, kế hoạch: `docs/PLAN.md`,
quyết định: `docs/DECISIONS.md`, bản đồ module: `docs/ARCHITECTURE.md`.

## Bắt đầu nhanh
**Hướng dẫn đầy đủ:** [`docs/HUONG_DAN.md`](docs/HUONG_DAN.md), hoặc gõ `mythcrawl guide` ngay trong terminal.

```bash
mythcrawl                             # menu interactive: tạo/sửa config, chạy, đăng nhập thủ công, demo, hướng dẫn
```

### Cấu hình từng bước
```bash
mythcrawl init                        # hỏi lần lượt: domain → role/tài khoản → tag → Burp → độ phủ → Weaver (AI) → ngân sách
mythcrawl init --from config.yaml     # mở file có sẵn để sửa
mythcrawl scan -c config.yaml         # chạy lại từ file (mật khẩu đọc từ biến môi trường MC_PASS_<ROLE>)
```
Wizard và file YAML là hai cách nhìn của cùng một cấu hình: wizard ghi ra file, file chỉnh tay được, mở lại bằng `--from`.
Trong wizard có thể thử đăng nhập từng tài khoản và kiểm tra kết nối Burp / Weaver ngay.

### Đăng nhập SSO / MFA: bỏ qua bước đăng nhập
Mỗi role chọn một cách xác thực trong wizard:
- `matkhau`: tool tự điền form;
- `token`: dán `Authorization: Bearer <JWT>`, cookie phiên hoặc token localStorage, và tool crawl luôn;
- `thucong`: `mythcrawl login -c config.yaml --role admin` mở trình duyệt để bạn tự đăng nhập, tool lưu phiên lại;
- `khong`: không đăng nhập.

Khai `session_check_url` (ví dụ `/api/me`) để tool dừng role và báo rõ khi token sai hoặc hết hạn.

### Quy trình 2 pha: thuật toán trước, Weaver (AI) sau
1. **Thuật toán** crawl toàn bộ (không gọi LLM): click, điền form tự sinh, vòng lặp độ phủ.
   Những chỗ nó không xử lý được sẽ được **đánh dấu**: form điền xong không sinh request (không qua validate),
   nút chưa rõ nghĩa bị bỏ qua.
2. **Weaver (AI)** chỉ quay lại đúng những chỗ đã đánh dấu (ngân sách riêng `weaver.phase_time_seconds`).
   Excel cột `Found by` cho biết API do thuật toán hay Weaver tìm ra; sheet Coverage có số API mới nhờ AI.

Chưa có LLM key? Chạy gateway giả lập (luật đơn giản, không phải AI) để demo pha 2:
```bash
mythcrawl weaver-mock --port 8088     # rồi đặt weaver.server_url = http://127.0.0.1:8088
```
Với LLM thật: chạy `weaver_gateway/app.py` (xem `docker-compose.example.yml`) và trỏ `weaver.server_url` vào đó.

## Demo nhanh (app lab có sẵn, 2 role)
```bash
pip install -e ".[dev]" && playwright install chromium
mythcrawl demo                                   # thuật toán + Weaver mock, tag audit, độ phủ, Excel
mythcrawl demo --weaver off                      # chỉ thuật toán
mythcrawl demo --burp http://127.0.0.1:8080 --headed
```

## Gắn tag & Burp
Mọi request trong scope được crawler (không phải AI) ghi đè header `X-Role-Tag`, `X-Account-Tag` + `tagging.static_headers`
+ `roles[].tag_headers`, rồi đi qua `upstream_proxy` (Burp) — hoặc `roles[].proxy` nếu mỗi tài khoản một cổng.
Sheet **Tag audit** đếm request thiếu tag / sai tag / lẫn phiên đăng nhập giữa role: cả ba phải bằng 0.
```bash
mythcrawl scan -c config.yaml --no-llm --burp http://127.0.0.1:8080
```

## Độ phủ
Mỗi role chạy nhiều vòng: vòng 1 crawl từ URL bắt đầu; các vòng sau mở route tìm thấy trong JS (router, hash link)
và (tùy chọn `--probe-ghosts`) gọi thử GET chỉ có trong bản đồ JS/OpenAPI. Dừng khi không còn API mới.
Sheet **Coverage**: % bản đồ đã phủ, thống kê từng vòng, mọi API/route chưa phủ kèm lý do.

---

## Kiến trúc 2 tầng
1. **Local / Edge CLI (`mythcrawl`)**: Chạy tại máy người dùng, mạng nội bộ hoặc GitHub Actions; cầm lái vòng lặp quét tất định theo thứ tự quyền từ cao xuống thấp (`R0 Admin -> R1..Rn`), hoạt động độc lập 100% với `--no-llm`.
2. **Central Control Plane (`ScopeWeaver` + `weaver_gateway/app.py`)**: Đặt tập trung trên 1 server chung để quản lý API Key LLM gốc, Shared Cache và Web GUI; máy CLI chỉ cần gắn `server_url` + `api_key` qua `mythcrawl auth`.

---

## Thao tác hoàn toàn trên GitHub (Không phụ thuộc Local PC)

### 1. Bấm chạy quét & tải file Excel ngay trên Web GitHub (`GitHub Actions`)
1. Vào **Settings → Secrets and variables → Actions** trên repo này để thêm (tùy chọn):
   * `MYTHCRAWL_CONFIG_YAML`: Nội dung file `config.yaml` đa role (tài khoản Admin/User) khi muốn quét có đăng nhập.
   * `WEAVER_SERVER_URL` & `WEAVER_API_KEY`: Địa chỉ và khóa API của Server ScopeWeaver / Thin AI Gateway tập trung.
2. Vào tab **Actions → Run MythCrawl Scan (Excel & ScopeWeaver Sync) → Run workflow**.
3. Sau khi chạy xong, tải file **`mythcrawl_report.xlsx`** (kèm `master_catalog.json`, `role_matrix.json`, `authz_candidates.json` và ảnh nút bấm) ngay tại mục **Artifacts**.

### 2. Chỉnh sửa code & chạy trực tiếp trên trình duyệt (`GitHub Codespaces`)
Bấm **Code → Codespaces → Create codespace on main**: môi trường Linux đã tự động cài sẵn Python 3.12, `mythcrawl` và Playwright Chromium qua `.devcontainer/devcontainer.json`.

### 3. Cài trên máy cá nhân (khuyên dùng pipx)
```bash
pipx install "git+https://github.com/hau2212/CRawler_scoperWeaver.git"
mythcrawl setup                      # tải Chromium vào môi trường của tool (không cần lệnh playwright)
pipx inject mythcrawl fastapi uvicorn   # tùy chọn: để chạy Weaver gateway thật bằng `mythcrawl weaver-serve`
mythcrawl demo                       # chạy thử trên app lab có sẵn
```
Chi tiết từng bước: [`docs/HUONG_DAN.md`](docs/HUONG_DAN.md) hoặc `mythcrawl guide`.

---

## Lệnh CLI chính
```bash
# Quét nhanh 1 trang bất kỳ chỉ bằng 1 dòng (KHÔNG cần tạo file YAML!)
mythcrawl scan -u https://demo.owasp-juice.shop --no-llm --headed --screenshots

# Quét nhanh 1 trang có sẵn Token / Cookie đăng nhập
mythcrawl scan -u https://app.example.com -H "Authorization: Bearer <TOKEN>" --no-llm

# Quét đa role (Admin -> User) bằng file config.yaml
mythcrawl scan -c config.yaml --no-llm --screenshots

# Kiểm tra cấu hình và thứ tự Role (Phase A0 gate)
mythcrawl scan --config config.example.yaml --dry-run

# Kết nối với Server ScopeWeaver / Thin AI Gateway tập trung (lưu 1 lần)
mythcrawl auth --server-url https://weaver.internal:8088 --api-key sw_team_member_01
mythcrawl scan -u https://app.example.com --sync

# Dump nhanh danh sách nút bấm theo thứ tự trực quan cho 1 URL (Phase A2 gate)
mythcrawl inspect-dom --url http://127.0.0.1:3000
```

## Đầu ra Excel (`mythcrawl_report.xlsx` — 8 Sheets)
1. **`APIs`**: 4 cột cốt lõi đứng đầu **`STT | Method | Path | Name (/ > Trang chủ > ... > button "A")`** kèm `Page URL`, `Form Data`, `Trigger`, `Role Status Summary` và link ảnh nút bấm (khi bật `--screenshots`).
2. **`Role matrix`**: Đối soát 3 trạng thái `reached` / `reached_but_denied` / `not_reached` cho từng cặp `(API, Role)`.
3. **`BFLA candidates`**: Lọc sẵn ứng viên phân quyền dọc (`BFLA`) và cô lập đối tượng ngang (`BOLA`).
4. **`UI map`**: Bản đồ đầy đủ `Role -> State -> UI Action Trail -> API`.
5. **`Raw requests`**: Toàn bộ request gốc kèm `Request ID` tra ngược.
6. **`Accounts`**: Tóm tắt độ phủ, số state, tỷ lệ restore và lý do dừng của từng role.
7. **`Coverage`**: Độ phủ bản đồ theo role, từng vòng crawl, danh sách chưa phủ + lý do.
8. **`Tag audit`**: PASS/FAIL, số request thiếu tag / sai tag / lẫn phiên, chi tiết từng lỗi.
