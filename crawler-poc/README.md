# crawler-poc: Crawl Console cho ARTEX (managed crawl)

Thư mục này chứa phần chạy **trên máy của người vận hành** (Windows hoặc Linux),
**bên ngoài** container Artex, để Artex có thể crawl một lab web theo từng tài
khoản/role và gắn nhãn mọi request:

| Thành phần | Vai trò |
|---|---|
| `console/` | Web UI cục bộ (`python -m console`): bật proxy gắn nhãn, đăng ký session vào Artex, tải manifest, theo dõi traffic |
| `proxy/tag_proxy_v4.py` | Addon mitmproxy: chỉ cho đi tới đúng target lab, gắn `X-Account-Tag`/`X-Role-Tag`, áp chính sách ghi, trả "danh tính" cho Artex kiểm tra |
| `manager/` | Công cụ cũ (dòng lệnh) của V6.2: `proxy_manager.py`, `register_sessions.py`, `sync_sessions_docker.sh`. Console thay thế chúng; giữ lại để tham khảo |
| `runtime/` | Do console tạo (gitignore): cấu hình batch, log từng proxy |

## 1. Vì sao cần console, vì sao nó chạy ngoài container

Luồng một request khi crawl:

```
playwright-cli (trong Artex, của agent)
   │  ARTEX_CRAWL_PROXY = http://host.docker.internal:<8081–8180>
   ▼
tag_proxy_v4.py (máy người vận hành)   ← kiểm tra scope + chính sách ghi, gắn X-Account-Tag/X-Role-Tag
   │  upstream
   ▼
Artex recording proxy 127.0.0.1:8788    ← ghi traffic, gom endpoint theo account/role
   ▼
Lab (http://host.docker.internal:5000 hoặc 5100–5199)
```

**Ranh giới tin cậy (trust boundary).** Nhãn account/role và chính sách ghi phải
do *người* quyết định, không phải do agent. Nếu proxy hay file session nằm trong
container thì một agent (LLM) có thể tự tạo session, đổi nhãn, hay bật quyền ghi.
Vì vậy:

- Proxy gắn nhãn chạy trên máy host, agent chỉ *dùng* địa chỉ của nó.
- File session được ghi vào `/app/data/crawl-sessions/` thuộc `root`, quyền `0600`
  (thư mục `0700`), **không bao giờ ghi đè**. Agent chạy bằng user không đặc quyền
  nên không đọc/sửa được.
- Artex chỉ nhận task crawl khi session có thật, proxy đang sống và trả đúng danh
  tính (`session_id`, `pid`, cổng, target…) như file đã đăng ký.

Console chỉ gộp các bước thủ công trước đây (bật proxy → đăng ký → copy manifest)
vào một giao diện; nó **không** nới lỏng ranh giới trên.

Console tự bảo vệ: chỉ nghe `127.0.0.1`, mọi API cần token in ra lúc khởi động,
và từ chối request có `Host` khác `127.0.0.1`/`localhost` (container có thể gọi
về host qua `host.docker.internal`, nên điều này chặn agent gọi console).

## 2. Cài đặt

Cần Python 3.10+ và Artex đang chạy (Docker hoặc trực tiếp).

**Windows (PowerShell):**

```powershell
cd <repo>\crawler-poc
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / WSL:**

```bash
cd <repo>/crawler-poc
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

> Trên Windows có thể chạy console thẳng trên Windows (khuyên dùng) — không cần
> WSL. Nếu chạy trong WSL với Docker Desktop, bật `networkingMode=mirrored` trong
> `%UserProfile%\.wslconfig` để cổng 8081–8180 của WSL thấy được từ container.

## 3. Chạy console

```bash
python -m console                      # Artex trong Docker (mặc định)
```

Terminal in ra đường link dạng `http://127.0.0.1:8790/#token=...`. Mở đúng link
đó (token nằm sau `#`, không gửi lên mạng). Ctrl+C dừng console **và** mọi proxy
nó đã bật.

Tuỳ chọn:

| Cờ | Mặc định | Ý nghĩa |
|---|---|---|
| `--port` | `8790` | cổng giao diện (chỉ 127.0.0.1) |
| `--upstream` | `http://127.0.0.1:8788` | recording proxy của Artex |
| `--service` | `artex` | tên service docker compose của Artex |
| `--artex-data DIR` | — | ghi session thẳng vào thư mục data của Artex thay vì qua Docker |

### Chế độ ghi session

- **Docker (mặc định)** — Artex chạy bằng `docker compose` (Docker Desktop trên
  Windows, hoặc Docker trên Linux). Console tìm container theo nhãn
  `com.docker.compose.service=artex` và ghi file qua `docker exec` với owner
  `root`, quyền `0600`. Không cần quyền admin trên host.
- **`--artex-data DIR`** — Artex chạy trực tiếp trên Linux (setup V6.2 gốc) hoặc
  `data/` được bind-mount. Console ghi vào `DIR/crawl-sessions/` nên phải chạy
  bằng **root** (`sudo .venv/bin/python -m console --artex-data /opt/artex/data`)
  để file thuộc root đúng như Artex yêu cầu.

## 4. Hai bước trong console

**Bước 1 — Tạo batch (bật proxy).** Nhập:

- *Project ID*: định danh chiến dịch (chữ, số, `-`, `_`). Trở thành `RUN_ID` của skill.
- *Target*: `http://host.docker.internal:5000` hoặc cổng `5100–5199` (chính sách
  V6.2 của Artex chỉ cho lab HTTP cục bộ).
- *Tài khoản*: 1–2 cặp `account_tag` / `role_tag` (giới hạn của form API Crawling).
  `account_tag` nên đúng là username đăng nhập. **Nhập role cao nhất trước**: thứ
  tự trong batch là thứ tự trong manifest, tài khoản đầu tiên thành `ROLE_RANK: 0`
  (role tham chiếu), tài khoản sau được so với nó để ra `hidden_by_role.json`.
- *Chính sách ghi*:
  - `read_only` (mặc định): chỉ GET, cộng POST tới các đường dẫn trong danh sách
    cho phép (mặc định `/login`, `/logout`). **Thêm đường dẫn đăng nhập thật của
    app**, ví dụ Juice Shop là `/rest/user/login`; nếu không, đăng nhập bị proxy trả
    `403 Operation not allowed`. Có thể dùng tiền tố với `*`, ví dụ `/socket.io/*`.
  - `lab_full`: cho mọi method. Chỉ dùng cho lab có thể reset — đây là chế độ để
    skill `api-recon` bắt được API ghi (POST/PUT/PATCH/DELETE).

Console cấp cổng trống trong 8081–8180 (không tái dùng cổng của batch cũ), bật
mỗi tài khoản một `mitmdump`, rồi kiểm tra danh tính từng proxy.

**Bước 2 — Đăng ký với Artex.** Console đọc lại danh tính từng proxy, so với
batch, rồi ghi file session vào Artex. Sau đó nút **Tải manifest** cho file
`sessions-<batch>.json` — đưa file này vào form *API Crawling* trên web Artex.

Theo dõi: mỗi session hiển thị số request đã gắn nhãn / bị từ chối (`DENIED`) /
bị chặn ngoài scope, danh sách endpoint, trạng thái trong Artex (đã đăng ký, đã
giữ chỗ, task nào đang dùng).

Proxy chết hoặc console bị tắt → session không dùng lại được (pid đổi). Tạo batch mới.

## 5. Tạo task trên Artex

1. Web Artex → **Tasks → New → API Crawling** → chọn manifest vừa tải.
2. Nhập mật khẩu từng tài khoản (lưu thành credential của task, không nằm trong mô tả).
3. Tick xác nhận scope → Tạo. Mỗi tài khoản thành một task
   `V6-CRAWL-<account>-<role>`; mô tả task bắt đầu bằng
   `[ARTEX-MANAGED-CRAWL:<session>]` và chứa khối cấu hình cho skill `api-recon`
   (`TARGET_URL`, `SCOPE`, `ROLE`, `ROLE_RANK`, `ACCOUNT`, `RUN_ID`, `WRITE_POLICY`).
4. Worker của task nhận `ARTEX_CRAWL_PROXY` và `ARTEX_CRAWL_SESSION`; skill
   `api-recon` tự chuyển sang *managed crawl mode* (xem `skills/api-recon/SKILL.md` §1.1).
   Kết quả ở `$HOME/crawl/<RUN_ID>/<ROLE>/` của executor trong container.

Nên chạy role cao nhất trước (rank 0), rồi role thấp hơn, và để số worker = 1.

## 6. Sự cố thường gặp

| Hiện tượng | Nguyên nhân / cách xử lý |
|---|---|
| `mitmdump cổng … thoát ngay` | Chưa `pip install -r requirements.txt` trong venv đang dùng; xem log trong `runtime/batches/<id>/` |
| `Không tìm thấy Docker đang chạy` | Bật Docker Desktop; trong WSL cần Docker Desktop WSL integration |
| `Container Artex chưa chạy` | `docker compose up -d` (Windows: xem phần Docker trong README gốc, `docker-compose.windows.yml`) |
| Task tạo xong nhưng không chạy | Artex từ chối admission: proxy đã dừng, session chưa đăng ký, hoặc pid không khớp. Xem `docker compose logs artex | grep crawl` |
| Đăng nhập báo 403 | Đường dẫn login chưa có trong danh sách POST được phép (`read_only`) |
| Container không tới được proxy | Windows + WSL: thiếu `networkingMode=mirrored`; firewall chặn cổng 8081–8180 |
