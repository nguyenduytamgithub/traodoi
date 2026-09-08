# Cấp key offline — dành cho NDT

Công cụ cấp key nằm ở `tools/issue_license.py`, chạy bằng môi trường Python có
`cryptography==49.0.0`. Công cụ này và khóa ký riêng không thuộc bộ cài khách hàng.
App chỉ giữ khóa công khai để xác minh chữ ký.

Quy trình mỗi lần cấp:

1. Nhận mã máy 64 ký tự từ **Giới thiệu / Kích hoạt → Sao chép** của người dùng.
2. Chọn mã key, thời điểm bắt đầu và thời điểm hết hạn cụ thể. Hai thời điểm phải
   có múi giờ, ví dụ định dạng `YYYY-MM-DDTHH:MM:SS+07:00`. Không có mặc định
   cộng 30 ngày hoặc tự gia hạn từ lúc nhập.
3. Chạy `python -m tools.issue_license issue` với đủ `--private-key`, `--output`,
   `--key-id`, `--device-id`, `--issued-at`, `--expires-at`. File output phải mới;
   công cụ không ghi đè file đã có. Thời điểm cấp phải nằm trong hạn hiệu lực.
4. Chỉ chuyển file JSON đã ký cho người dùng. Họ chọn file hoặc dán nội dung rồi
   bấm **Kích hoạt**. App xác minh đúng máy, chữ ký và thời hạn trước khi lưu.

Giữ khóa ký riêng trong thư mục dành riêng cho chủ phát hành, ngoài repo, app,
build và dist. Sao lưu khóa đó ở nơi chủ phát hành quản lý. Không gửi file PEM
cho khách. Không chạy lại `init` để cấp key thông thường: một cặp khóa mới không
khớp khóa công khai đã tích hợp trong bản app đang phát hành.

Key đã nhập giữ nguyên thời điểm hết hạn khi nhập lại. Gia hạn là cấp một key
mới có thời điểm hết hạn được chọn rõ. Không đặt lại giờ dùng thử. Việc dùng
ngày giờ offline có giới hạn khi đồng hồ hệ điều hành bị cố ý thay đổi.

Fingerprint SHA-256 của khóa công khai trong bản này:
`302883c5eb7386fc00d18de839055d60f455bfd0fc7b9158b2a390e5b47b57bc`.
