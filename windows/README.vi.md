# ARTEX V7 Windows Toolkit

Toolkit cài và vận hành **ARTEX V7 + skill `api-recon` v2.6 (UI crawler BFS/DFS)** trên
một máy Windows 10/11 bất kỳ, kể cả máy vừa cài lại Windows.

## Mang sang máy khác

Chỉ cần 2 file (để chung một thư mục, ví dụ trên USB):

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

Script tự xin quyền Administrator (UAC: chọn **Yes**).

## Menu

| Số | Chức năng | Ghi chú |
|----|-----------|---------|
| 1 | **Cài tự động toàn bộ** | Kiểm tra máy -> workspace -> winget -> Git -> WSL2 -> Docker Desktop -> clone `artex-final-demo` -> `.env` -> build + chạy -> health check -> Juice Shop + project mẫu `PRJ-001` -> setup token. Chạy lại an toàn: bước đã xong tự **BỎ QUA**. Nếu WSL2 cần khởi động lại, toolkit tự chạy tiếp sau khi đăng nhập. |
| 2 | Kiểm tra môi trường | Bảng OK / THIẾU / CẢNH BÁO kèm cách sửa (Windows, ảo hoá, RAM, ổ đĩa, Internet, Git, WSL2, Docker, Compose, repo, service, cổng 8787/8788). |
| 3 / 4 | Khởi động / Dừng ARTEX | Dừng giữ nguyên dữ liệu. |
| 5 | Mở web + setup token | `http://localhost:8787` |
| 6 | Project (phạm vi) | Target origin + method + các đường dẫn POST được phép (vd `/rest/user/login`). |
| 7 | **Tạo proxy** (proxy manager V7) | 1-2 tài khoản; mỗi tài khoản 1 proxy (cổng 8081-8120) gắn tag + chữ ký proof; chạy nền. |
| 8 | **Register session** | Kiểm tra danh tính proxy, ghi session + khoá vào ARTEX, xuất `sessions.json` vào `workspace\manifests`. |
| 9 | Hướng dẫn tạo task scan | Các bước trên web (Tasks -> New task -> **API Crawling** -> upload manifest -> mật khẩu test -> Create). |
| 10 | Trạng thái proxy/session | proxy UP/down, registered yes/no. |
| 11 | Logs | ARTEX, operator, proxy manager, Postgres, audit log toolkit. |
| 12 | Cập nhật | `git pull` nhánh + build lại. |
| 13 | Sao lưu | pg_dump + nén các volume vào `workspace\backups\<thời gian>`. |
| 14 | Đổi vị trí workspace | Dừng ARTEX, chuyển cả thư mục. |
| 15 | **Gỡ cài đặt / trả máy về ban đầu** | Mức 1: containers + volumes + images. Mức 2: + workspace. Mức 3: + gỡ phần mềm **do toolkit cài** (Docker Desktop / Git / WSL) + cấu hình toolkit. Hiện danh sách trước, phải gõ `XOA` để xác nhận. Phần mềm có sẵn từ trước được giữ lại. |
| 16 | Xoá toàn bộ session/proxy đã tạo | Làm sạch port ledger + registry. |
| 17 | Proxy manager gốc (tương tác) | Cửa sổ riêng, hỏi Project/Target/Account đúng như bản Linux. |
| 18 | Dừng tất cả proxy | |

## Workspace (mặc định `C:\ARTEX-Workspace`, chọn được nơi khác)

```
C:\ARTEX-Workspace\
  repo\        mã nguồn nhánh artex-final-demo (+ .env)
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
7. `9` -> web: Tasks -> New task -> **API Crawling** -> upload manifest -> nhập mật khẩu -> Create.
8. `10` theo dõi proxy UP; xem Traffic trong ARTEX.
9. Kết thúc: `15` gỡ (mức 1/2/3).

## Xử lý sự cố nhanh

| Hiện tượng | Cách xử lý |
|---|---|
| "Ảo hoá CPU: TẮT" | Bật Intel VT-x / AMD-V trong BIOS/UEFI. |
| Chờ Docker Engine quá lâu | Mở Docker Desktop, bấm Accept điều khoản / Skip đăng nhập, rồi chạy lại `1`. |
| "Docker đang ở chế độ Windows containers" | Chuột phải icon Docker -> Switch to Linux containers. |
| Cổng 8787/5000 bận | Dừng chương trình chiếm cổng (hoặc Juice Shop cũ) rồi chạy lại. |
| `git clone` lỗi do antivirus | Chạy lại `1` và đồng ý thêm Defender exclusion cho workspace. |
| Register báo proxy down | Chạy lại `7` (proxy chưa chạy hoặc đã dừng) rồi `8`. |
| Task báo "invalid crawl session" | Session chưa register / đã purge: làm lại `7` -> `8`, upload manifest mới. |
