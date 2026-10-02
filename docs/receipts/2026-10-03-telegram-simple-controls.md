# ClaudeGPT 2.0.1 — Telegram bằng nút bấm

Ngày 03/10/2026. Theo yêu cầu đơn giản hóa thao tác và quyền nâng cấp dùng thử đã giao.

## Phạm vi nguồn

- Sáu nút chính cố định: Thảo luận / CHỐT; Việc mới / Công việc; Hội thoại / Cấu hình.
- Tự mở dự án duy nhất đang cho phép và hội thoại hiện tại; đọc từ tin mới nhất. Cấu hình ít dùng đưa vào menu riêng.
- Theo góp ý tiếp của chủ, đưa Bạn / Claude / Codex lên đầu mỗi tin, giữ nhãn ở mọi phần khi chia tin dài; phân biệt báo cáo thực hiện/review.
- Giữ bản nháp khi PC đổi việc; Chat sau đổi đích phải xác nhận. Nút cũ, phiên cũ, xác nhận đã dùng và gửi chưa rõ kết quả vẫn bị chặn như trước.
- Giao thức agent, quyền CHỐT/review, lịch sử và cơ chế ghép tài khoản không đổi. Không phát hành DEMO/public hoặc publisher/current trong đợt này.

## Chứng cứ kiểm thử

- TDD trước sửa: 8/8 ca usability mới thất bại bằng assertion; log `.local-test/telegram-v2/usability-red-2.log`. Test dùng home riêng, core thật, chỉ giả HTTP boundary.
- Kiểm danh tính 2.0.1: `python -B -m unittest test_release_version` — 7 tests OK.
- Kiểm controller, review độc lập, full suite, Setup và runtime cuối: sẽ điền theo kết quả thực tế trước bàn giao.

## Build, cài đặt và chạy thật

Chưa ghi nhận hoàn tất tại thời điểm tạo biên nhận. Runtime trước nâng cấp được đối chiếu là 2.0.0 build `5aa075309ee8cc52944b697d`; bot đã ghép với chủ và worker đang chạy. Nâng cấp phải giữ nguyên token mã hóa/cấu hình ghép và byte lịch sử, có backup runtime trước thay.

## Giới hạn chứng cứ

Test core/dispatcher và Telegram API không chứng minh thao tác điện thoại hoặc khả năng đối đáp thực tế của Claude/Codex. Chỉ báo giao diện mới đã gửi khi outbox của worker thật nhận message_id từ Telegram. Nghiệm thu bố cục và thao tác trên điện thoại do chủ kiểm tiếp; không dùng việc thật làm fixture.
