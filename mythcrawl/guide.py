"""In-terminal user guide (`mythcrawl guide`) and the interactive main menu (`mythcrawl` with no arguments)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt

console = Console()

GUIDE_SECTIONS: List[Tuple[str, str]] = [
    ("Tổng quan", """
**MythCrawl** tự crawl toàn bộ API của một web app theo từng role/tài khoản, phục vụ pre-assessment.

- **Bạn cung cấp:** URL ứng dụng, danh sách role kèm cách đăng nhập của từng role (mật khẩu, token/cookie, hoặc tự
  đăng nhập), các tag cần gắn, và tùy chọn Burp, Weaver (AI).
- **Tool trả về:** `output/mythcrawl_report.xlsx` gồm danh sách API kèm request mẫu có tag, role nào gọi được API nào,
  độ phủ, và báo cáo kiểm tra tag.

Mỗi lần chạy, với **từng role** (theo thứ tự quyền cao → thấp):

1. Mở một trình duyệt riêng (cookie và phiên riêng, không lẫn giữa các role), rồi đăng nhập theo cách đã chọn.
2. **Pha 1 (thuật toán, không AI):** bấm menu, tab, nút; điền form; phân trang; tìm kiếm; mở các route tìm thấy trong
   code JS. Lặp lại nhiều vòng tới khi không còn API mới.
3. **Pha 2 (Weaver AI):** chỉ quay lại những chỗ pha 1 không làm được, ví dụ form không qua validate hoặc nút chưa rõ nghĩa.
4. Mọi request trong scope đều được crawler gắn tag (`X-Role-Tag`, `X-Account-Tag` + header bạn khai), rồi đi qua
   Burp nếu có. AI không tham gia gắn tag.
"""),
    ("Cài đặt bằng pipx", """
**Yêu cầu:** Python 3.11 trở lên và pipx.
- Linux/macOS: `python3 -m pip install --user pipx && python3 -m pipx ensurepath`
- Windows: `py -m pip install --user pipx` rồi `py -m pipx ensurepath`

Sau đó **mở terminal mới** để PATH có hiệu lực.

**1. Cài tool**
```bash
pipx install "git+https://github.com/hau2212/CRawler_scoperWeaver.git"
```
Nếu code mới chưa merge vào `main`, cài từ nhánh: thêm `@<tên-nhánh>` vào cuối URL, ví dụ
`pipx install "git+https://github.com/hau2212/CRawler_scoperWeaver.git@claude/zealous-feynman-pb9401"`.

**2. Cài trình duyệt cho tool.** Với pipx, lệnh `playwright` không có trên PATH, nên dùng lệnh của tool:
```bash
mythcrawl setup            # tải Chromium vào đúng môi trường của mythcrawl, rồi thử mở
mythcrawl setup --check    # chỉ kiểm tra
```
- Linux thiếu thư viện hệ thống: `mythcrawl setup --with-deps` (cần sudo).
- Nếu máy đã có Chrome hoặc Edge, tool tự dùng được khi không tải được Chromium.

**3. (Tùy chọn) Gói để chạy Weaver gateway thật trên máy này**
```bash
pipx inject mythcrawl fastapi uvicorn
```

**Cập nhật, cài lại, gỡ**
```bash
pipx reinstall mythcrawl                         # lấy code mới nhất theo URL đã cài
pipx install --force "git+https://github.com/hau2212/CRawler_scoperWeaver.git@<nhánh>"         # đổi sang nhánh khác
pipx uninstall mythcrawl
```
Sau khi cài lại, các gói đã inject có thể mất: chạy lại `pipx inject mythcrawl fastapi uvicorn`.

**Thử ngay:** `mythcrawl demo` chạy trọn quy trình trên app lab có sẵn, không cần target thật.
"""),
    ("Bộ Docker: ScopeWeaver làm não", """
Cách chạy chính: **ScopeWeaver (agent + LLM) ra quyết định**, **MythCrawl làm tay chân** qua MCP. Traffic đi qua
**cổng riêng của từng role** (gắn tag + phiên) → **Burp** (Logger++ → Elastic) → target.

```
ScopeWeaver :8787 ──MCP──► mythcrawl:8765 (trình duyệt từng role, crawl, hàng chờ request ghi)
     │                         └─ cổng role 8081, 8082… (mitmproxy: ghi đè tag + phiên, chặn ngoài scope)
     └──MCP──► burp-bridge:9877 ──► Burp MCP trên máy host (đọc lịch sử, tạo tab Repeater)
mọi request ──► Burp :8080 trên máy host ── Logger++ ──► Elastic ──► target
```

**Cài bằng script (khuyên dùng)** — menu, chọn **1** là tự làm hết (kiểm tra/cài Docker, tải code, tạo `.env` với
mật khẩu ngẫu nhiên, tạo config, build, chạy, đợi bootstrap, kiểm tra), chọn **2** để kiểm tra & chẩn đoán lỗi:
- Windows, máy mới: mở PowerShell, dán 2 dòng
  `iwr https://raw.githubusercontent.com/hau2212/CRawler_scoperWeaver/claude/zealous-feynman-pb9401/deploy/install.ps1 -OutFile $env:TEMP\\mc-install.ps1`
  rồi `powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\\mc-install.ps1`
- Windows, đã có repo: bấm đúp `deploy\\install.cmd`
- Linux/macOS: `bash deploy/install.sh` (máy mới: tải `deploy/install.sh` bằng curl rồi `bash install.sh`)
- Chạy thẳng một mục: `install.cmd 2` / `bash install.sh 2`

Menu: 1 cài đầy đủ · 2 kiểm tra (cổng Burp trên máy, `doctor`, `sw-status`, `check-login`) · 3 cập nhật ·
4 khởi động lại · 5 bắt đầu crawl (`sw-crawl`: tạo hội thoại với agent trong ScopeWeaver) · 6 mở giao diện · 7 log ·
8 việc phải làm tay · 9 dừng · 10 xóa sạch dữ liệu. Chạy lại mục 1 an toàn: bước đã xong được bỏ qua, `.env` và
config có sẵn được giữ. Script không tự làm được phần Burp (listener, Intercept off, MCP, Logger++, extension chặn
request) và thêm API key LLM trong ScopeWeaver — mục 8 hướng dẫn từng bước. Cài lại trên máy đã có dữ liệu cũ: script
phát hiện volume cũ (mật khẩu cũ không khớp `.env` mới) và hỏi xóa, hoặc bạn chép lại `.env` cũ.

**Cài tay trên máy mới** (chỉ cần Docker + Burp đang chạy):
1. Lấy thư mục `deploy/` của repo (clone repo hoặc tải 4 file: `docker-compose.yml`, `.env.example`,
   `config/config.example.yaml`).
2. `cp .env.example .env` → điền `POSTGRES_PASSWORD`, `SCOPEWEAVER_ADMIN_PASSWORD`, `MYTHCRAWL_MCP_TOKEN`, và **2 link
   Burp**: `BURP_PROXY` (proxy listener) + `BURP_MCP_URL` (Burp MCP). Điền mật khẩu tài khoản `MC_PASS_...`.
3. `cp config/config.example.yaml config/config.yaml` → điền target, role, tài khoản (mật khẩu dạng `${MC_PASS_ADMIN}`).
4. Lần đầu: `docker compose build mythcrawl` (build image MythCrawl tại máy, ~5–10 phút). Hoặc dùng image có sẵn:
   đặt `MYTHCRAWL_IMAGE=ghcr.io/hau2212/mythcrawl:<tag>` trong `.env` (tag `latest` chỉ có sau khi merge vào main;
   gói GHCR mặc định private → bật public trong Package settings hoặc `docker login ghcr.io`).
5. `docker compose up -d` → service `bootstrap` tự: tạo admin ScopeWeaver, khai MCP `mythcrawl` + `burp`, tạo rule
   **duyệt request ghi** + rule **chặn Burp MCP gửi request**, trỏ proxy MITM của ScopeWeaver sang Burp, nạp skill
   `crawl-api-roles` và bật nó cho agent Penetration testing, Worker và Auto. Xem kết quả: `docker compose logs bootstrap`.
6. Mở `http://localhost:8787` → **LLM**: thêm GLM (hoặc model khác) và bật.
7. Tạo task / chat: *"Dùng skill crawl-api-roles, crawl toàn bộ API của <target> cho mọi role"*.
8. Khi agent muốn gửi thật một request ghi, ScopeWeaver hiện thẻ **chờ duyệt** → bạn duyệt / từ chối.
9. Kết quả: Excel trong `deploy/output/run-*/`, Burp HTTP history, Elastic (qua Logger++).

**Sửa target / scope / role bằng giao diện:** mở **http://localhost:8765/ui** (mật khẩu = `SCOPEWEAVER_ADMIN_PASSWORD`).
Sửa mục tiêu, host trong scope, thêm/xóa/đổi thứ tự role, chọn cách đăng nhập (mật khẩu / token / cookie / không),
tag, chế độ ghi, ngân sách → **Lưu & áp dụng** (có hiệu lực ngay, không cần khởi động lại; rule chặn curl trong
ScopeWeaver tự cập nhật theo target mới) → **Thử đăng nhập các role** (chạy đúng đường cổng role → Burp → target, báo
✓/✗ và lý do từng role). Mật khẩu/token được che, không hiển thị lại; để trống = giữ giá trị cũ. Lần đầu console tự
lấy nội dung từ `config/config.yaml`; sau đó cấu hình được lưu trong `output/console/` (bí mật ở `secrets.json`).
Tải báo cáo Excel ở mục "Kết quả gần đây".

**Kiểm tra kết nối:** `docker compose exec mythcrawl mythcrawl doctor` (Burp proxy, Burp MCP, ScopeWeaver, MCP).

**Cài đặt Burp (một lần):** Proxy listener nhận kết nối từ Docker (`host.docker.internal`; nếu không được thì bind
mọi interface + chặn bằng firewall) · Intercept tắt · Burp MCP: Enabled, bật *Always allow HTTP history access* ·
Logger++: log từ Proxy, export Elastic (lọc theo header `X-Role-Tag` nếu muốn).

**Dùng ScopeWeaver đang chạy sẵn** (không chạy cái trong stack): đặt `SCOPEWEAVER_URL=http://host.docker.internal:8787`
trong `.env` rồi `docker compose up -d mythcrawl burp-bridge bootstrap`.

**Thử ngay không cần target thật:** `docker compose --profile lab up -d` rồi dùng config mẫu lab
(chép `config/config.lab.yaml` thành `config/config.yaml`; target `http://host.docker.internal:3000`).

**Cổng role cho tester:** `curl -x http://127.0.0.1:18081 https://target/api/...` (18081 = role 1, 18082 = role 2…; đổi dải bằng `ROLE_PORTS_HOST`) → request đi ra với đúng tag + phiên
của role 1 (8082 = role 2...), qua Burp.
"""),
    ("Quy trình làm việc khuyên dùng", """
1. Tạo một thư mục làm việc cho mỗi dự án, ví dụ `mkdir pa-acme && cd pa-acme`. Mọi đường dẫn (`config.yaml`,
   `output/`) đều tính từ thư mục bạn đang đứng.
2. (Nếu dùng) Bật Burp; bật Weaver (`mythcrawl weaver-serve ...` hoặc `mythcrawl weaver-mock`).
3. Gõ `mythcrawl` → chọn **1. Tạo cấu hình mới** → trả lời 7 bước (xem mục tiếp theo).
4. Ở cuối, wizard cho thử đăng nhập từng role. Chỉ chạy crawl khi mọi role đều hiện ✓.
5. Chạy crawl, rồi mở `output/mythcrawl_report.xlsx`. Kiểm tra sheet **Tag audit** = PASS, sau đó xem **Coverage**.
6. Lần sau: `mythcrawl scan -c config.yaml`. Đổi tài khoản hay token thì dùng `mythcrawl init --from config.yaml`.
"""),
    ("Wizard 7 bước (mythcrawl init)", """
Nhấn **Enter** để giữ giá trị mặc định ghi trong ngoặc. Bấm Ctrl+C để thoát.

**Bước 1 · Mục tiêu**
- *URL ứng dụng:* ví dụ `https://app.acme.vn`. Host này tự động thuộc scope (kèm bản `www.`).
- *Host khác thuộc scope:* các host API riêng, ví dụ `api.acme.vn, *.acme.vn`. Request tới host không thuộc scope bị
  **chặn**, không bao giờ được gửi.

**Bước 2 · Role & tài khoản.** Nhập theo thứ tự **quyền cao → thấp**, role đầu tiên là quyền cao nhất.
- *Tên role:* `admin`, `staff`, `user`… Tên này chính là giá trị của tag `X-Role-Tag`.
- *Cách xác thực:* `matkhau` / `token` / `thucong` / `khong` (chi tiết ở mục "Cách xác thực").
- *Tag riêng cho role:* ví dụ `X-Ticket: PA-12`. Bỏ trống nếu không cần.

**Bước 3 · Tag**
- Tên header ghi role và tài khoản (mặc định `X-Role-Tag`, `X-Account-Tag`).
- *Header cố định của quy trình:* ví dụ `X-Pentest-Team: red; X-Project: PA-2026`. Được gắn vào mọi request của mọi role.

**Bước 4 · Burp:** khai `http://127.0.0.1:8080` hoặc bỏ trống. Wizard thử kết nối ngay.

**Bước 5 · An toàn & độ phủ**
- *Chế độ ghi dữ liệu:* mặc định `capture_only` (xem mục "An toàn").
- *Số vòng crawl:* mặc định 4.
- *Gọi thử GET chỉ thấy trong JS:* tăng độ phủ, nhưng nên hỏi trước khi dùng với target thật.

**Bước 6 · Weaver (AI):** bật hoặc tắt, địa chỉ gateway, API key (xem mục "Weaver").

**Bước 7 · Ngân sách** cho mỗi role:
- `nhanh`: 3 phút, phù hợp chạy thử;
- `vua`: 10 phút;
- `ky`: 30 phút, cho app lớn.

Bước này cũng hỏi thư mục kết quả.

**Cuối wizard:** thử đăng nhập từng role → bảng tóm tắt → lưu `config.yaml` → hỏi chạy ngay.
Mật khẩu và token mặc định **không ghi vào file**. File chỉ chứa `${MC_PASS_ADMIN}`, `${MC_TOKEN_...}`, và tool in
ra các biến môi trường cần đặt (xem mục "File config").
"""),
    ("Cách xác thực của mỗi role", """
| Cách | Khi nào dùng | Tool làm gì |
|---|---|---|
| `matkhau` | Form đăng nhập thường | Tự điền username/mật khẩu; tự đăng nhập lại khi mất phiên |
| `token` | **SSO / MFA / captcha**, hoặc đã có JWT | Gắn header, cookie hoặc localStorage bạn dán vào; **bỏ qua bước đăng nhập** |
| `thucong` | SSO/MFA, không muốn tự lấy token | Mở trình duyệt để bạn tự đăng nhập; lưu phiên lại và dùng khi crawl |
| `khong` | Phần public | Crawl như khách |

**`matkhau`:** cần username, mật khẩu và URL trang đăng nhập.
- Selector form: chọn "No" để tool tự dò ô `email/username`, ô `password` và nút submit.
- Nếu tool không tự dò được thì khai tay, ví dụ `#email`, `#password`, `button[type=submit]`.
- *Selector chỉ có khi đã đăng nhập* (ví dụ `.user-menu`) giúp tool biết chắc là đã đăng nhập xong.

**`token`, cách lấy từ trình duyệt:**
1. Đăng nhập ứng dụng bằng Chrome, rồi nhấn F12.
2. Tab **Network**: bấm một request API, mục *Request Headers*, copy dòng `Authorization: Bearer eyJ...`.
   Có thể copy cả `Cookie: ...` nếu app dùng cookie.
3. App lưu token trong trình duyệt: tab **Application → Local Storage → <domain>**, copy key và value
   (ví dụ `access_token=eyJ...`).
4. Dán vào wizard. Nhiều mục cách nhau bằng dấu `;`. Ô nhập bị ẩn, đây là bình thường.

**`thucong`:**
```bash
mythcrawl login -c config.yaml --role admin
```
- Trình duyệt mở ra. Bạn đăng nhập (SSO, MFA…) cho tới khi vào được trang chính, quay lại terminal và bấm **Enter**.
- Phiên (cookie + localStorage) được lưu vào `output/sessions/admin_state.json` và tự dùng cho các lần crawl sau.
- Phiên hết hạn thì chạy lại lệnh này.

**API kiểm tra phiên** (khuyên khai cho `token` và `thucong`): ví dụ `/api/me`.
- Trước khi crawl, tool gọi API này. Nếu không nhận được 2xx, tool **dừng role đó** và báo token sai hoặc hết hạn,
  thay vì âm thầm crawl như khách.
- Token và phiên thủ công **không tự gia hạn**: nếu giữa chừng gặp nhiều lỗi 401, báo cáo ghi cảnh báo.

Header, cookie và token **chỉ được gắn vào host trong scope**. Chúng không bao giờ đi sang host khác và không đưa cho AI.
"""),
    ("Tag & Burp", """
**Tag:** mọi request trong scope bị **ghi đè** (không thêm chồng) các header:
- `X-Role-Tag` = tên role;
- `X-Account-Tag` = tài khoản;
- cộng thêm header cố định của quy trình và tag riêng của role.

Ngay cả khi trang web tự gửi một header cùng tên, giá trị cuối cùng vẫn là giá trị của tool.

**Cài Burp để nhận traffic**
1. Burp → *Proxy → Proxy settings*: có listener `127.0.0.1:8080`. Tắt *Intercept* để request không bị giữ lại.
2. Khai `http://127.0.0.1:8080` ở bước 4 của wizard, hoặc chạy `mythcrawl scan -c config.yaml --burp http://127.0.0.1:8080`.
3. HTTPS chạy được ngay, **không cần cài CA của Burp**, vì trình duyệt của tool bỏ qua lỗi chứng chỉ.
4. Lọc theo role trong *HTTP history*: *Filter → Search term* `X-Role-Tag: admin`.

**Có cần mỗi role một cổng không?** Thường là **không**. Mỗi role đã có trình duyệt riêng, và tag được gắn ngay
trong trình duyệt, nên mọi role dùng chung cổng 8080 vẫn đúng. Chỉ dùng cổng riêng khi quy trình của team
bắt buộc mỗi tài khoản một listener:
1. Bật thêm listener 8081, 8082… trong Burp.
2. Ở bước 4, trả lời "Có" cho câu hỏi cổng riêng, rồi khai cổng cho từng role.

Tool **không tự mở cổng**: nó gửi traffic tới cổng bạn khai.

**Kiểm tra:** sheet **Tag audit** đếm số request thiếu tag, sai tag và lẫn phiên giữa các role. Cả ba phải bằng 0 (PASS).
"""),
    ("Weaver (AI)", """
Weaver chỉ chạy ở **pha 2**, đúng những chỗ thuật toán đánh dấu.
- Tool gọi: `POST <server_url>/api/v1/fast/<chức năng>` kèm header `Authorization: Bearer <api_key>`.
- Nếu gateway lỗi, tắt hoặc thiếu key, tool tự quay về chỉ chạy thuật toán.

**A. Demo, không cần LLM key**
```bash
mythcrawl weaver-mock --port 8088
```
Đây là gateway giả lập, chỉ dùng luật đơn giản (**không phải AI**). Trong wizard, khai địa chỉ `http://127.0.0.1:8088`;
API key nhập gì cũng được.

**B. Weaver thật trên máy bạn** (đã chạy `pipx inject mythcrawl fastapi uvicorn`)
```bash
export LLM_API_KEY='sk-...'      # Windows PowerShell: $env:LLM_API_KEY='sk-...'
mythcrawl weaver-serve --api-keys team-key-1 --port 8088
```
- Đổi nhà cung cấp bằng `--llm-base-url` và `--llm-model`:
  - GLM: `--llm-base-url https://open.bigmodel.cn/api/paas/v4 --llm-model glm-4-flash`
  - Ollama tự host (không cần key): `--llm-base-url http://127.0.0.1:11434/v1 --llm-model qwen2.5`
- Trong wizard: địa chỉ `http://127.0.0.1:8088`, API key `team-key-1`.
- Yêu cầu: nhà cung cấp phải có API kiểu OpenAI (`/chat/completions`) và hỗ trợ trả JSON
  (`response_format: json_object`). Thử nhanh trước bằng `mythcrawl demo --weaver http://127.0.0.1:8088 --weaver-key team-key-1`.

**C. Một gateway dùng chung cho cả team**
- Trên server: `mythcrawl weaver-serve --host 0.0.0.0 --api-keys key-an,key-binh,key-chi`
  (hoặc dùng `weaver_gateway/docker-compose.example.yml`).
- Mỗi người dùng key riêng và lưu một lần: `mythcrawl auth --server-url http://<server>:8088 --api-key key-an`.

**Có hai loại key, đừng nhầm:**
- `--api-keys`: key để tool gọi gateway; nhập vào wizard.
- `LLM_API_KEY`: key của nhà cung cấp LLM; chỉ nằm trên máy chạy gateway.

Với target thật của khách hàng, hỏi trước khi gửi nội dung trang cho LLM bên ngoài. Nên dùng LLM tự host.
"""),
    ("Chạy & theo dõi", """
**Cách nhanh nhất (v2, không cần AI):**
```bash
mythcrawl auto -c config.yaml --no-sweep      # vài giây: bản đồ API tĩnh + kiểm chứng GET cho mọi role
mythcrawl auto -c config.yaml --minutes 5     # + sweep UI các role SONG SONG (5 phút/role, chạy cùng lúc)
mythcrawl auto -c config.yaml --burp http://127.0.0.1:8080
```
`auto` làm 3 tầng: (1) **bản đồ tĩnh** — đọc lời gọi API trong JS (`http.get/post`, `fetch`, `axios`, `$.ajax`) kèm
method thật, nối biến (`this.host + "/x"`), đọc source map, dò OpenAPI; (2) **sweep UI** mọi role cùng lúc; (3) **kiểm
chứng hàng loạt** — mỗi GET trong bản đồ và của role khác được gửi 1 lần cho từng role qua đúng cổng/phiên của role,
`{id}` điền bằng id thật lấy từ response → tới được / bị chặn (401/403) / không tồn tại. Không gửi GET có dạng hành
động (delete, reset, change, cancel, logout...). Trong ScopeWeaver, agent gọi tool `auto_crawl` một lần rồi chỉ xử lý
phần còn thiếu (`get_gaps`).

**Đo độ phủ** trên app có đáp án (crAPI, Juice Shop, app lab — xem `deploy/bench/README.md`):
```bash
mythcrawl bench-score output/auto/run-… -t deploy/bench/truth/juice-shop.txt --missing
```

**Cách cũ (một role một lần, từng bước):**
```bash
mythcrawl scan -c config.yaml                 # thuật toán + Weaver (nếu bật trong file)
mythcrawl scan -c config.yaml --no-llm        # chỉ thuật toán
mythcrawl scan -c config.yaml --burp http://127.0.0.1:8080 --headed   # qua Burp, hiện trình duyệt
mythcrawl scan -c config.yaml --probe-ghosts --rounds 6               # tăng độ phủ
mythcrawl scan -c config.yaml --dry-run       # chỉ kiểm tra file config
mythcrawl scan -u https://app.acme.vn -H "Authorization: Bearer eyJ..."   # quét nhanh 1 URL, không cần file
```
Trong khi chạy, mỗi role in ra:
- `Done states=… endpoints=…`: số màn hình đã đi và số API tìm được;
- `Coverage: rounds=… map=x/y`: số vòng đã chạy và tỷ lệ phủ bản đồ API;
- `Weaver (AI): … API mới nhờ AI=…`: kết quả pha 2.

Cuối cùng là bảng tổng kết và dòng **Tag audit: PASS/FAIL**.

- **Ctrl+C:** tool dừng role đang chạy, vẫn lưu phần kết quả đã có và xuất Excel.
- **Log chi tiết:** `output/telemetry.jsonl`. Request thô của từng role: `output/api_capture_<role>.jsonl`.
"""),
    ("File config (config.yaml)", """
Wizard ghi ra một file YAML gọn. File sửa tay được, mở lại bằng `mythcrawl init --from config.yaml`. Ví dụ:
```yaml
target_url: https://app.acme.vn
scope_hosts: [api.acme.vn]
upstream_proxy: http://127.0.0.1:8080
tagging:
  static_headers: {X-Pentest-Team: red}
roles:
- label: admin                 # role quyền cao nhất trước
  privilege_rank: 0
  login:
    login_url: https://app.acme.vn/login
    username: admin@acme.vn
    password: ${MC_PASS_ADMIN}
- label: staff                 # SSO: dùng JWT có sẵn
  privilege_rank: 1
  account_ref: staff@acme.vn
  extra_headers: {Authorization: '${MC_TOKEN_STAFF_AUTHORIZATION}'}
  session_check_url: /api/me
- label: auditor               # SSO: tự đăng nhập bằng `mythcrawl login`
  privilege_rank: 2
  manual_login: true
weaver: {enabled: true, server_url: http://127.0.0.1:8088, api_key: team-key-1}
```
**Biến môi trường** cho mật khẩu và token phải được đặt trước khi chạy:
- Linux/macOS: `export MC_PASS_ADMIN='...'`
- Windows PowerShell: `$env:MC_PASS_ADMIN='...'`

Thiếu biến nào, tool báo rõ tên biến đó. Có thể ghi thẳng giá trị vào file nếu chấp nhận rủi ro,
nhưng **không commit và không gửi** file đó cho người khác.
"""),
    ("Đọc kết quả", """
File `output/mythcrawl_report.xlsx` gồm 8 sheet:
1. **APIs**: Method, Path, Name (đường đi trên giao diện để tái hiện), Form Data, request mẫu.
   Cột **Found by** cho biết ai tìm ra: Thuật toán, Weaver (AI), hay chỉ thấy trong bản đồ JS/OpenAPI.
2. **Role matrix**: mỗi API × mỗi role, gồm `reached` (gọi được), `reached_but_denied` (gọi nhưng bị 401/403)
   và `not_reached` (giao diện role đó không dẫn tới).
3. **BFLA candidates**: ứng viên lỗi phân quyền, để kiểm chứng tiếp.
4. **UI map**: màn hình → chuỗi thao tác → API.
5. **Raw requests**: mọi request, kèm cột *Applied Tags* (tag đã gắn) và *Round* (vòng crawl).
6. **Accounts**: tóm tắt theo role (số màn hình, số thao tác, lý do dừng).
7. **Coverage**:
   - % bản đồ API đã gọi tới;
   - từng vòng crawl có bao nhiêu API mới;
   - số API mới nhờ Weaver;
   - **mọi API hay route chưa phủ, kèm lý do**.
8. **Tag audit**: PASS/FAIL, ba bộ đếm lỗi, và chi tiết từng request lỗi.
"""),
    ("An toàn", """
- `capture_only` (mặc định): request ghi (POST/PUT/DELETE) **bị giữ lại, không tới server**. Tool trả về response giả
  để giao diện chạy tiếp, và request vẫn được ghi vào báo cáo với đánh dấu `VIRTUAL_200`.
- `read_only`: bỏ qua thao tác ghi và các nút nguy hiểm.
- `active`: gửi thật. **Chỉ dùng trên lab hoặc staging đã được phép.**
- Tool không bao giờ bấm Đăng xuất và không gọi thử các đường dẫn mang tính phá hủy.
- File chứa bí mật, **không commit, không chia sẻ**:
  - `config.yaml`;
  - `output/sessions/*.json` (phiên đăng nhập);
  - báo cáo Excel và jsonl (chứa cookie/token trong request mẫu).
"""),
    ("Xử lý sự cố", """
| Hiện tượng | Cách xử lý |
|---|---|
| `mythcrawl: command not found` | `pipx ensurepath`, rồi mở terminal mới |
| Không mở được trình duyệt | `mythcrawl setup` (Linux: `--with-deps`); kiểm tra lại bằng `mythcrawl setup --check` |
| `Thiếu biến môi trường: MC_PASS_...` | `export MC_PASS_...='...'`, hoặc chạy ngay sau wizard (wizard giữ sẵn mật khẩu trong bộ nhớ) |
| Đăng nhập ✗ (`matkhau`) | Chạy `--headed` để xem; khai selector tay; thêm selector chỉ có khi đã đăng nhập |
| App có SSO/MFA/captcha | Dùng `token` hoặc `thucong` |
| `phiên/token không hợp lệ — HTTP 401` | Lấy token mới, hoặc chạy lại `mythcrawl login` |
| Burp không thấy request | Burp đã bật? Intercept đã tắt? Đúng cổng chưa? Thử `--burp http://127.0.0.1:8080` |
| Đăng nhập ✗, Burp có `POST /Login` không Status code / trang "Request was dropped by Burp extension" | Một extension Burp đang chặn request ghi (vd Action Intercept của JCrawl). MythCrawl đã tự giữ request ghi + duyệt trong ScopeWeaver, nên trong extension đó cho phép (ALLOW) host target, hoặc tắt lớp chặn khi chạy MythCrawl |
| doctor: "Target qua Burp" ReadTimeout | Intercept đang bật (tắt / Forward); Burp không tới được host → Settings → Network → Connections → Hostname resolution overrides (`host.docker.internal` → `127.0.0.1` khi thử app lab); kiểm tra Upstream proxy của Burp |
| Tag audit FAIL | Xem chi tiết trong sheet Tag audit. `session_mixup` = hai role đang dùng chung một token/cookie |
| `Weaver: không kết nối được` | Gateway đã chạy chưa? Đúng địa chỉ, đúng key chưa? Tool vẫn chạy được, chỉ bằng thuật toán |
| Ít API | Tăng ngân sách (`vua`/`ky`), tăng `--rounds`, khai thêm host API vào scope, bật `--probe-ghosts` (nếu được phép) |
| `weaver-serve` báo thiếu fastapi | `pipx inject mythcrawl fastapi uvicorn` |
"""),
    ("Lệnh", """
| Lệnh | Việc |
|---|---|
| `mythcrawl` | Menu interactive |
| `mythcrawl serve -c file` | MCP server cho agent (ScopeWeaver) + cổng proxy theo role |
| `mythcrawl doctor` | Kiểm tra từng chặng: config, trình duyệt, Burp proxy, Burp MCP, ScopeWeaver |
| `mythcrawl check-login` · `sw-status` · `sw-crawl [--note]` | (trong container, script cài đặt gọi) thử đăng nhập mọi role · ScopeWeaver sẵn sàng chưa · gửi lệnh crawl cho agent |
| `mythcrawl sw-bootstrap` | Cài đặt ScopeWeaver: MCP, rule duyệt, skill, proxy (stack tự chạy) |
| `mythcrawl burp-bridge` | Cầu nối Burp MCP cho container (stack tự chạy) |
| `mythcrawl lab-serve` | App lab 2 role để thử |
| `mythcrawl setup [--check] [--with-deps]` | Cài / kiểm tra trình duyệt |
| `mythcrawl demo [--weaver mock/off/URL] [--burp URL] [--headed]` | Demo trên app lab có sẵn |
| `mythcrawl init [-o file] [--from file]` | Cấu hình từng bước, lưu YAML, chạy luôn |
| `mythcrawl auto -c file [--no-sweep] [--minutes N] [--burp URL]` | v2: bản đồ tĩnh + sweep song song + kiểm chứng GET hàng loạt |
| `mythcrawl bench-score <run_dir> -t <đáp án>` · `bench-truth <openapi/server.ts> -o file` | Chấm độ phủ theo đáp án / sinh đáp án |
| `mythcrawl scan -c file [--no-llm] [--burp URL] [--headed] [--probe-ghosts] [--rounds N]` | Chạy từ file |
| `mythcrawl scan -u URL [-H "Header: v"] [--cookie "k=v"]` | Quét nhanh 1 URL |
| `mythcrawl login -c file --role R` | Đăng nhập thủ công (SSO/MFA), lưu phiên |
| `mythcrawl weaver-mock [--port]` | Weaver giả lập (demo) |
| `mythcrawl weaver-serve --api-keys k [--llm-base-url] [--llm-model]` | Weaver thật (gọi LLM) |
| `mythcrawl auth --server-url URL --api-key K` | Lưu địa chỉ và key Weaver dùng chung |
| `mythcrawl guide [mục]` · `--export file.md` | Hướng dẫn này |
"""),
]


def print_guide(section: Optional[str] = None) -> None:
    for title, body in GUIDE_SECTIONS:
        if section and section.lower() not in title.lower():
            continue
        console.print(Panel(Markdown(body.strip()), title=f"[bold]{title}[/bold]", border_style="cyan"))


def guide_markdown() -> str:
    return "\n\n".join(f"## {t}\n{b.strip()}" for t, b in GUIDE_SECTIONS)


def export_guide(path: Path) -> None:
    Path(path).write_text(
        "# Hướng dẫn sử dụng MythCrawl\n\n"
        "> Cùng nội dung với `mythcrawl guide`. Nguồn: `mythcrawl/guide.py`; sinh lại bằng "
        "`mythcrawl guide --export docs/HUONG_DAN.md`.\n\n" + guide_markdown() + "\n",
        encoding="utf-8",
    )


def interactive_menu(actions: Dict[str, Tuple[str, Callable[[], None]]], ask: Callable[..., str] = Prompt.ask) -> None:
    """Loop over a numbered menu until the user picks 0."""
    while True:
        console.print()
        console.print(Panel.fit(
            "\n".join(f"[bold cyan]{k}[/bold cyan]  {label}" for k, (label, _fn) in actions.items())
            + "\n[bold cyan]0[/bold cyan]  Thoát",
            title="[bold]MythCrawl[/bold] · crawl API theo role cho pre-assessment",
            subtitle="gõ số rồi Enter",
            border_style="cyan",
        ))
        choice = ask("Chọn", choices=list(actions) + ["0"], default="1")
        if choice == "0":
            return
        label, fn = actions[choice]
        console.rule(f"[bold]{label}[/bold]")
        try:
            fn()
        except SystemExit:
            pass
        except KeyboardInterrupt:
            console.print("\n[yellow]Đã hủy, quay lại menu.[/yellow]")
        except Exception as exc:  # keep the menu alive, show a readable error
            console.print(f"[red]Lỗi:[/red] {exc}")
