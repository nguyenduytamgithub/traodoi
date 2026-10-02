# ClaudeGPT 2.0.1 / 2.0.2 — Telegram bằng nút bấm

Ngày 03/10/2026. Theo yêu cầu đơn giản hóa thao tác và quyền nâng cấp dùng thử đã giao.

## Phạm vi nguồn

- Bảy nút chính cuối theo góp ý tiếp của chủ: Chat / Thảo luận / CHỐT; Việc mới / Danh sách việc; Xem tin nhắn / Cấu hình. 2.0.1 có sáu nút; 2.0.2 thêm Chat và đổi tên hai nút khó hiểu. Nhãn cũ vẫn nhận để bàn phím đã gửi tiếp tục hoạt động.
- Tự mở dự án duy nhất đang cho phép và hội thoại hiện tại; đọc từ tin mới nhất. Cấu hình ít dùng đưa vào menu riêng.
- Theo góp ý tiếp của chủ, đưa Bạn / Claude / Codex lên đầu mỗi tin, giữ nhãn ở mọi phần khi chia tin dài; phân biệt báo cáo thực hiện/review.
- Giữ bản nháp khi PC đổi việc; Chat sau đổi đích phải xác nhận. Nút cũ, phiên cũ, xác nhận đã dùng và gửi chưa rõ kết quả vẫn bị chặn như trước.
- Giao thức agent, quyền CHỐT/review, lịch sử và cơ chế ghép tài khoản không đổi. Không phát hành DEMO/public hoặc publisher/current trong đợt này.

## Chứng cứ kiểm thử

- TDD trước sửa: 8/8 ca usability mới thất bại bằng assertion; log `.local-test/telegram-v2/usability-red-2.log`. Test dùng home riêng, core thật, chỉ giả HTTP boundary.
- Kiểm danh tính 2.0.1: `python -B -m unittest test_release_version` — 7 tests OK.
- Nguồn tính năng `8e342ad`, sửa sau review `5af2158dbecbe7f99425b1b9430d3fc591fc1884`; tài liệu/version/acceptance `66e9218`.
- Controller/đồng bộ/usability: `python -B -m unittest test_telegram_actions test_telegram_sync test_telegram_usability` — 46 tests OK, 49,750 giây.
- Review độc lập phát hiện F1: session 2.0.0 đã ghép chưa khởi tạo UI mới khi view không đổi; F2: Hội thoại chỉ mở panel mà không mở tin gần nhất. Cả hai có test RED trước và GREEN sau vá. Kiểm lại độc lập: 8 tests OK (8,825 giây), probe callback Hội thoại thực sự hiện tin/lịch sử, không sinh job, không phát lại khi sync. Không còn phát hiện cần xử lý trong phạm vi review.
- Full suite cuối: `python -B -m unittest discover -p 'test_*.py'` — **598 tests, OK (skipped=1)**, 619,100 giây, exit 0. Một ca symlink bỏ qua do Windows không cấp quyền tạo symlink; không sửa chính sách máy để vượt qua. Log `full-suite-2.0.1-final.log`, SHA-256 `399b08ad7b97ba7bcd04477aad41e6752c0241da9650c4aedffb4813263010d1`. Lượt trước bị ngắt để vá F1/F2 không được tính là nghiệm thu.
- `python -B accept_iterative_review_exe.py <runtime>/TraoDoi.exe` — 13 tests OK, 60,337 giây, đúng build bên dưới. Kiểm lệnh thật trên home tạm, không thay cho hành vi AI thật.

## Build, cài đặt và chạy thật

- Build exit 0 với Python 3.14.5 / Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12 đã ghim. Hai launcher tự kiểm manifest đạt; version resource 2.0.1.0.
- Runtime **2.0.1**, build **`746bdf74f41571a250528da4`**.
- Setup **11.554.865 bytes**, SHA-256 **`0e990c23959a4da553604488e553e52d508d051a4dbcaad0d04f420e39262fae`**. Biên nhận build `dist/exe/TraoDoi-Setup.build.json`.
- `accept_telegram_exe.py --runtime build/exe/TraoDoi.dist --setup dist/exe/TraoDoi-Setup.exe --previous-runtime <runtime đang cài 2.0.0> --output .local-test/telegram-v2/setup-acceptance-2.0.1`: PASS. Cài mới, GUI thực sự mở worker qua proxy loopback từ chối mạng, nâng 2.0.0→2.0.1, cài lại, giữ byte lịch sử/token mã hóa/cấu hình ghép; từ chối hạ bản và phục hồi runtime cũ/readback đạt. Script sao chép runtime cũ trước thử, mọi profile/home/app fixture đều tách riêng.
- Log build `build-2.0.1.log`, EXE `compiled-iterative-2.0.1.log`, Setup `setup-2.0.1.log` trong `.local-test/telegram-v2/`.

Máy thật đã cài 2.0.1: Setup exit 0; runtime tự kiểm đạt; 15 tệp lịch sử/tùy chọn/token mã hóa/cấu hình ghép không đổi. Backup 2.0.0 tại `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.1-20261003-004006` (528 tệp home, runtime đã kiểm). GUI PID 77528 đã mở đúng dự án.

## Phát hiện khi chạy thật và bản 2.0.2

GUI 2.0.1 có heartbeat nhưng không mở worker: `worker-launch` có attempts=3 dù lần worker trước đã chạy thành công và ghi heartbeat mới hơn. `ensure_worker` tính tổng lần mở thay vì lỗi liên tiếp. Vì vậy không coi cài thành công/test xanh là đã kết nối được. Kênh tạm được mở lại bằng lệnh worker có sẵn của EXE, không sửa/xóa token, lịch sử hoặc bộ đếm; đây không phải nghiệm thu auto-start.

Đang vá bộ đếm và tạo 2.0.2; phải có regression ở nguồn và fixture GUI EXE thật với bộ đếm cũ. Bằng chứng gói và cài cuối sẽ được bổ sung trước bàn giao.

## Giới hạn chứng cứ

Test core/dispatcher và Telegram API không chứng minh thao tác điện thoại hoặc khả năng đối đáp thực tế của Claude/Codex. Chỉ báo giao diện mới đã gửi khi outbox của worker thật nhận message_id từ Telegram. Nghiệm thu bố cục và thao tác trên điện thoại do chủ kiểm tiếp; không dùng việc thật làm fixture.
