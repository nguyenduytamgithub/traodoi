# Cài dùng thử ClaudeGPT 2.0.0 — 02/10/2026

Chủ dự án đã cấp token bot và yêu cầu cài bản 2.0 để dùng thử. Lượt này không thay đổi mã sản phẩm hoặc build lại; cài đúng ứng viên đã nghiệm thu offline.

## Đã xác minh trực tiếp

- Setup SHA-256: `fb1d060750f28430ca5eeb2748eb82414cad8464b3916283f7ef0133910b9269`.
- Sao lưu trước nâng cấp: `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.0-20261002-233010`.
- Bản runtime 1.0.15 sao lưu được kiểm manifest toàn bộ. Sao lưu 428 tệp home (không sao chép khóa tạm và các backup lịch sử), cùng cấu hình Claude/Codex và shortcut. Mỗi tệp sao lưu có hash đối chiếu trong receipt cục bộ.
- Đóng đúng tiến trình GUI thuộc thư mục TraoDoi đã cài. Không đóng Claude, Codex hoặc chương trình dự án khác.
- Chạy chính `TraoDoi-Setup.exe /S`: **exit 0**.
- Runtime đã cài tại `%LOCALAPPDATA%/TraoDoi/app`: **2.0.0**, build `5aa075309ee8cc52944b697d`; `--exe-verify-runtime` exit 0.
- Đối chiếu 13 tệp lịch sử/hậu tố sau cài: **0 tệp thay đổi** so với sao lưu.
- Backup do installer tạo: `~/.traodoi/backups/install-20261002-233107-7cedde`.
- Đã mở lại GUI 2.0.0 đúng home thật và dự án đang dùng. Tiến trình Telegram là child của GUI, dùng EXE đã cài; không cài service/startup.
- API Telegram `getMe` xác nhận đúng bot chủ vừa tạo; `getWebhookInfo` xác nhận không có webhook cần thay thế. Token được nhập qua console không echo, lưu DPAPI theo tài khoản Windows; không nằm trong argv, nguồn, log hay tài liệu này. Bản token mã hóa tạm đã được xóa sau khi kiểm bản lưu chính.
- Worker thật đã nhận phản hồi Telegram, trạng thái `running`. Đây là bằng chứng kết nối API, chưa phải gửi/nhận công việc qua tài khoản chủ.

## Còn cần chủ thực hiện

Ghép tài khoản bằng mã 5 phút: gửi lệnh app cung cấp trong chat riêng với bot, sau đó bấm **TELEGRAM → Xác nhận tài khoản hiển thị và bật Telegram** trên máy. Mã không được lưu vào biên nhận này vì sẽ hết hạn. Nếu hết hạn, tạo mã mới trong app.

Tại thời điểm ghi biên nhận: bot đã cấu hình, quyền điều khiển vẫn **tắt**, chưa ghép owner/chat và chưa bật dự án nào. Không tự nhận người nhắn đầu tiên làm chủ.

Sau ghép, dùng `/menu`, chọn đúng dự án và thử đối đáp. Chưa xác minh Chat/Thảo luận/CHỐT từ điện thoại với Claude Desktop/Codex thật, vòng sửa/review thật hoặc mạng gián đoạn thật. Chưa cập nhật publisher/current, chưa tạo Release, chưa cập nhật DEMO public.

Nguồn/build và kiểm thử offline xem [biên nhận trước](2026-10-02-telegram-v2-offline.md). Bản 1.0.15 hiện là bản phục hồi đã sao lưu; bản đang cài đã chuyển sang 2.0.0 theo yêu cầu mới của chủ.
