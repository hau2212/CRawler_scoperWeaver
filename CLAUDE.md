# CLAUDE.md — luật chung cho mọi Claude làm trên repo này

Repo này được nhiều người làm song song, **mỗi người dùng một Claude riêng**. Các Claude không nói chuyện
được với nhau, nên **repo là nơi duy nhất để phối hợp**: mọi thứ cần biết phải nằm trong file, không nằm trong
trí nhớ của một phiên chat. Đọc hết file này trước khi làm bất cứ việc gì.

## 1. Dự án là gì
MythCrawl: công cụ tự động crawl API cho pre-assessment. Đầu vào: URL + tài khoản theo role. Đầu ra: danh sách
API + request mẫu của từng role, **mọi request đều mang tag đúng**, kèm báo cáo độ phủ.
- Kế hoạch tổng: `docs/PLAN.md` · Quyết định kiến trúc: `docs/DECISIONS.md` · Kiến trúc & module: `docs/ARCHITECTURE.md`
- Bảng việc: `docs/tasks/` (mỗi việc một file `T-xx-*.md`)

## 2. Quy trình bắt buộc cho mỗi phiên làm việc
1. `git fetch origin && git checkout main && git pull` rồi đọc `docs/tasks/README.md` để xem việc nào đang trống.
2. **Nhận việc**: chỉ nhận task có `status: todo` và chưa có `owner`. Sửa front-matter của file task thành
   `status: in_progress`, `owner: <tên người>`, `branch: feat/T-xx-...`, commit **chỉ file đó** lên `main` và push ngay
   (đây là "khóa" việc; ai push trước người đó giữ). Nếu push bị từ chối vì người khác vừa sửa → pull, kiểm tra lại.
3. Làm trên nhánh `feat/T-xx-<mô-tả-ngắn>` tạo từ `main`. Không commit thẳng code lên `main`.
4. **Trước khi kết thúc phiên** (kể cả khi chưa xong): ghi vào mục `## Nhật ký` của file task — đã làm gì, còn
   dở gì, bước tiếp theo, lệnh để chạy lại. Commit + push nhánh. Claude của người khác sẽ đọc đúng chỗ này để làm tiếp.
5. Xong: mở PR vào `main` theo template, CI phải xanh, đổi `status: review`. Người khác review (hoặc chạy `/code-review`).
   Merge xong → `status: done`.

## 3. Luật để không giẫm chân nhau
- Mỗi task ghi rõ **file được sửa** trong front-matter `touches:`. Chỉ sửa ngoài danh sách đó khi thật cần, và ghi
  lý do trong PR. Hai task đang `in_progress` không nên cùng `touches` một file — nếu buộc phải, báo trong Nhật ký của cả hai.
- `mythcrawl/models.py` và `mythcrawl/config.py` là **hợp đồng dữ liệu chung**: chỉ được **thêm** field có giá trị
  mặc định, không đổi tên/xóa field. Thay đổi phá vỡ phải có mục mới trong `docs/DECISIONS.md` trước.
- Không đổi thứ tự/tên các sheet Excel đang có; sheet mới thêm vào cuối.
- Mỗi tính năng mới phải có test (dùng lab `mythcrawl/lab/server.py`, mở rộng lab nếu cần màn hình mới).
- Tài liệu và thông điệp cho người dùng viết tiếng Việt; tên biến/hàm và comment code tiếng Anh.

## 4. Lệnh hay dùng
```bash
pip install -e ".[dev]" && playwright install chromium   # cài
mythcrawl                                                 # menu interactive (hướng dẫn: mythcrawl guide, docs/HUONG_DAN.md)
pytest -q                                                 # toàn bộ test (~4-5 phút, có Playwright thật)
mythcrawl demo                                            # demo end-to-end trên app lab (2 role)
mythcrawl demo --burp http://127.0.0.1:8080               # demo, đẩy traffic đã gắn tag vào Burp
mythcrawl scan -c config.yaml --no-llm                    # chạy thật (CLI)
cd deploy && docker compose up -d                         # bộ đầy đủ: ScopeWeaver làm não + MythCrawl MCP + cổng role
```

## 5. Nguyên tắc kỹ thuật không được phá
- **Cổng = danh tính role** (`mythcrawl/serve/egress.py`): mọi request của role đi qua cổng mitmproxy của role đó;
  request ghi chỉ được gửi qua `send_held_request` (ScopeWeaver bắt người duyệt). Không thêm tool gửi request bỏ qua hai điều này.
- **Tag do hạ tầng gắn, không do AI/agent gắn**: `NetworkCaptureManager._handle_route` ghi đè header tag trên mọi
  request trong scope; `service_workers="block"` để không request nào đi vòng. Tag audit (sheet "Tag audit") phải PASS.
- **Mật khẩu/token không đưa cho LLM**: đăng nhập bằng script (`BrowserDriver.perform_login`), hoặc header/cookie
  phiên do route guard gắn (chỉ host trong scope), hoặc phiên lưu từ `mythcrawl login`.
- Hướng dẫn người dùng nằm ở `mythcrawl/guide.py`; khi đổi tính năng, cập nhật ở đó rồi `mythcrawl guide --export docs/HUONG_DAN.md`.
- **An toàn dữ liệu**: mặc định `write_mode: capture_only` (request ghi bị giữ lại, trả Virtual 200). Không bấm
  logout, không gọi thử API phá hủy.
- **Độ phủ đo được**: mọi API trong bản đồ (JS/OpenAPI/route) chưa gọi tới phải xuất hiện trong sheet "Coverage"
  kèm lý do.
- Không commit `config.yaml`, mật khẩu, token, file output (`.gitignore` đã chặn).
