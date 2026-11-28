# MythCrawl CLI (`CRawler_scoperWeaver`)

Công cụ dòng lệnh (CLI) **Deterministic-First Hybrid Multi-Role Web API Crawler** (Python + Playwright async), tách lõi dò giao diện từ `crawler-agent.js`, chuẩn hóa đường dẫn UI 3 lớp theo đúng tên hiển thị trên giao diện người dùng cho file Excel đầu ra (`STT | Method | Path | Name`), và tích hợp **Central ScopeWeaver + Thin AI Gateway**.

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

### 3. Cài nhanh trên bất kỳ máy chủ / laptop nào bằng 1 dòng lệnh
```bash
pip install "git+https://github.com/hau2212/CRawler_scoperWeaver.git"
playwright install chromium
```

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

## Đầu ra Excel (`mythcrawl_report.xlsx` — 6 Sheets)
1. **`APIs`**: 4 cột cốt lõi đứng đầu **`STT | Method | Path | Name (/ > Trang chủ > ... > button "A")`** kèm `Page URL`, `Form Data`, `Trigger`, `Role Status Summary` và link ảnh nút bấm (khi bật `--screenshots`).
2. **`Role matrix`**: Đối soát 3 trạng thái `reached` / `reached_but_denied` / `not_reached` cho từng cặp `(API, Role)`.
3. **`BFLA candidates`**: Lọc sẵn ứng viên phân quyền dọc (`BFLA`) và cô lập đối tượng ngang (`BOLA`).
4. **`UI map`**: Bản đồ đầy đủ `Role -> State -> UI Action Trail -> API`.
5. **`Raw requests`**: Toàn bộ request gốc kèm `Request ID` tra ngược.
6. **`Accounts`**: Tóm tắt độ phủ, số state, tỷ lệ restore và lý do dừng của từng role.
