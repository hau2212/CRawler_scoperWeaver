# ARTEX V7 Windows Toolkit

Toolkit cài và vận hành **ARTEX V7 + skill `api-recon` v2.10 (UI crawler BFS/DFS)** trên
một máy Windows 10/11 bất kỳ, kể cả máy vừa cài lại Windows.

## Mang sang máy khác

**Không cần clone repo.** Chỉ cần 2 file (để chung một thư mục, ví dụ trên USB); toolkit tự
clone nhánh `artex-final-demo` (hoặc nhánh khai báo trong `toolkit.json`, xem mục "Chọn nhánh cần cài")
vào `workspace\repo` ở bước cài đặt:

```
ArtexToolkit.cmd    <- double-click file này
ArtexToolkit.ps1
```

Hoặc tải thẳng trên máy mới (PowerShell):

```powershell
$u = 'https://raw.githubusercontent.com/hau2212/CRawler_scoperWeaver/artex-final-demo/windows'
mkdir C:\ArtexToolkit -Force | Out-Null
foreach ($f in 'ArtexToolkit.ps1','ArtexToolkit.cmd') { Invoke-WebRequest "$u/$f" -OutFile "C:\ArtexToolkit\$f" -UseBasicParsing }
C:\ArtexToolkit\ArtexToolkit.cmd
```

### Chọn nhánh cần cài

Mặc định toolkit clone nhánh `artex-final-demo`. Muốn cài nhánh khác (vd
`feat/v7-crawl-skill-v2.10`), trước khi chạy `1` tạo `C:\ProgramData\ArtexToolkit\toolkit.json`
(UTF-8 không BOM) chỉ với khoá `Branch`; các khoá còn thiếu tự lấy mặc định:

```powershell
New-Item -ItemType Directory -Force C:\ProgramData\ArtexToolkit | Out-Null
[IO.File]::WriteAllText('C:\ProgramData\ArtexToolkit\toolkit.json', '{"Branch": "feat/v7-crawl-skill-v2.10"}', (New-Object Text.UTF8Encoding($false)))
```

Header toolkit phải hiện `(nhánh feat/v7-crawl-skill-v2.10)`. Nếu `workspace\repo` đã có từ
nhánh khác, mục `1`/`12` tự fetch nhánh mới và chuyển sang (repo phải sạch, không có thay đổi cục bộ).

Script tự xin quyền Administrator (UAC: chọn **Yes**, mỗi lần mở toolkit đều hỏi).
Cửa sổ Admin giữ nguyên sau khi chạy xong để đọc kết quả.

Lưu ý khi tải file từ Internet/Zalo/email:

- Windows gắn "Mark of the Web": nếu bị chặn, chuột phải file -> Properties -> tích **Unblock**
  (hoặc `Unblock-File C:\ArtexToolkit\*`).
- Windows Defender có thể cách ly file `.ps1`/`.cmd` tải về. Kiểm tra Windows Security ->
  Protection history, chọn **Restore/Allow** rồi chạy lại.

## Giao diện console

- Toolkit tự đổi font cửa sổ sang **Consolas** (font mặc định Lucida Console không hiển thị được
  dấu tiếng Việt như `Ư`, `Ố`) và nới cửa sổ rộng 100 cột. Windows Terminal đã có font phù hợp
  nên không đổi.
- Menu chia 2 cột. Header hiển thị trạng thái máy và dòng **BƯỚC TIẾP THEO** gợi ý số menu nên chọn.

## Menu

| Số | Chức năng | Ghi chú |
|----|-----------|---------|
| 1 | **Cài tự động toàn bộ** | Kiểm tra máy -> workspace -> winget -> Git -> WSL2 -> Docker Desktop -> clone nhánh đã chọn (mặc định `artex-final-demo`) -> `.env` -> build + chạy -> health check -> Juice Shop + project mẫu `PRJ-001` -> setup token. Chạy lại an toàn: bước đã xong tự **BỎ QUA**. Nếu WSL2 cần khởi động lại, toolkit tự chạy tiếp sau khi đăng nhập. |
| 2 | Kiểm tra môi trường | Bảng OK / THIẾU / CẢNH BÁO kèm cách sửa (Windows, ảo hoá, RAM, ổ đĩa, Internet, Git, WSL2, Docker, Compose, repo, service, cổng 8787/8788). |
| 3 / 4 | Khởi động / Dừng ARTEX | Dừng giữ nguyên dữ liệu. |
| 5 | Mở web + setup token | `http://localhost:8787` |
| 6 | Project (phạm vi) | Target origin + method + các đường dẫn POST được phép. Ngoài GET/HEAD, agent chỉ được gửi POST tới các đường dẫn liệt kê ở đây (thường là trang đăng nhập); bỏ trống = không POST, crawler không đăng nhập được. Với lab Juice Shop mặc định là `/rest/user/login`. Hỏi thêm **chính sách ghi**: `read_only` (mặc định) hoặc `lab_full` = cho mọi method (PUT/PATCH/DELETE...) trên mọi đường dẫn của target, chỉ cho lab reset được; toolkit tự đặt `ARTEX_CRAWL_LAB_WRITES=1` trong `repo\.env` và khởi động lại ARTEX + operator. |
| 7 | **Tạo proxy** (proxy manager V7) | 1-2 tài khoản mỗi lần (1 batch); mỗi tài khoản 1 proxy (cổng 8081-8120) gắn tag + chữ ký proof; chạy nền. Câu hỏi giống hệt proxy manager bản Linux. Dòng `Session manifest: /opt/...` là đường dẫn trong container; xong mục 7 toolkit hỏi register ngay (= mục 8) để xuất `sessions.json` ra `workspace\manifests`. |
| 8 | **Register session** | Kiểm tra danh tính proxy, ghi session + khoá vào ARTEX, xuất `sessions.json` vào `workspace\manifests`. |
| 9 | Hướng dẫn tạo task scan | Các bước trên web (Tasks -> New task -> **API Crawling** -> upload manifest -> mật khẩu test -> Create). |
| 10 | Trạng thái proxy/session | proxy UP/down, registered yes/no. |
| 11 | Logs | ARTEX, operator, proxy manager, Postgres, audit log toolkit. |
| 12 | Cập nhật | fetch + fast-forward nhánh trong `toolkit.json` (tự chuyển nhánh nếu repo đang ở nhánh khác) + build lại. |
| 13 | Sao lưu | pg_dump + nén các volume vào `workspace\backups\<thời gian>`. |
| 14 | Đổi vị trí workspace | Dừng ARTEX, chuyển cả thư mục. |
| 15 | **Gỡ cài đặt / trả máy về ban đầu** | Mức 1: containers + volumes + images. Mức 2: + workspace. Mức 3: + gỡ phần mềm **do toolkit cài** (Docker Desktop / Git / WSL) + cấu hình toolkit. Hiện danh sách trước, phải gõ `XOA` để xác nhận. Phần mềm có sẵn từ trước được giữ lại. |
| 16 | Xoá toàn bộ session/proxy đã tạo | Làm sạch port ledger + registry. |
| 17 | Proxy manager gốc (tương tác) | Cửa sổ riêng, hỏi Project/Target/Account đúng như bản Linux. |
| 18 | Dừng tất cả proxy | |

## Nhiều role, mỗi role nhiều tài khoản

- Mỗi lần chạy `7` tạo **1 batch tối đa 2 tài khoản** (giới hạn thiết kế của PoC V7). Cần nhiều
  hơn: chạy `7` nhiều lần, mỗi lần một batch (vd batch 1: `admin01/admin` + `admin02/admin`,
  batch 2: `user01/user` + `user02/user`, ...). Các batch chạy song song được.
- Sau mỗi batch chạy `8` để register; manifest `sessions.json` gồm các session đã register.
- Cổng cấp lần lượt trong dải **8081-8120 (tối đa 40 tài khoản)**. Cổng đã cấp **không dùng lại**,
  kể cả khi đã dừng proxy (`18`), cho tới khi xoá sạch bằng `16`.
- Ô **Account** nhận **tag** (vd `admin01`) hoặc **username/email đăng nhập thật**
  (vd `admin@juice-sh.op`). Nhập email thì proxy tự tạo tag nội bộ (`admin-juice-sh-op`) để gắn
  vào traffic, còn email được ghi vào manifest và **tự điền ô Login username** khi tạo task.
  Mật khẩu vẫn chỉ nhập trên web. Dòng lệnh tương đương:
  `opctl proxy ... --account admin@juice-sh.op:admin`.

## Tạo task API Crawling trên web

Tasks -> New task -> **API Crawling** -> upload `sessions.json`. Với mỗi session:

- **Login username**: tên đăng nhập thật trên target, điền sẵn bằng tag tài khoản, sửa tuỳ ý
  (vd Juice Shop: `admin@juice-sh.op`).
- **Password**: mật khẩu tài khoản test (không lưu trong manifest).

## Workspace (mặc định `C:\ARTEX-Workspace`, chọn được nơi khác)

```
C:\ARTEX-Workspace\
  repo\        mã nguồn nhánh đã chọn (+ .env)
  manifests\   sessions.json đã register (để upload khi tạo task)
  backups\     bản sao lưu
  logs\        audit-YYYYMMDD.log (mọi bước, lệnh, mã thoát; secret được che ********)
  toolkit\     bản sao toolkit
  toolkit.json cấu hình (cũng ở C:\ProgramData\ArtexToolkit\toolkit.json)
```

Dữ liệu bí mật (session, khoá proof, database, JWT) nằm trong **Docker volume**
(`artex_artex-data`, `artex_artex-keys`, `artex_pgdata`, `artex_operator-*`), vì V7 kiểm
tra quyền 0600/0700 và owner mà NTFS không giữ được. Muốn đặt volume ở ổ khác:
Docker Desktop -> Settings -> Resources -> Disk image location.

## Kiến trúc trên Windows

```
Trình duyệt -> http://localhost:8787 (ARTEX web)
ARTEX agent (playwright-cli, skill api-recon)
   -> http://host.docker.internal:8081..8120  (proxy của từng tài khoản, có xác thực)
      container "operator": proxy_manager.py + tag_proxy_v4.py (code crawler-poc V7 gốc)
   -> http://artex:8788 (traffic proxy của ARTEX: kiểm tra proof, ghi traffic)
   -> mục tiêu (vd Juice Shop http://host.docker.internal:5000)
```

`windows/compose.windows.yml` là overlay của `docker-compose.yml`: dùng named volume, bật
`ARTEX_CRAWL_PROJECT_SCOPE_ENABLED / PROOF / PROXY_AUTH`, thêm `operator-init` (tạo
`crawl-projects/projects.json` đúng quyền trước khi ARTEX khởi động), `operator` và
`juice-shop` (profile `lab`). `windows/operator/opctl.py` gọi nguyên `proxy_manager.py`
và `register_sessions.py`; chỉ chỉnh dải cổng và đường dẫn registry cho container.

## Kịch bản demo (5 phút)

1. Double-click `ArtexToolkit.cmd` -> header hiển thị trạng thái máy và gợi ý bước tiếp.
2. `2` Kiểm tra môi trường (bảng OK/THIẾU).
3. (máy mới) `1` Cài tự động: mỗi bước in **[BƯỚC xx/13]**, **Mục đích**, kết quả **OK / BỎ QUA / LỖI**.
   Nếu lỗi: dòng "Đang bị dừng tại BƯỚC xx" + đường dẫn log.
4. `5` lấy setup token, tạo admin, thêm LLM trong Settings.
5. `7` tạo proxy cho `admin01/admin` và `user01/user` (project `PRJ-001`).
6. `8` register -> Explorer mở sẵn file manifest.
7. `9` -> web: Tasks -> New task -> **API Crawling** -> upload manifest -> sửa **Login username**
   nếu cần -> nhập mật khẩu -> Create.
8. `10` theo dõi proxy UP; xem Traffic trong ARTEX.
9. Kết thúc: `15` gỡ (mức 1/2/3).

## Xử lý sự cố nhanh

| Hiện tượng | Cách xử lý |
|---|---|
| "Ảo hoá CPU: TẮT" | Bật Intel VT-x / AMD-V trong BIOS/UEFI. |
| Chờ Docker Engine quá lâu | Mở Docker Desktop, bấm Accept điều khoản / Skip đăng nhập, rồi chạy lại `1`. |
| "Docker đang ở chế độ Windows containers" | Chuột phải icon Docker -> Switch to Linux containers. |
| Toolkit báo web/Docker chưa sẵn sàng dù trình duyệt mở được | Chế độ mạng WSL `mirrored`: `localhost` trỏ `::1` trước, Docker chỉ publish ở `127.0.0.1`. Toolkit đã kiểm tra bằng `127.0.0.1`; nếu trình duyệt lỗi, mở `http://127.0.0.1:8787`. |
| Chữ tiếng Việt hiện ô vuông / dấu `?` | Font Lucida Console. Toolkit tự đổi Consolas; nếu vẫn lỗi: chuột phải thanh tiêu đề -> Properties -> Font -> Consolas. |
| File toolkit biến mất / không chạy | Defender cách ly hoặc Mark of the Web: xem mục "Mang sang máy khác". |
| Đăng nhập Juice Shop thất bại sau khi khởi động lại | DB của Juice Shop reset mỗi lần container chạy lại: dùng lại tài khoản mặc định hoặc tạo lại tài khoản test. |
| Hết cổng proxy (đã dùng 40) | `16` xoá toàn bộ session/proxy rồi tạo lại. |
| Cổng 8787/5000 bận | Dừng chương trình chiếm cổng (hoặc Juice Shop cũ) rồi chạy lại. |
| `git clone` lỗi do antivirus | Chạy lại `1` và đồng ý thêm Defender exclusion cho workspace. |
| Register báo proxy down | Chạy lại `7` (proxy chưa chạy hoặc đã dừng) rồi `8`. |
| Crawl bị 403 `Request outside project policy: POST /...` | Project `read_only` chưa cho đường dẫn đó: thêm vào danh sách POST ở mục `6` (đường dẫn in sẵn trong thông báo), hoặc chuyển project sang `lab_full` nếu là lab. |
| Project `lab_full` báo `needs ARTEX_CRAWL_LAB_WRITES=1` | Chọn lại `6` và đồng ý bật; hoặc thêm `ARTEX_CRAWL_LAB_WRITES=1` vào `repo\.env` rồi `3` (khởi động lại). |
| Target HTTPS dùng CA tự ký (lab) | Đặt file PEM của CA vào `crawl-tls/ca.d/` trong volume dữ liệu ARTEX (`compose.crawling-v7.yml` dùng `SSL_CERT_DIR`, giữ nguyên CA hệ thống). |
| Task báo "invalid crawl session" | Session chưa register / đã purge: làm lại `7` -> `8`, upload manifest mới. |
