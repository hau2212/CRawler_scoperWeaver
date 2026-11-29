# Kế hoạch task đầu — công cụ crawl API cho pre-assessment

Hướng đã chọn (xem `DECISIONS.md` D-001): **MythCrawl là engine tất định, ARTEX là điều phối**, tag gắn ở tầng
route của trình duyệt rồi đi qua Burp. Làm theo kiểu *demo trước, chỉnh sau*: mỗi giai đoạn đều chạy được end-to-end.

| Giai đoạn | Mục tiêu | Task | Kết quả để kiểm tra |
|---|---|---|---|
| 1. Tag + Burp | Mọi request trong scope mang đúng tag, đi qua Burp | T-01 ✅, T-03, T-09 | Sheet "Tag audit" PASS; Burp HTTP history có tag |
| 2. Request ghi | Không mất API ở bước sau của wizard; request bị giữ vẫn vào Burp | T-03, T-08 | Wizard đi tới bước cuối trên staging |
| 3. Độ phủ | Crawl → so với bản đồ → đi tiếp tới khi hết | T-02 ✅, T-04, T-05 | Sheet "Coverage": % bản đồ đã phủ, mọi mục thiếu có lý do |
| 4. ARTEX + đo | ARTEX gọi MythCrawl như một skill; số liệu cho tiêu chí 40% | T-06, T-07, T-11 | Benchmark crAPI/VAmPI: % API tìm được |

Việc đang chờ mentor trả lời: xem `DECISIONS.md` mục "Câu hỏi mở".

## Demo hiện có (giai đoạn 1 + 3 bản đầu)
```bash
python -m mythcrawl.lab.demo                    # app lab 2 role, in kết quả tag audit + độ phủ
python -m mythcrawl.lab.demo --burp http://127.0.0.1:8080
```
Demo chứng minh: (1) tag đúng ở cả phía crawler lẫn phía server; (2) màn hình chỉ có trong bảng router JS (không
có nút nào dẫn tới) vẫn được crawl ở vòng 2; (3) API chỉ có trong JS được liệt kê kèm lý do, hoặc gọi thử với `--probe-ghosts`.
