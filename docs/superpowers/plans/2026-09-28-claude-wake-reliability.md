# Claude wake reliability — kế hoạch và biên bản kiểm chứng

> **For agentic workers:** Use `superpowers:executing-plans` to implement this plan task-by-task; keep this ledger current.

**Goal:** Không bỏ lỡ đánh thức Claude do tranh chấp state trên Windows hoặc REPORT của agent còn lại.

**Architecture:** Sửa tại vòng poll và hàm ghi atomic hiện có, không thêm dịch vụ hay dependency. REPORT có mốc đã đọc riêng trong cùng cursor JSON, được lưu cùng cursor message sau khi xuất nội dung thành công. Mốc message/decision và luật review giữ nguyên.

**Tech Stack:** Python 3.14, unittest, pathlib, JSON; CodeGraph để truy vết.

## Giới hạn

- Base `d679d380f5f488d2ab79b0e11094a3f3650aed70`; nhánh `codex/fix-claude-wake-reliability`.
- Chỉ mã nguồn + test + tài liệu kiểm chứng. Không build EXE, cài đặt, tăng version, push/phát hành hoặc chuyển bản vá sang DEMO.
- Không sửa `~/.claude/settings.json`, binary đã cài hoặc hook đang chạy. Mọi fixture nằm trong thư mục tạm.
- Không thay luật báo cáo một lần theo agent/trạng thái, không mở lại quyết định đã đọc, không biến REPORT thành quyền thực thi/chat/review mới.
- Test tái hiện phải thất bại trên mã cũ trước khi sửa production.

## 1. Tranh chấp state và lỗi hook

**Files:** `traodoi_bridge.py`, `traodoi.py`, `test_wake_reliability.py`, `test_hook_diagnostics.py`.

- [x] Kiểm tra branch/HEAD sạch; đọc bằng chứng PID 51780 và WinError 5 ở GUI. Lưu hash bốn file cài đặt/cấu hình cần bảo vệ trong `.local-test/wake-reliability/protected-before.json`.
- [x] Chạy baseline các test bridge/hook/review/decision: 92 test đạt.
- [x] RED: tiêm lỗi đọc trong lúc poll; lỗi kéo dài, hết timeout, lỗi không tạm thời; kiểm tra giữ/nhả lock; tiêm lỗi replace phục hồi và kéo dài.
- [x] RED: ngoại lệ ở waiter phải log và trả mã 2 kèm hướng dẫn join, không lộ nội dung lỗi riêng tư. Payload hỏng vẫn chỉ log an toàn vì không có định danh phiên đáng tin để đánh thức.
- [x] GREEN: thử lại tối đa 5 lần sau lỗi đọc tạm thời liên tiếp, theo interval hiện có (mặc định 2 giây); reset ngân sách khi poll thành công. Hết ngân sách/deadline phải ném lỗi để hook báo mã 2. Chỉ retry PermissionError, EACCES/EPERM/EAGAIN/EBUSY và Windows sharing/lock violations, không nuốt mọi OSError.
- [x] GREEN: replace retry tối đa 5 lần, cách 50 ms, trên cùng file tạm đã flush; nếu hết ngân sách giữ file cũ và dọn file tạm.

## 2. REPORT đánh thức và được đọc đúng một lần

**Files:** `traodoi_bridge.py`, `traodoi.py`, `test_wake_reliability.py`.

- [x] RED: quyết định giao cả hai, Claude đã needs_user; Codex needs_user/done vẫn đánh thức và nội dung xuất hiện khi join/read. REPORT của chính mình không đánh thức.
- [x] RED: peek và xuất nội dung thất bại không tiêu thụ báo cáo; join/read thành công tiêu thụ, lần sau không đánh thức lại. Báo cáo đến trong lúc xuất phải còn chưa đọc.
- [x] RED: không lấy báo cáo từ kênh khác; report không cấp metadata thực thi/chat mới; luật review và duplicate report vẫn giữ nguyên.
- [x] GREEN: khóa `report:<thread>` trong cursor hiện tại giữ số REPORT đã xem, riêng với số message. Dấu `:` không thể xuất hiện trong tên file thread Windows nên không trùng khóa thread hợp lệ. Không thêm khóa khi chưa có báo cáo để tương thích cursor cũ.
- [x] GREEN: `_unread_upto` tính message/decision/report từ cùng snapshot, lọc báo cáo từ agent đối diện với status needs_user/done. `_render_read` hiển thị báo cáo thông tin, không in lặp báo cáo đã hiện trong review; `_save_cursor` dùng atomic writer chung.

## 3. Kiểm chứng và bàn giao

- [x] Chạy targeted suite sau GREEN, lưu log RED/GREEN dưới `.local-test/wake-reliability`.
- [x] Chạy lệnh chuẩn `python -B -m unittest discover -p 'test_*.py'`, lưu exit code và log: 409 test đạt trên Python 3.14.5, exit 0. Không cần tách nhóm Tk hoặc bỏ qua test.
- [x] Kiểm diff, CodeGraph sync/query sau thay đổi, đối chiếu hash protected files (4/4 không đổi), rà soát quyền và ranh giới binding.
- [x] Bàn giao bằng commit có trailer `Co-Authored-By`, báo cáo tiếng Việt; giữ nhánh riêng chờ chủ dự án duyệt. Chưa chạy Claude thật/chưa build/cài.

## Kết quả

### TDD và rà soát

- `baseline.log`: 92 test đạt trên Python mặc định 3.13, trước khi sửa production.
- `red.log`: 25 test, 10 failure + 6 error ở nguồn cũ; tái hiện đọc/replace bị PermissionError, REPORT không wake/render và hook exception trả mã 0.
- `green-first.log`: phát hiện thiếu import `review_pending` trong bản vá đầu; đã sửa, không coi lượt này là GREEN.
- `green-targeted.log`: 136 test còn 1 failure ở queue Codex sau report của chính mình. `red-self-report.log` tái hiện độc lập: mốc 2 bị đẩy thành 3 bởi own report. Đã sửa để trả revision của sự kiện thật sự cần thông báo, không lấy tổng chiều dài lịch sử.
- `red-thread-read.log`: xác nhận `_channel_events` nuốt lỗi quyền đọc JSONL thành danh sách rỗng. `red-consumed-cursor.log`: xác nhận `_load_cursor` nuốt lỗi quyền đọc cursor thành `{}`, làm hiện lại report và quyền quyết định cũ. Đã thu hẹp catch ở cả hai, chỉ coi file chưa tồn tại là trạng thái mới; giữ nguyên cách xử lý JSON hỏng hiện có.
- `green-regressions.log`: 79 test đạt sau sửa thread-read và revision. `green-consumed-cursor.log`: test chống phát lại qua read/join đạt sau sửa `_load_cursor`.
- `final-targeted-py314.log`: **45 test đạt, Python 3.14.5**, gồm toàn bộ test mới, hook diagnostics và review follow-up; exit 0.
- `full-suite.log`: lượt toàn bộ ở bản vá trung gian trên Python 3.13 còn 1 failure/406 test về own-report revision, cùng lỗi đã tái hiện và sửa ở trên; không dùng làm kết quả cuối.
- `final-full-py314.log`: **409 test đạt trong 294.466 giây, Python 3.14.5, exit 0** trên nguồn cuối. Lệnh chuẩn của repo được chạy bằng đúng interpreter yêu cầu:

  ```powershell
  & 'D:\TraoDoi-Build-20260911\Python314\python.exe' -B -m unittest discover -p 'test_*.py'
  ```

  Log đầy đủ, exit code và danh mục các lệnh nằm trong `.local-test/wake-reliability/`; danh mục là `commands.md`. Thư mục bằng chứng được Git ignore, không chứa trong commit.
- Có test source hook chạy trong subprocess riêng: xác nhận đã vào trạng thái waiting trước khi gửi REPORT trên bus tạm, nhận exit 2, join đọc nội dung rồi hook kế tiếp exit 0. Đây không phải bằng chứng Claude Code desktop thật đã thức.
- Reviewer độc lập xác nhận hai lỗ hổng đọc JSONL/cursor bằng fixture; sau bản vá đã rà lại và không còn phát hiện cần xử lý trong đường gọi đã thay đổi. Lượt test riêng của reviewer không có exit code được thu lại, không dùng làm bằng chứng test đạt.

### Tương thích và giới hạn

- Không sửa `traodoi_review.py`, quy tắc cấp quyền quyết định, luật một report theo agent/trạng thái hoặc định dạng message cursor.
- Cursor cũ chưa có `report:<thread>`: report được coi là chưa đọc tới lần đọc thành công đầu tiên. Không thể suy ra việc đã đọc báo cáo trong bản cũ vốn chưa lưu mốc này. Không có migrator hoặc sửa dữ liệu hiện hành.
- Review đang chờ vẫn theo nghĩa vụ review cũ, dù đã xem báo cáo. Chỉ việc xem báo cáo không tự hoàn thành nghĩa vụ review.
- Hết retry hoặc lỗi ngoài nhóm tạm thời ở hook Stop/listen: log ngoại lệ, exit 2 và lệnh join không có `--bind`. Không tạo watcher/dịch vụ mới và không hứa listener sẽ sống qua mọi lỗi hệ thống.
- Hoàn thành kiểm chứng nguồn, chờ chủ dự án duyệt trước build/cài hoặc thử Claude thật. Phiên bản nguồn giữ 1.0.10; không đụng nhánh chính thức/DEMO hoặc remote.

### Vị trí thay đổi

- `traodoi_bridge.py:275`, `:314`: để lỗi I/O đọc thread/cursor đi tới retry thay vì giả lập không có tin/cursor rỗng.
- `traodoi_bridge.py:320`, `:350`: tách mốc report và trả đúng revision của sự kiện cần đánh thức.
- `traodoi_bridge.py:647`, `:825`: retry poll và atomic replace có giới hạn.
- `traodoi.py:1327`, `:1336`, `:1583`: bảo toàn cursor khi lỗi đọc, ghi atomic sau xuất thành công, hiển thị REPORT thông tin.
- `traodoi.py:1824`: lỗi waiter hợp lệ trả 2 kèm chẩn đoán và join thay vì 0.
- `test_wake_reliability.py`: 20 test mới; `test_hook_diagnostics.py:76`: nâng yêu cầu lỗi waiter phải trả 2, có join và không lộ exception text.
