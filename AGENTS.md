# Ghi nhớ khi bảo trì

## Tin đánh thức Codex và lỗi cuộn

Trước khi sửa `queue_codex_once`, cơ chế wake, hoặc đóng gói/nâng cấp bridge,
đọc [hồ sơ lỗi cuộn ngày 2026-10-21](docs/diagnostics/2026-10-21-codex-wake-scroll.md).

- Giữ tin `[TRAODOI_WAKE]` hiển thị trong Codex ngắn. Không nhúng lại toàn bộ
  hướng dẫn giao thức vào `codex queue --message`.
- Giữ đầy đủ hướng dẫn trong tệp UTF-8 có tên theo SHA256 nội dung; ghi thành
  công trước khi queue, và giữ tệp của các wake cũ còn có thể được xử lý.
- Giữ chống gửi trùng, snapshot, binding và ranh giới quyền như trước. Không
  chữa lỗi cuộn bằng cách reset cursor, phát lại tin hay chuyển session.
- Chạy các test được ghi trong hồ sơ khi thay đổi phần này. Không kết luận
  lỗi cuộn thật đã hết chỉ dựa trên unit test hoặc mô hình giao diện cô lập.
