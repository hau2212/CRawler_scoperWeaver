# ARTEX API Crawler (skill `api-recon` v3.1.4)

Công cụ crawl giao diện web tự động để lập danh sách API theo từng tài khoản/role, làm đầu vào cho
kiểm thử phân quyền chéo (BOLA/BFLA). Công cụ chạy trên nền tảng ARTEX: một agent AI điều khiển
trình duyệt qua skill `api-recon`, mọi request đi qua proxy gắn nhãn tài khoản, và kết quả là file
`api_list.xlsx` cho mỗi tài khoản.

README này hướng dẫn từ cài đặt tới lấy kết quả. Tài liệu gốc của nền tảng ARTEX nằm ở
[README.ARTEX.md](README.ARTEX.md).

## Mục lục

1. [Cách hoạt động](#1-cách-hoạt-động)
2. [Yêu cầu](#2-yêu-cầu)
3. [Cài đặt](#3-cài-đặt)
4. [Thiết lập lần đầu trên web](#4-thiết-lập-lần-đầu-trên-web)
5. [Chuẩn bị target](#5-chuẩn-bị-target)
6. [Tạo project](#6-tạo-project)
7. [Chạy một lần crawl](#7-chạy-một-lần-crawl)
8. [Theo dõi tiến độ](#8-theo-dõi-tiến-độ)
9. [Lấy kết quả](#9-lấy-kết-quả)
10. [Thời gian và chi phí](#10-thời-gian-và-chi-phí)
11. [Skill api-recon hoạt động thế nào](#11-skill-api-recon-hoạt-động-thế-nào)
12. [Cập nhật phiên bản](#12-cập-nhật-phiên-bản)
13. [Kết quả thử nghiệm](#13-kết-quả-thử-nghiệm)
14. [Xử lý sự cố](#14-xử-lý-sự-cố)
15. [Quy tắc an toàn](#15-quy-tắc-an-toàn)
16. [Cấu trúc thư mục liên quan](#16-cấu-trúc-thư-mục-liên-quan)

---

## 1. Cách hoạt động

```
Trình duyệt của bạn -> http://localhost:8787 (web ARTEX: tạo task, xem kết quả)

Agent ARTEX (LLM) + skill api-recon (engine crawlstate.py) + playwright-cli
   -> proxy của từng tài khoản  http://host.docker.internal:8081..8120
      (container "operator": proxy_manager.py + tag_proxy_v4.py, gắn tag tài khoản + chữ ký)
   -> proxy ghi traffic của ARTEX  http://artex:8788 (kiểm tra chữ ký, lưu request/response)
   -> target (ví dụ Juice Shop http://host.docker.internal:5000)
```

- **Project**: phạm vi được phép crawl, gồm target origin và chính sách ghi (`read_only` hoặc `lab_full`).
- **Batch**: một lần tạo proxy, tối đa 2 tài khoản; mỗi tài khoản có một proxy riêng.
- **Manifest** (`sessions.json`): danh sách session đã đăng ký, upload khi tạo task trên web.
- **Task API Crawling**: agent đăng nhập bằng tài khoản được giao, chạy engine `CS run` cho tới
  `RUN DONE`, rồi xuất danh sách API.

## 2. Yêu cầu

| Thành phần | Yêu cầu |
|---|---|
| Hệ điều hành | Windows 10/11 có WSL2 (Ubuntu); hoặc Linux |
| Docker | Docker Desktop, chế độ **Linux containers**, bật WSL integration cho Ubuntu |
| Phần cứng | Bật ảo hoá CPU (VT-x/AMD-V); RAM tối thiểu 8 GB, nên 16 GB; trống 20 GB ổ đĩa |
| Phần mềm | Git trong WSL |
| LLM | API key của nhà cung cấp tương thích Anthropic/OpenAI. Đã thử với GLM-5.3-Flash (Z.ai) |

## 3. Cài đặt

Mọi lệnh dưới đây chạy trong **WSL (Ubuntu)**.

### 3.1. Lấy mã nguồn

```bash
cd ~
git clone -b feat/api-recon-v3.1.4 https://github.com/hau2212/CRawler_scoperWeaver.git
cd ~/CRawler_scoperWeaver
```

### 3.2. Tạo file `.env`

```bash
cp .env.example .env
nano .env
```

Sửa tối thiểu:

```ini
POSTGRES_PASSWORD=<mật-khẩu-database-tự-đặt>
ARTEX_CRAWL_LAB_WRITES=1      # chỉ khi crawl lab được phép xoá/sửa dữ liệu (project lab_full)
```

API key của LLM có thể khai báo trong `.env` (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
`ARTEX_LLM_*`) hoặc thêm sau trên web (mục 4). Không commit file `.env`.

### 3.3. Tạo alias

```bash
cat >> ~/.bashrc <<'EOF'
alias dc='docker compose -p artex -f $HOME/CRawler_scoperWeaver/docker-compose.yml -f $HOME/CRawler_scoperWeaver/windows/compose.windows.yml'
alias op='dc exec -T operator /opt/crawler-poc/.venv/bin/python /opt/operator/opctl.py'
EOF
source ~/.bashrc
```

- `dc`: docker compose của ARTEX (file chính + overlay `windows/compose.windows.yml`).
- `op`: công cụ quản lý project, proxy và session (`windows/operator/opctl.py`).

### 3.4. Build và chạy

```bash
cd ~/CRawler_scoperWeaver
dc up -d --build
dc ps                                   # artex, postgres, operator đều Up
op status                               # operator trả lời là được
grep -n '^VERSION' skills/api-recon/scripts/crawlstate.py   # VERSION = "3.1.4"
```

Lần build đầu mất 5–15 phút tuỳ máy.

> Có sẵn bộ cài tự động cho Windows (`windows/ArtexToolkit.cmd`), xem
> [windows/README.vi.md](windows/README.vi.md). Bộ cài đó clone nhánh `artex-final-demo` với skill
> cũ; để dùng skill v3.1.4, làm theo các bước thủ công trong README này.

## 4. Thiết lập lần đầu trên web

1. Mở `http://localhost:8787` (nếu lỗi, thử `http://127.0.0.1:8787`).
2. Trang `/setup` hỏi **setup token**. Lấy token:
   ```bash
   dc logs artex | grep -i "setup token"
   ```
3. Đặt mật khẩu admin. Tên đăng nhập cố định là `ARTEX`.
   Quên mật khẩu: `./reset-password.sh -m docker` rồi `dc restart artex`.
4. Vào **Settings**, thêm LLM: provider, base URL, model, API key.
5. Mở `/system/agents` → **Worker**, đặt **Run duration** = `3600`, bấm **Save config**.

## 5. Chuẩn bị target

- Target phải truy cập được **từ trong container**. Web chạy trên máy bạn: dùng
  `http://host.docker.internal:<port>`. Web trong mạng LAN: dùng IP, ví dụ
  `http://app.172.20.10.6.nip.io`.
- Mỗi role cần ít nhất một tài khoản test. Mật khẩu chỉ nhập trên form web khi tạo task.
- Ví dụ lab OWASP Juice Shop (tài khoản mặc định `admin@juice-sh.op` / `admin123`):
  ```bash
  docker run -d --name juice-shop -p 5000:3000 bkimminich/juice-shop:latest
  # hoặc image tự build: docker run -d --name juice-shop -p 5000:3000 juice-shop-local:v20.3.0
  curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5000/   # 200
  ```
  Reset Juice Shop (DB mới): `docker rm -f juice-shop` rồi chạy lại lệnh `docker run`.

## 6. Tạo project

Mỗi target một project, tạo một lần:

```bash
# Lab được phép tạo/sửa/xoá mọi dữ liệu
op project-add --id PRJ-JUICE-SHOP --target http://host.docker.internal:5000 --write-policy lab_full

# Site thật: chỉ đọc, chỉ cho POST tới trang đăng nhập
op project-add --id PRJ-SITE --target https://app.example.com --post-path /login

op project-list                 # xem các project
op project-remove --id PRJ-SITE # xoá project
```

| Chính sách | Ý nghĩa |
|---|---|
| `read_only` (mặc định) | Chỉ GET/HEAD, và POST tới các đường dẫn khai báo bằng `--post-path` |
| `lab_full` | Mọi method trên mọi đường dẫn của target. Cần `ARTEX_CRAWL_LAB_WRITES=1` trong `.env`. Chỉ dùng cho lab dựng lại được |

`--target` chỉ gồm `scheme://host[:port]`, không có đường dẫn.

## 7. Chạy một lần crawl

### 7.1. Dọn batch cũ

Trên web, **Pause** hoặc **Archive** các task cũ trước. `op purge` dừng mọi batch, nên không chạy
khi còn task khác đang crawl.

```bash
op status                 # xem các batch đang có
op purge                  # xoá mọi batch, session, proxy cũ (project vẫn giữ)
# hoặc chỉ dừng một batch: op stop --batch <mã-batch>

# xoá endpoint cũ của target trong ARTEX để kết quả lần trước không lẫn vào
dc exec -T postgres psql -U artex -d artex -c \
"delete from assets where type='endpoint' and url like 'http://host.docker.internal:5000%';"
```

### 7.2. Tạo proxy, đăng ký session, xuất manifest

```bash
op proxy --project PRJ-JUICE-SHOP --target http://host.docker.internal:5000 \
         --account admin@juice-sh.op:admin
op register        # phải thấy: PASS: Session registration completed
mkdir -p ~/artex-manifests
op manifest > ~/artex-manifests/sessions-$(date +%H%M).json
```

- `--account` có dạng `<tên-đăng-nhập>:<role>`. Một batch tối đa 2 tài khoản (lặp lại `--account`).
- Cần nhiều tài khoản hơn: tạo nhiều batch (mỗi batch `op proxy` + `op register` + `op manifest`).
- `--target` phải giống hệt target của project.
- Cổng proxy cấp trong dải 8081–8120 và không dùng lại cho tới khi `op purge`.

### 7.3. Tạo task trên web

**Tasks** → **New task** → **API Crawling**:

1. Upload manifest. Trên Windows, thư mục WSL nằm ở `\\wsl.localhost\Ubuntu\home\<user>\artex-manifests`.
2. Với mỗi session: kiểm tra **Login username**, nhập **Password**.
3. Dán description dưới đây vào ô **Description**, bấm **Create**.

```text
Context: authorised API inventory of the web application assigned to this task.
Target: the target URL of this task's managed crawl session. Purpose: list every API the UI
of this account can reach, as input for later cross-role authorization testing (BOLA/BFLA).

MANDATORY PROCEDURE: run this crawl only with the api-recon skill.
1. Load the api-recon skill (skills/api-recon/SKILL.md) and follow it exactly, including
   section 1.1 (ARTEX managed crawl): run "crawlstate.py managed" first, use the RUN_ID
   and OUT it prints, and drive the browser only through "crawlstate.py pw".
2. Log in through the application's own login form with the credential assigned to this
   task and run Setup (section 2). Then drive the crawl with the engine: "CS run". When it
   stops with RUN HELP, handle each item with "CS help" (execute it, close it with one
   verdict), then "CS run" again. On RUN STOPPED NEED_LOGIN, log in again through the UI,
   save the state and run "CS run". Repeat until it reports RUN DONE.
3. Use the write policy reported by the managed proxy. If it is lab_full, initialise with
   --destructive free --lab-captcha allow: any record may be created, changed or deleted.
4. Client-side JavaScript may be used to choose what to explore; every API must still be
   triggered by a real UI action. Do not use curl, scripts or direct HTTP calls to the
   target and do not guess endpoints.
5. If you have to end before the crawl is done, run "CS release" as your last ledger command.
6. Finish with the ledger report and api_list.xlsx in OUT, then summarise: number of
   APIs by method, actions executed, failures and their reasons.
```

Description không chứa gợi ý riêng cho từng ứng dụng (dữ liệu test, đường đi, luồng): crawl chỉ dựa
vào skill và khả năng của agent.

### 7.4. Kiểm tra ràng buộc của task

ARTEX tự trích "operation constraints" từ mô tả task. Một ràng buộc kiểu "không xoá dữ liệu" sẽ làm
agent bỏ qua các API xoá. Ngay sau khi tạo task:

```bash
dc exec -T postgres psql -U artex -d artex -c \
"select exploration_id, kind, left(text,160) as text from task_constraints order by id desc limit 10;"
```

Nếu có dòng `deny` cấm xoá hoặc sửa dữ liệu trên project `lab_full`, xoá dòng đó trong phần
constraints của task trên web.

## 8. Theo dõi tiến độ

```bash
bash scripts/crawl/progress.sh PRJ-JUICE-SHOP            # tiến độ + danh sách API
bash scripts/crawl/progress.sh PRJ-JUICE-SHOP --assets   # kèm file tĩnh (js, css, ảnh, font)
```

Ví dụ:

```
[admin] phase=crawl  thao tác=160/600  API=48 (+31 file tĩnh)  đã chạy 67 phút (25s/thao tác)  còn khoảng 60 phút
        chờ: crawl=120 late=2 terminal=2 HELP=0
```

| Phase | Ý nghĩa |
|---|---|
| `crawl` | Khám phá giao diện, sửa dữ liệu ngay khi gặp |
| `final_pass` | Thử lại các thao tác lỗi |
| `late` | Chạy các thao tác xoá (sâu nhất trước) |
| `terminal` | Đổi mật khẩu, reset toàn bộ dữ liệu, logout, xoá tài khoản |
| `anon` | Quét các trang khi đã đăng xuất |
| `done` | Xong |

Trong lúc chạy:

- Agent cần hỏi gì (`ask_operator`) thì task tạm dừng; trả lời trong khung chat của intent đó trên web.
- Mất mạng làm LLM báo lỗi TLS: có mạng lại thì bấm resume task. Tiến độ đã lưu trong ledger nên
  engine chạy tiếp từ chỗ dừng.

## 9. Lấy kết quả

```bash
bash scripts/crawl/export_run.sh PRJ-JUICE-SHOP juiceshop                 # lưu vào ~/crawl-results
bash scripts/crawl/export_run.sh PRJ-JUICE-SHOP juiceshop /mnt/c/Users/<user>/Downloads
```

File `.tar.gz` có một thư mục cho mỗi tài khoản:

| File | Nội dung |
|---|---|
| `api_list.xlsx`, `api_list.txt` | Danh sách API: method, path, status, nguồn |
| `summary.md` | Tóm tắt run: số API theo method, số thao tác |
| `failed_summary.md`, `failed_flows.jsonl` | Thao tác lỗi hoặc bỏ qua, kèm lý do |
| `state.json` | Ledger: màn hình, thao tác, hàng đợi |
| `events.jsonl` | Nhật ký sự kiện (phase, mất phiên, khôi phục...) |
| `api_capture.jsonl` | Toàn bộ request đã bắt, theo thời gian |
| `recon.json` | API và route đọc được từ mã JavaScript |
| `snaps/`, `shots/` | Snapshot và ảnh màn hình của từng thao tác |

Cột nguồn trong danh sách API:

| Nguồn | Ý nghĩa |
|---|---|
| `runtime` | Request bắt được khi thao tác trên giao diện |
| `runtime-asset` | File tĩnh (js, css, ảnh, font) |
| `runtime-hidden-route` | Request bắt được trên trang không có link nào dẫn tới (route đọc từ JavaScript, mở trực tiếp) |
| `ui-link-not-captured` | Link thấy trên màn hình nhưng chưa bắt được request (ví dụ logout) |
| `form-not-submitted` | Form thấy trên màn hình nhưng chưa được gửi, kèm tên tham số |

Script không xuất `auth.json`, `auth.json.session.json`, `req/`, `bodies/` vì các file này chứa mật
khẩu và token.

Dọn dẹp sau khi xong: `op stop --batch <mã-batch>` (mã xem bằng `op status`).

## 10. Thời gian và chi phí

Số token của từng task lưu trong database ARTEX:

```bash
dc exec -T postgres psql -U artex -d artex -c "select e.id,
  substring(coalesce(e.description,'')||e.goal from 'ARTEX-MANAGED-CRAWL:([0-9a-f]+)') as session,
  min(a.created_at) as bat_dau, max(a.created_at) as ket_thuc,
  sum(a.input_tokens) as input, sum(a.output_tokens) as output, sum(a.cache_read_tokens) as cache_read
  from explorations e join activity a on a.exploration_id=e.id and a.kind='result'
  where coalesce(e.description,'')||e.goal like '%ARTEX-MANAGED-CRAWL:%'
  group by e.id order by e.id;"
```

Chi phí = (input − cache_read) × giá input + cache_read × giá cache + output × giá output.
Với GLM-5.3-Flash (0,15 / 0,03 / 0,50 USD mỗi 1 triệu token), một lần crawl khoảng 1 giờ tốn
0,6–0,8 USD. Khoảng một nửa thời gian là lúc agent xử lý giữa các lượt `CS run`.

## 11. Skill api-recon hoạt động thế nào

Skill nằm ở `skills/api-recon/`:

| File | Nội dung |
|---|---|
| `SKILL.md` | Quy trình agent phải theo |
| `reference.md` | Tham chiếu lệnh, trạng thái, lý do lỗi |
| `README.vi.md` | Hướng dẫn tiếng Việt và lịch sử phiên bản |
| `scripts/crawlstate.py` | Engine: ledger, chọn thao tác, điều khiển trình duyệt, ghi API |

Các điểm chính:

- **Engine `CS run`** tự chọn và thực hiện thao tác trên giao diện, ghi lại mọi request. Agent chỉ
  can thiệp khi engine dừng với `RUN HELP` hoặc cần đăng nhập lại.
- **Đọc JavaScript** của ứng dụng để biết các API và route còn chưa gọi tới, dùng làm mục tiêu.
  Mọi API vẫn phải được gọi bằng một thao tác thật trên giao diện.
- **Thứ tự an toàn cho dữ liệu**: sửa chạy ngay; xoá dồn về phase `late`, xoá ở màn hình sâu nhất
  trước; reset toàn bộ dữ liệu dồn về cuối run; logout và xoá tài khoản là các thao tác cuối cùng.
- **Hộp thoại**: confirm được chấp nhận, prompt được điền giá trị, alert được đóng. Các hộp thoại
  nối tiếp và hộp xác nhận nằm trong trang được xử lý trong cùng một thao tác.
- **Nút không tên và nút chỉ hiện khi hover** được đặt tên bằng gợi ý từ DOM và bấm được.
- **Không lọc gì**: mọi request tới target đều được ghi, kể cả file tĩnh và socket.io.

Tuỳ chọn khi init (agent tự đặt theo chính sách ghi của project; có thể yêu cầu trong description):

| Tuỳ chọn | Ý nghĩa |
|---|---|
| `--destructive free` | Cho phép tạo, sửa, xoá (project `lab_full`) |
| `--lab-captcha allow` | Lab: tự trả lời captcha dạng phép tính |
| `--keep-account` | Không chạy xoá tài khoản ở cuối run |
| `--block-system-reset` | Bỏ qua thao tác reset toàn bộ dữ liệu |
| `--allow-system-reset` | Chạy reset ngay khi gặp thay vì dồn về cuối |

Lưu ý ở chế độ `free`: cuối run, dữ liệu của lab có thể đã bị reset và tài khoản test đã bị xoá.
Trước lần chạy sau, tạo lại dữ liệu và tài khoản.

## 12. Cập nhật phiên bản

Lấy bản mới từ git:

```bash
cd ~/CRawler_scoperWeaver
git pull
dc up -d --build
```

Hoặc áp một bản patch nhận riêng:

```bash
git status                                   # phải sạch
grep -n '^VERSION' skills/api-recon/scripts/crawlstate.py
git am /mnt/c/Users/<user>/Downloads/artex-api-recon-vX.Y.Z.patch
dc up -d --build
```

Patch lỗi thì `git am --abort`, kiểm tra lại phiên bản hiện tại rồi áp đúng thứ tự.

## 13. Kết quả thử nghiệm

Kết quả ngày 16–17/12/2026, model GLM-5.3-Flash:

| Lab | Tài khoản | API thu được | Độ phủ | Ghi chú |
|---|---|---|---|---|
| vmplab9 | admin, user1 | 31 | 97% (31/32) | Thiếu `DELETE /api/v1/vulns/attachments/{id}` do bộ lọc file tĩnh; đã sửa ở v3.1.4 |
| tokyo | admin | 24 | 89% (24/27) | Thiếu 3 API xoá do ràng buộc của ARTEX cấm agent xoá; đã sửa ở v3.1.4 |
| Juice Shop v20.3.0 | admin | 54/67 trong danh sách chuẩn, thêm 11 API ngoài danh sách | 81% | Run v3.1.4, số liệu tại thao tác 301 khi run còn đang chạy |

Mỗi lần crawl khoảng 1 giờ cho một tài khoản, chi phí dưới 1 USD.

## 14. Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| `op status`: service "operator" is not running | `dc up -d` (hoặc `dc up -d --build`) |
| `op proxy` báo thiếu target | Thêm `--target`, giống hệt target của project |
| Web đòi mật khẩu sau khi build lại | Tên đăng nhập `ARTEX`, mật khẩu đã đặt lần đầu; quên thì `./reset-password.sh -m docker` rồi `dc restart artex` |
| Trang `/setup` hỏi token | Database mới: `dc logs artex \| grep -i "setup token"` |
| Target trả 502 qua proxy | Kiểm tra mạng Docker trùng dải IP với mạng của target (ví dụ mạng compose `172.20.0.0/16` che mạng hotspot `172.20.10.x`): `docker network ls`, tắt project compose gây trùng (`docker compose -p <tên> down`) |
| LLM báo lỗi TLS (x509) sau khi mất mạng | Có mạng lại thì resume task; engine chạy tiếp từ ledger |
| 403 `Request outside project policy` | Project `read_only` chưa cho đường dẫn đó: thêm `--post-path`, hoặc dùng `lab_full` nếu là lab |
| Project `lab_full` báo cần `ARTEX_CRAWL_LAB_WRITES=1` | Thêm vào `.env`, `dc up -d` |
| Task báo "invalid crawl session" | Session chưa register hoặc đã purge: làm lại mục 7.2, upload manifest mới |
| Hết cổng proxy (đã dùng 40) | `op purge` rồi tạo lại |
| Không có API xoá nào, agent ghi "platform guard" | Kiểm tra ràng buộc của task (mục 7.4) |
| Đăng nhập lab thất bại sau khi tạo lại container | DB của lab đã mới: dùng tài khoản mặc định hoặc tạo lại tài khoản test |
| Crawl chậm | Xem phần chờ agent và phần engine bằng `progress.sh`; agent chậm thì đổi model nhanh hơn, engine chậm thì tăng RAM/CPU cho Docker Desktop |

## 15. Quy tắc an toàn

- Chỉ crawl target được phép kiểm thử. `lab_full` chỉ dùng cho lab dựng lại được.
- Mật khẩu tài khoản test chỉ nhập trên form web khi tạo task, không đưa vào lệnh, file cấu hình hay log.
- Không commit `.env`, `auth.json`, file `.zip`/`.patch`, file `*:Zone.Identifier`.
- Không chạy `op purge` hay `op stop` khi còn task khác đang crawl.
- Gửi kết quả cho người khác bằng `export_run.sh`, script này bỏ các file chứa mật khẩu và token.

## 16. Cấu trúc thư mục liên quan

```
skills/api-recon/          skill crawl (SKILL.md, reference.md, README.vi.md, scripts/crawlstate.py)
skills/playwright-cli/     skill điều khiển trình duyệt
windows/compose.windows.yml  overlay compose: operator, volume, biến môi trường crawl
windows/operator/opctl.py  lệnh op: project, proxy, register, manifest, purge
crawler-poc/manager/       proxy_manager, register_sessions, chính sách project
crawler-poc/proxy/         tag_proxy_v4 (proxy gắn tag + chữ ký) và crawl_attestation
scripts/crawl/             progress.sh (tiến độ), export_run.sh (xuất kết quả)
internal/crawlscope/       kiểm tra phạm vi crawl phía ARTEX
README.ARTEX.md            tài liệu gốc của nền tảng ARTEX
```
