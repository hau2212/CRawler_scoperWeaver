# Hướng dẫn sử dụng MythCrawl

> Cùng nội dung với `mythcrawl guide`. Nguồn: `mythcrawl/guide.py`; sinh lại bằng `mythcrawl guide --export docs/HUONG_DAN.md`.

## Tổng quan
**MythCrawl** tự crawl toàn bộ API của một web app theo từng role/tài khoản.

- **Đầu vào:** URL ứng dụng, danh sách role, tài khoản hoặc token của từng role, và các tag cần gắn.
- **Đầu ra:** file Excel `mythcrawl_report.xlsx` gồm danh sách API kèm request mẫu có tag, ma trận role,
  độ phủ và báo cáo kiểm tra tag.

Quy trình mỗi lần chạy, với **mỗi role**:

1. Mở một trình duyệt riêng, có cookie và phiên riêng, rồi đăng nhập theo cách đã chọn.
2. **Pha 1 (thuật toán):** click menu, tab, nút; điền form; mở các route tìm thấy trong JS. Lặp lại tới khi
   không còn API mới. Pha này **không** gọi AI.
3. **Pha 2 (Weaver AI):** chỉ quay lại đúng những chỗ pha 1 không làm được, ví dụ form không qua validate
   hoặc nút chưa rõ nghĩa.
4. Mọi request trong scope đều được crawler gắn tag (`X-Role-Tag`, `X-Account-Tag` + header bạn khai), rồi đi
   qua Burp nếu có cấu hình.

## Bắt đầu nhanh
```bash
pip install "git+https://github.com/hau2212/CRawler_scoperWeaver.git"
playwright install chromium
mythcrawl            # menu interactive
mythcrawl init       # hoặc vào thẳng phần cấu hình từng bước
```
Wizard hỏi 7 bước: **Mục tiêu → Role & tài khoản → Tag → Burp → An toàn & độ phủ → Weaver (AI) → Ngân sách**.
Cuối wizard, tool lưu ra `config.yaml` và hỏi có chạy luôn không.

Từ lần sau, chạy lại bằng file:
```bash
mythcrawl scan -c config.yaml
```
Muốn sửa file thì sửa tay, hoặc mở lại bằng `mythcrawl init --from config.yaml`.

## Cách xác thực của mỗi role
| Cách | Khi nào dùng | Tool làm gì |
|---|---|---|
| `matkhau` | Form đăng nhập thường | Tự điền username và mật khẩu, tự đăng nhập lại khi mất phiên |
| `token` | **SSO / MFA / captcha**, hoặc khi đã có JWT | Gắn header (vd `Authorization: Bearer eyJ...`), cookie phiên hoặc token localStorage, **bỏ qua bước đăng nhập** |
| `thucong` | SSO/MFA và bạn không muốn tự lấy token | Mở trình duyệt để bạn tự đăng nhập, sau đó lưu phiên (cookie + localStorage) và dùng lại khi crawl |
| `khong` | Phần public | Crawl như khách |

**Lấy token hoặc cookie:** đăng nhập ứng dụng trên trình duyệt, mở DevTools.
- Tab **Network**: chọn một request API, copy header `Authorization` hoặc `Cookie`.
- Tab **Application → Local Storage**: copy key chứa token.

Header và cookie **chỉ được gắn vào host trong scope**, không bao giờ bị gửi sang host khác.

**Kiểm tra phiên còn hạn:** khai mục "API kiểm tra phiên" (ví dụ `/api/me`). Nếu API này không trả 2xx, tool
dừng role đó và báo token sai hoặc hết hạn, thay vì crawl như khách. Token hoặc phiên thủ công **không tự gia
hạn được**: nếu giữa chừng gặp nhiều lỗi 401, báo cáo sẽ ghi cảnh báo.

Đăng nhập thủ công riêng cho một role:
```bash
mythcrawl login -c config.yaml --role admin
```

## Tag & Burp
- Mọi request trong scope bị **ghi đè** (không thêm chồng) các header tag:
  - `X-Role-Tag` = tên role;
  - `X-Account-Tag` = tài khoản;
  - cộng thêm "header cố định của quy trình" và "tag riêng của role" mà bạn khai trong wizard.
- Burp: khai `http://127.0.0.1:8080` ở bước 4 (hoặc dùng cờ `--burp`). Muốn mỗi tài khoản đi qua một cổng
  riêng thì bật **listener tương ứng trong Burp** (vd 8081, 8082), rồi khai cổng cho từng role. Tool **không tự mở
  cổng**: nó gửi traffic tới cổng bạn khai.
- Sheet **Tag audit** trong Excel đếm số request thiếu tag, sai tag và lẫn phiên giữa các role. Cả ba phải bằng 0 (PASS).

## Weaver (AI)
Tool gọi Weaver qua HTTP: `POST <server_url>/api/v1/fast/<chức năng>` kèm header `Authorization: Bearer <api_key>`.

- **Weaver thật:** chạy `weaver_gateway/app.py` (xem `weaver_gateway/docker-compose.example.yml`). Gateway cần hai loại key:
  - `GATEWAY_API_KEYS`: key mà tool dùng để gọi gateway; nhập vào wizard;
  - `LLM_API_KEY` + `LLM_BASE_URL`: key của nhà cung cấp LLM. Hỗ trợ API kiểu OpenAI: OpenAI, GLM, hoặc
    Ollama/vLLM tự host.
- **Demo khi chưa có key:** `mythcrawl weaver-mock`. Đây là gateway giả lập, chỉ dùng luật đơn giản (**không phải AI**).
- Chạy chỉ bằng thuật toán: thêm `--no-llm`.
- Với target thật của khách hàng: hỏi trước khi gửi nội dung trang cho LLM bên ngoài. Nên ưu tiên LLM tự host.

## An toàn
- Mặc định `capture_only`: request ghi (POST/PUT/DELETE) **bị giữ lại**, không tới server; tool trả về response
  giả để giao diện chạy tiếp. Request vẫn được ghi vào báo cáo.
- Không bao giờ bấm Đăng xuất. Các nút Xóa, Thanh toán, Đổi mật khẩu bị chặn ở chế độ `read_only`.
- `active` (gửi thật) chỉ dùng trên lab hoặc staging đã được phép.
- `config.yaml`, file phiên `output/sessions/*.json` và báo cáo chứa cookie/token: **không commit, không chia sẻ**.

## Đọc kết quả
File `output/mythcrawl_report.xlsx` gồm 8 sheet:
1. **APIs**: Method, Path, Name (đường đi trên giao diện), request mẫu, cột *Found by* (Thuật toán / Weaver).
2. **Role matrix**: role nào gọi được API nào (`reached` / `reached_but_denied` / `not_reached`).
3. **BFLA candidates**: ứng viên lỗi phân quyền.
4. **UI map**: màn hình → thao tác → API.
5. **Raw requests**: mọi request kèm tag đã gắn.
6. **Accounts**: tóm tắt theo role.
7. **Coverage**: độ phủ bản đồ (JS/OpenAPI/route), từng vòng crawl, API mới nhờ AI, mục chưa phủ kèm lý do.
8. **Tag audit**: PASS/FAIL cùng chi tiết lỗi.

## Lệnh
| Lệnh | Việc |
|---|---|
| `mythcrawl` | Menu interactive |
| `mythcrawl init [--from f]` | Cấu hình từng bước, lưu YAML, chạy luôn |
| `mythcrawl scan -c config.yaml` | Chạy từ file (`--no-llm`, `--burp URL`, `--probe-ghosts`, `--headed`) |
| `mythcrawl scan -u URL -H "Authorization: Bearer ..."` | Quét nhanh 1 URL, gắn sẵn header phiên |
| `mythcrawl login -c f --role R` | Đăng nhập thủ công (SSO/MFA), lưu phiên |
| `mythcrawl weaver-mock` | Weaver giả lập để demo |
| `mythcrawl auth` | Lưu địa chỉ và key Weaver dùng chung |
| `python -m mythcrawl.lab.demo` | Demo trên app lab có sẵn |
| `mythcrawl guide` | Hướng dẫn này |
