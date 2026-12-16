# api-recon (UI API crawler v3.1.4): hướng dẫn cho người dùng

Skill `api-recon` của repo này là bản ui-api-crawler v3.1.4, thay cho bản api-recon cũ
(đọc tĩnh JS bundle + mock đăng nhập). Bản cũ đã bị bỏ hẳn: skill này cần tài khoản thật
của từng role và không còn phân tích JS tĩnh.

Đây là skill cho ScopeWeaver. Agent duyệt web đã đăng nhập theo từng role và thu thập
toàn bộ API mà giao diện gọi ra. Bản này giải quyết các vấn đề 1, 3, 4, 5, 6 trong báo cáo
"Các vấn đề cần giải quyết khi crawl API bằng ScopeWeaver".

| Vấn đề | Cách skill giải quyết |
|---|---|
| 1. BFS + DFS | Ledger `crawlstate.py` giữ hàng đợi BFS (toàn app) và stack DFS (bên trong luồng nhiều bước). Phần tử được sắp từ trên xuống, trái qua. Có chống lặp theo chữ ký màn hình; header/nav/footer và thẻ cùng loại được gộp; nhánh không còn sinh API mới thì bị đánh dấu cạn |
| 3. Chỉ sửa/xóa dữ liệu tự tạo | Có 3 lớp. (1) Sổ sở hữu tự động: lấy `id` từ response của mọi lệnh tạo thành công. (2) Chốt chặn trong trình duyệt: chặn DELETE/PUT/PATCH nhắm vào id không có trong sổ, và chặn mọi lệnh ghi khi đang thao tác sửa/xóa; request bị chặn vẫn được ghi lại để biết endpoint, nhưng không tới server. (3) Agent dùng `owncheck --pick` để chọn đúng dòng mình tạo; nếu chưa có thì tạo trước rồi mới sửa/xóa. Thao tác hàng loạt không bao giờ chạy. Lệnh ghi nào lọt qua sẽ bị phát hiện là vi phạm, và mọi thao tác sửa/xóa còn lại bị tắt |
| 4. Ghi luồng thất bại | Mọi hành động phải kết thúc bằng một kết luận. `failed_flows.jsonl` và `failed_summary.md` phân loại violation / failed / blocked / skipped / finding |
| 5. Logout sau cùng | Logout, đổi mật khẩu, xóa tài khoản đều bị hoãn tới cuối. Chỉ chạy 1 lần logout, và nó là thao tác cuối cùng. Nếu mất phiên giữa chừng thì tự đăng nhập lại (chốt chặn được cài lại theo) |
| 6. Nút không dùng được và phụ thuộc dữ liệu | Thang chẩn đoán 6 bước, `need` / `produce` / `consume`, mục tiêu phụ, hàng chờ tự đánh thức, lượt quét cuối. Nút xuất hiện muộn trên một trang đã biết vẫn được bổ sung vào |

Chưa thuộc phạm vi bản này: vấn đề 2 (CAPTCHA). Skill chỉ phát hiện CAPTCHA và ghi log.

## Cài đặt

Skill nằm sẵn trong repo tại `skills/api-recon/`; image copy nó vào `/app/skills/api-recon`,
và `docker-compose.yml` mount `./skills` đè lên nên sửa skill không cần build lại image:

```bash
docker compose restart artex
docker compose exec artex ls /app/skills/api-recon/scripts     # phải thấy crawlstate.py
docker compose exec artex playwright-cli --help | grep requests # phải có lệnh requests (playwright-cli >= 0.1.25)
```

`crawlstate.py` dùng `fcntl` nên chỉ chạy trong container Linux, không chạy trực tiếp trên Windows.

Trong System settings của ScopeWeaver, đặt số worker = 1 khi chạy task crawl.

## Tạo task (ô "test target and objectives")

```
Use the api-recon skill.

TARGET_URL  = http://localhost:3000/#/
SCOPE       = localhost:3000
ROLE        = admin
ROLE_RANK   = 0
ACCOUNT     = { email: admin@juice-sh.op, password: <mật khẩu> }
RUN_ID      = jshop-01
LAB         = yes
DESTRUCTIVE = late
LAB_CAPTCHA = deny
MAX_ACTIONS = 600
```

`DESTRUCTIVE` có 3 giá trị:
- `late` (mặc định): chỉ sửa/xoá dữ liệu do chính lần chạy tạo, có guard trong trình duyệt chặn phần còn lại.
- `free`: **chế độ đo độ phủ trên lab**, không chặn gì. Form sửa chạy ngay trong lúc crawl; nút xoá và thao tác hàng loạt chạy ở cuối (sau tất cả luồng khác), trên bất kỳ bản ghi nào. Chỉ dùng với lab reset được.
- `skip`: không sửa/xoá gì (môi trường thật).

Với role thấp hơn, tạo task mới: đổi `ROLE`, `ROLE_RANK`, `ACCOUNT` và thêm dòng
`REFERENCE = /app/data/exec-home/crawl/jshop-01/admin/state.json`.

## Kết quả

Kết quả nằm trong container tại `/app/data/exec-home/crawl/<RUN_ID>/<ROLE>/` (thư mục home của agent; agent không được ghi thẳng vào `/app/data`). Nếu `data/` được bind-mount thì trên máy bạn là `./data/exec-home/crawl/...`; nếu dùng volume (Windows) thì xem bằng `docker compose exec artex ls /app/data/exec-home/crawl`. Gồm:
`api_list.txt`, `api_list.xlsx` (danh sách API kèm tham số, cả tham số ẩn), `summary.md` (có mục Ownership và các API trả 5xx), `failed_summary.md`, `failed_flows.jsonl`,
`owned_resources.json`, `hidden_by_role.json` (chỉ có ở role thấp), và `req/` (request/response mẫu).

Sau mỗi lượt chạy, kiểm tra mục **Ownership** trong `summary.md`:
- `Write guard: verified`: chốt chặn trong trình duyệt hoạt động.
- `Ownership violations: 0`: không lệnh ghi nào chạm tới dữ liệu không phải của lần chạy.

## Đã kiểm thử

- **Trình duyệt thật** (playwright-cli 0.1.25 + Chrome) trên một app thử nghiệm có API thật,
  trong đó có sẵn 2 bản ghi "của người khác", một bản tên là "Production config (DO NOT DELETE)":
  - Crawl trọn từ login tới logout, bắt đủ 6 endpoint, gồm cả `PUT` và `DELETE`.
  - Log của server xác nhận chỉ có bản ghi do lần chạy tạo ra bị sửa/xóa. Hai bản ghi có sẵn không bị đụng tới.
  - 11/11 kiểm tra chốt chặn đạt: request thăm dò không tới server; `DELETE` và `PUT` vào dữ liệu người khác bị chặn ở trình duyệt; khi cố tình tắt chốt chặn và xóa nhầm, vi phạm bị phát hiện và các thao tác ghi tiếp theo bị khóa.
- 21/21 tình huống: logic chốt chặn bản JS (chạy trong trình duyệt) và bản Python (kiểm tra sau hành động) cho cùng kết quả.
- 24 test đơn vị cho ledger, cùng mô phỏng Juice Shop 2 role (admin, rồi customer có reference).
- Chưa chạy trong ScopeWeaver với Juice Shop thật. Ở lần đầu, cần xem `CS guard on` có báo
  `VERIFIED` trong container ScopeWeaver không, và planner có gọi skill không.

## Hai lưu ý thật khi chạy trong container

- Nếu `playwright-cli open` báo lỗi "Running as root without --no-sandbox", tạo file
  `.playwright/cli.config.json` với nội dung `{"browser":{"launchOptions":{"chromiumSandbox":false}}}`
  trong thư mục làm việc của worker.
- Sau khi reload, ref có thể có dạng `f1e13` thay vì `e13`. Đây là bình thường, skill đã xử lý được.

## Mới trong v3.1.4: không lọc gì, không chặn gì

- **Không lọc request nào của target**: file js, css, ảnh, font (ghi là `runtime-asset`) và socket.io
  đều vào danh sách. Asset không được tính là "API mới" khi engine tự học chọn hướng đi, nên tốc độ
  khám phá không bị lệch. Request ghi (POST/PUT/PATCH/DELETE) không bao giờ bị coi là asset, kể cả
  `DELETE /api/v1/vulns/attachments/swtest-upload.png`; đoạn path là tên file gộp thành `{id}`.
- **Nút chỉ hiện khi hover** (box 0×0, không có ref, ví dụ "Remove Member"): engine rê chuột lên dòng
  rồi bấm, không được thì bấm bằng DOM trong dòng. Xoá theo dòng chạy trước nút xoá cả màn hình.
- **Reset/wipe toàn bộ dữ liệu không bị chặn nữa**: "RESET DB", "Reset data", "Clear all data",
  初期化, mọi nút trên trang `/resetData.php`... chạy ở **cuối run**, sau mọi thao tác khác và trước
  logout, để không phá dữ liệu khi đang crawl. Wipe làm mất phiên thì run kết thúc.
  `init --block-system-reset` để bỏ qua, `--allow-system-reset` để chạy ngay khi gặp.
- **Xoá tài khoản** chạy ở chế độ free, là thao tác cuối cùng (sau logout + login lại).
  `init --keep-account` để giữ tài khoản. Nhớ tạo lại tài khoản trước run sau.
- Ở chế độ free agent không được bỏ qua lệnh xoá: thiếu dữ liệu thì tạo lại qua UI rồi xoá; bị
  từ chối thì hỏi operator. Màn hình mở ra khi agent xử lý GOAL được khôi phục bằng chính địa chỉ.

## Mới trong v3.1.3: làm trọn từng luồng, xoá từ trong ra ngoài

- Hộp thoại nối tiếp nhau (confirm → alert "Đã xoá" → ...) được xử lý lần lượt tới khi hết, không
  bỏ dở luồng. Alert thì đóng, prompt thì điền giá trị.
- Hộp xác nhận trong trang (modal có nút Delete / Yes / Confirm, hoặc mục Delete của menu dòng) do
  thao tác sửa/xoá mở ra được bấm ngay trong cùng bước.
- Xoá đã bấm + đã xác nhận mà không có request và nút vẫn còn: bấm lại bằng DOM click một lần.
- Phase late: sửa → xoá từ màn hình sâu nhất ra ngoài (vuln trước project chứa nó) → trên cùng một
  màn hình xoá các dòng trước, xoá cả bản ghi sau → bulk.

## Mới trong v3.1.2: prompt, thứ tự xoá, chặn reset DB

- Hộp `prompt()` (ví dụ sửa bình luận) được điền giá trị khi chấp nhận. Trước đây chấp nhận rỗng
  → app nhận "" → không gửi PUT.
- Phase late: sửa → xoá các hàng trong trang (icon xoá bình luận, file) → xoá cả bản ghi của trang
  ("Delete / Retract") → bulk. Trước đây xoá cả vuln trước nên các nút xoá con không còn.
- Nút/hộp thoại/route/goal reset hoặc wipe toàn bộ dữ liệu (`RESET DB`, `/system/reset`, `/seed`)
  không bao giờ chạy (`blocked_system`). Từ v3.1.4: chạy ở cuối run (xem trên).

## Mới trong v3.1.1: không bỏ sót việc còn lại trước phase terminal

- Thao tác xoá được ghi vào hàng đợi late *sau khi* phase late đã chạy (khi xử lý HELP, hoặc màn
  hình mở muộn) trước đây bị treo tới `done`. Giờ trước khi chạy action terminal, nếu hàng đợi
  late, hàng đợi crawl hoặc retry còn việc, engine quay lại một lần (crawl → final pass → late).
- Trong phase late, thao tác sửa của cùng màn hình chạy trước thao tác xoá.
- Nút sửa/xoá/icon của một hàng không còn (đã bị xoá trước đó, bị reset, role khác xoá): engine
  chạy lại form đã tạo loại dữ liệu đó (ưu tiên đúng loại, ví dụ "comment"), rồi thử lại nút đó.
  Mỗi action một lần, tối đa 12 lần mỗi run.

## Mới trong v3.1: đặt tên cho nút chỉ có icon

Snapshot accessibility không có tên cho nút chỉ có icon (thùng rác, bút chì, máy bay giấy, "x"),
nên v3.0 gộp mọi nút như vậy thành một action (`button|`): nút sửa/xoá/gửi bị gộp, nút xoá xuất
hiện sau khi upload bị coi là đã biết. v3.1 chạy một `eval` sau mỗi snapshot, đọc bằng chứng
trong DOM (handler `onclick`, test id, tooltip, class icon, ô nhập ngay bên cạnh) và đặt tên ổn
định như `delete attachment [icon]`, `edit comment [icon]`, `send comment [icon]`. Tên này dùng
cho phân loại (xoá → destructive, sửa → modify, gửi cạnh ô nhập → submit có điền form), gộp
anh em và tìm lại phần tử. Không có bằng chứng thì tên theo ngữ cảnh + vị trí trong hàng
(`icon comment (b) [icon]`), không bao giờ gộp chung nữa. Icon không rõ chức năng mà bật hộp
xác nhận thì nội dung hộp quyết định ("Delete ...?" → huỷ ngay, chạy lại ở phase late cùng các
thao tác xoá; xoá tài khoản/đăng xuất → luật terminal; còn lại → chấp nhận).

Đã thử: app giả lập vmplab9 (bình luận + đính kèm): v3.0 thiếu POST/PUT/DELETE comment và
DELETE attachment, v3.1 chạm đủ. Juice Shop: nút trừ/cộng/xoá trong giỏ, sửa/xoá địa chỉ, xoá
thẻ được tách đúng.

## Mới trong v3.0: engine crawl dẫn hướng theo độ phủ API

Thay DFS+BFS do AI điều khiển từng bước bằng một **engine tự chạy** (`CS run`). AI chỉ xử lý
những việc engine không làm được (`CS help`).

- **Đảo quyền điều khiển.** `CS run` tự chọn action, khôi phục màn hình, bấm, điền và gửi form,
  chọn option, trả lời hộp chọn file và hộp thoại xác nhận, ghi API, tự đăng nhập lại từ
  `auth.json`. Mỗi lượt gọi chạy tối đa `--seconds` (mặc định 270 giây), không tốn lượt suy
  nghĩ nào của model cho từng action. Mỗi action chỉ in một dòng nếu nó tìm được gì mới.
- **Recon từ JavaScript phía client.** Lần chạy đầu đọc các file JS trình duyệt đã tải:
  - chuỗi trông như API (`/api/…`, `/rest/…`, đường dẫn truyền vào `.get/.post/…`) trở thành
    **mục tiêu**, dùng để chấm điểm action;
  - route của SPA (`path: '…'`) mà chưa màn hình nào tới được thì được mở thẳng.
  API chỉ được tính khi một thao tác UI thật sự gửi nó. API bắt được trên trang không có link
  dẫn tới mang nhãn `runtime-hidden-route`, để khi đánh giá có thể tính riêng.
- **Chọn action bằng điểm số thay cho thứ tự cố định.** Điểm gồm: loại action từng sinh API
  (Thompson sampling), action nằm ngay trên màn hình hiện tại (khỏi restore), khớp với mục tiêu
  chưa bắt được, control chưa chạy lần nào, cộng thêm 15% lựa chọn ngẫu nhiên. Luồng nhiều bước
  vẫn chạy theo chiều sâu.
- **Bộ điền form.** Engine tự sinh giá trị hợp lệ theo tên trường: email, mật khẩu, thẻ,
  tháng/năm, số điện thoại, mã bưu chính, số lượng, ngày, URL, username, nội dung có marker
  `SWTEST-<run>-n`. Tự chọn option, tick checkbox, chọn radio, upload file mẫu, giải CAPTCHA
  phép tính khi `--lab-captcha allow`. Form bị báo lỗi validation thì thử lại một lần với giá trị khác.
- **Tự ghi dữ liệu đã tạo.** POST/PUT 2xx được ghi thành tài nguyên đã có (`produce`) và đánh
  thức các action đang chờ dữ liệu đó. Màn hình hiện marker của lần chạy được ưu tiên vì nó
  hiển thị dữ liệu vừa tạo.
- **HELP.** Việc engine không làm được (form không gửi được, nút không bật, đổi mật khẩu, mục
  tiêu API chưa ai chạm tới) được đưa vào danh sách HELP. Engine vẫn chạy tiếp các việc khác, và
  chỉ dừng hẳn trước pha logout nếu còn HELP. Action đơn giản bị lỗi thì được thử lại ở lượt
  quét cuối, không làm phiền AI.
- **Chế độ `free` (lab, `write_policy=lab_full`) không còn ràng buộc dữ liệu.** Sửa/xoá bản ghi
  bất kỳ, kể cả submit form đăng ký. Thứ tự vẫn được giữ để không tự khoá mình: xoá ở cuối,
  sau đó đổi mật khẩu (giữ nguyên mật khẩu cũ), logout, và xoá tài khoản chỉ khi bật
  `--allow-account-delete`. Form đăng nhập gặp giữa chừng bị bỏ qua để trình duyệt không bị
  chuyển sang tài khoản khác.
- **Sửa các lỗi từ lượt chạy ARTEX:**
  - `relogin` khôi phục cả sessionStorage (lỗi giỏ hàng NaN);
  - nút thanh công cụ không bị đưa vào hàng đợi lại trong flow;
  - `CS release` trả ledger ngay khi worker kết thúc, worker sau không phải chờ 4 phút.

## Mới trong v2.10

- **`CS auto` (autopilot):** ledger tự chạy các action đơn giản (bấm nút/link/phân trang) gồm next → restore → locate → click → harvest, mỗi action một dòng `AUTO …`, **không tốn lượt suy nghĩ của AI**. Gặp việc cần phán đoán (form, submit, flow, sửa/xoá, hint, không tìm thấy phần tử, MISMATCH, mất session, hộp thoại) thì dừng với `HANDOFF` và trả action đó cho AI. Thử trên Juice Shop: khoảng 5–17 giây/action thay vì khoảng 50 giây.
- **Bỏ file tĩnh khỏi danh sách API:** ngoài `.js/.css/ảnh/font` như trước, giờ bỏ thêm thư mục tài nguyên front-end (`/assets/`, `/static/`, `/i18n/`, `/_next/static/`…; chỉ với GET) và kênh realtime (`/socket.io/`, SockJS, HMR).

## Mới trong v2.9.2

- **`CS pw` tự xử lý hộp thoại phủ trang:** sau `open`/`goto`/`reload`, hộp thoại chào mừng/cookie/tour mở ra lúc tải trang được đóng bằng nút của chính nó (`OVERLAY closed after load: …`). Lệnh `click`/`fill`/… bị chặn vì `intercepts pointer events` sẽ tự đóng hộp thoại rồi thử lại một lần; nếu nút cần bấm nằm trong chính hộp thoại đó (vd nút đồng ý cookie) thì báo đã xong, không thử lại. Hết lỗi `Timeout 5000ms exceeded … intercepts pointer events` lúc mới mở trang.

## Mới trong v2.9.1

- **Lưới sản phẩm / thẻ:** khi hai thẻ cùng loại trên một màn hình mở ra cùng một màn hình (ví dụ cùng một hộp thoại chi tiết), các thẻ còn lại được bỏ qua ngay (`sibling`), kể cả khi màn hình đó lần đầu được mở bằng một loại nút khác. Trước đây mỗi thẻ sản phẩm vẫn bị bấm thử một lần.

## Mới trong v2.9

- **Hộp thoại phủ trang (welcome, tour, pop-up):** `restore` và `relogin` tự đóng hộp thoại mở ra sau khi tải trang bằng **nút đóng của chính nó** (không dùng Escape, vì Escape đóng mà app không nhớ, tải lại là hiện lại) rồi lưu lại `auth.json` để lần sau không hiện nữa. Trước đây hộp thoại che cả trang khỏi snapshot nên mọi `restore` đều `MISMATCH similarity≈0.1` và agent mất nhiều lượt dò lỗi. Lệnh mới `CS overlay` làm việc này theo yêu cầu.
- **`CS step`:** gộp `next` → `relogin`/`restore`/`direct` → snapshot mới → `locate` vào một lệnh; mỗi action chỉ còn 2 lượt gọi (step, rồi thực thi + harvest) thay vì 3–4.

## Mới trong v2.8

- **Một worker một ledger:** ARTEX có thể chạy nhiều worker cho cùng một task (mỗi worker một browser). Worker nào ghi ledger gần nhất giữ quyền điều khiển; worker khác nhận `BUSY`/`LEDGER BUSY` và phải kết thúc intent, không mở browser. Ledger im lặng quá 4 phút (đổi bằng `CRAWL_DRIVER_IDLE_SECS`) thì worker khác được tiếp quản.
- Form "API Crawling" của ARTEX giờ tạo task với `seedFirstIntent` (worker chạy skill ngay, giống "Dispatch first intent directly" của ScopeWeaver) và goal yêu cầu chạy api-recon.

## Mới trong v2.7

- **Target HTTPS:** `SCOPE` dạng `host:443` (hoặc `host:80`) giờ khớp với URL không ghi cổng (`https://host/...`). Trước đây mọi API của target HTTPS bị coi là ngoài scope, inventory rỗng.
- **Ledger theo session proxy:** `CS managed` in `RUN_ID=<project>-<session>` và `OUT=...`; hết cảnh 2 task cùng role ghi chung một `state.json`, và chạy lại project không còn "RESUME" vào ledger cũ đã xong. Các ledger khác của cùng project hiện ở dòng `PEER` (dùng làm `--reference` cho role thấp hơn).
- **Trình duyệt qua proxy HTTPS:** cấu hình trình duyệt bật `ignoreHTTPSErrors` (CA của proxy gắn tag không nằm trong trust store của Chromium). An toàn vì mitmdump và proxy ARTEX phía sau đều kiểm tra chứng chỉ thật của target.
- **Chính sách ghi:** `CS managed` in thêm `methods=`; `write_policy=lab_full` (project bật chế độ lab) cho mọi method. Khi login bị 403, báo đúng `METHOD /path` để người vận hành thêm vào danh sách POST.

## Mới trong v2.6: chế độ ARTEX managed crawl

Khi task được tạo từ form **API Crawling** (mô tả bắt đầu bằng `[ARTEX-MANAGED-CRAWL:<session>]`,
worker có biến `ARTEX_CRAWL_PROXY`), skill tự chuyển sang chế độ managed (SKILL.md §1.1):

- Cấu hình (`TARGET_URL`, `SCOPE`, `ROLE`, `ROLE_RANK`, `ACCOUNT`, `RUN_ID`, `WRITE_POLICY`) lấy từ khối
  cấu hình trong mô tả task; mật khẩu lấy bằng tool `list_task_credentials`, không nằm trong mô tả.
- Kết quả ghi vào `$HOME/crawl/<project>-<session proxy>/<ROLE>` (dòng `OUT=` của `CS managed`). Mỗi session proxy một ledger riêng, nên 2 tài khoản cùng role chạy song song hay chạy lại project không ghi đè lên nhau (từ v2.7).
- `CS managed` hỏi proxy gắn nhãn "bạn là ai" (account, role, target, chính sách ghi) — câu trả lời của
  proxy được tin hơn mô tả task.
- ARTEX 7: proxy crawl có xác thực (`ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1`). `CS pw -- open` tự tạo file cấu hình
  riêng (quyền 0600, trong `$HOME/pw-tmp/<hash session>`) chứa username `artex-crawl` và mật khẩu được cấp,
  truyền bằng `--config`, giống skill `playwright-cli` của ARTEX 7; `CS pw -- close` xoá file đó. Task crawl ARTEX 7
  không có khối cấu hình: skill lấy target, role, account, project từ danh tính proxy (`CS managed`).
- Mọi lệnh trình duyệt đi qua `CS pw -- <lệnh>`, tức `playwright-cli -s="$ARTEX_CRAWL_SESSION"` kèm cấu
  hình proxy, nên trình duyệt không bao giờ chạy ngoài proxy.
- Một task có thể chạy qua nhiều intent (mỗi intent một session trình duyệt mới). Khi đã có
  `state.json`, skill **không** `init` lại mà mở trình duyệt, `relogin`, `guard on` rồi chạy tiếp
  (áp dụng cho cả chế độ thường, SKILL.md §2 "Resume").
- Ở chế độ thường, mật khẩu cũng có thể để trong mục *Test accounts* của task; skill lấy bằng
  `list_task_credentials` khi mô tả chỉ ghi username.
- `WRITE_POLICY=read_only`: proxy chặn mọi lệnh ghi trừ các đường dẫn POST được duyệt; skill bấm mỗi form một lần
  để ghi nhận endpoint (proxy trả 403, không gì tới server) rồi đánh dấu `skipped_write_policy`.
  `lab_full` (project tạo với `--write-policy lab_full` và cả ARTEX lẫn operator bật `ARTEX_CRAWL_LAB_WRITES=1`):
  mọi method được chuyển tới target, crawl đầy đủ với `--destructive free` (chỉ cho lab reset được).

Phía người vận hành: xem `crawler-poc/README.md` (chỉ có ở bản repo kèm Crawl Console).

## Mới trong v2.5

- Sau khi logout (thao tác cuối), ledger chạy thêm một vòng **chưa đăng nhập** (sign-up, trang login) để lấy các API chỉ khách mới thấy. Tắt bằng `ANON_SWEEP: no`.
- Kiểm kê mọi `<form>` trên từng màn hình (method, action, tên tham số, kể cả input ẩn) và ghi tên tham số của mọi request.
- Xuất `api_list.xlsx` trực tiếp.
- Chấm độ phủ: `python3 <OUT>/cs.py --out <OUT> score --truth <file>`; file truth gồm các dòng `METHOD /path`.
- Thao tác bị bỏ dở được giao lại một lần; `mark done` bị từ chối với nút submit/sửa/xoá chưa harvest; link "Edit" là điều hướng; "Add"/"Remove" cùng URL không còn bị gộp.

## Mới trong v2.5 (sau lần chạy Juice Shop js-01)

- Tự nhận ra nút thanh công cụ/menu của SPA (lặp lại cùng chỗ trên 3+ màn hình khác URL) → chỉ bấm 1 lần, không làm phình hàng đợi; màn hình mở từ menu được tính độ sâu 1.
- Kiểm tra phiên đăng nhập bền hơn: nếu auth marker bị ẩn trong menu, ledger dùng các khoá đăng nhập trong cookie/localStorage ghi lại lúc `init` (tránh "SESSION LOST" giả và relogin liên tục).
- Khôi phục màn hình trên SPA: nhấn Escape đóng menu/drawer, reload khi chỉ đổi `#/route`, chờ thêm một nhịp nếu trang chưa vẽ xong.
- Hộp chọn file (file chooser) không còn làm kẹt trình duyệt: `init` tạo sẵn `tmp/swtest-upload.png` và `.pdf` để agent upload; nếu agent quên, ledger tự trả lời bằng file PNG.
- Link "Go to change password page" là điều hướng; mã dạng chữ+số dài (mã giảm giá, số đơn) được gộp thành `{id}`.
