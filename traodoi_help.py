"""Local, read-only community help. No activation or runtime initialization."""

HELP_TEXT = '''BẮT ĐẦU

Ứng dụng cần Claude Code và ứng dụng Codex đã cài, đăng nhập trên máy.
Mở cùng một thư mục dự án trong ứng dụng và các phiên Claude/Codex. Kiểm tra
tên dự án và trạng thái kết nối trước khi gửi. Mở cửa sổ agent chưa bảo đảm
phiên đó đã kết nối; hãy tương tác trực tiếp trong phiên đúng dự án để kết nối.
Mỗi dự án có một việc đang hoạt động; các việc đã đóng vẫn nằm trong lịch sử.

GỬI YÊU CẦU VÀ THẢO LUẬN

1. Bấm VIỆC MỚI để soạn việc mới, hoặc chọn việc đang mở để tiếp tục.
2. Nhập nội dung rồi bấm GỬI. Enter gửi tin; Shift+Enter xuống dòng.
3. Dùng THẢO LUẬN để hai agent cùng bàn phương án. GỬI dừng chế độ thảo luận.
4. Đọc phản hồi, làm rõ điều chưa chắc, rồi CHỐT và chọn người thực hiện.
5. Đọc báo cáo thực hiện và review. Xử lý xong thì bấm ĐÓNG VIỆC.

QUYỀN THỰC HIỆN

Phản hồi hay đồng thuận của hai agent chưa phải quyết định giao sửa code.
Chủ dự án CHỐT và giao cho Claude, Codex, cả hai hoặc không giao thực hiện.
CHỐT mới có vòng thực hiện, review chéo và sửa trong phạm vi đã giao đến khi
kết quả hiện tại được đủ reviewer đánh giá đạt. Khi cần quyền hoặc thông tin
của chủ, app hiện CẦN CHỦ DỰ ÁN. Review không tự mở rộng phạm vi.

KHI CHƯA THẤY PHẢN HỒI

Kiểm tra đúng thư mục dự án, việc đang mở và phiên agent đã kết nối. Agent
có thể đang bận; Thảo luận cho phép điều tra chỉ đọc trước CHỐT. Một phiên mở ở dự án khác không thay thế
phiên của dự án này. Nếu vừa cài đặt, đóng và mở lại các phiên Claude đang chạy.
Nếu đang xem việc đã đóng, chọn việc đang mở hoặc dùng MỞ LẠI để tiếp tục.
Không gửi lặp chỉ vì chưa thấy thành công; kiểm tra lịch sử trước.

CẬP NHẬT VÀ LỊCH SỬ

Kiểm tra số phiên bản trên đầu cửa sổ. Mở GIỚI THIỆU để sao chép thông tin
phiên bản khi cần hỗ trợ. Lưu nội dung đang gõ, đóng ứng dụng rồi chạy bộ cài
mới từ nguồn NDT. Bộ cài giữ lịch sử và cấu hình kết nối của tài khoản hiện tại.
Không xóa thư mục dữ liệu để xử lý lỗi; giữ lại thông báo lỗi để được hỗ trợ.

LIÊN HỆ

Phát triển và phát hành bởi NDT. Facebook: nguyenduytam3397.
Ứng dụng kết nối các phiên Claude và Codex của bạn; không cung cấp tài khoản
hay thay đổi hạn mức của các dịch vụ đó. Các thư viện đi kèm giữ thông tin
giấy phép riêng trong THIRD-PARTY-NOTICES.txt của bộ cài.

HẬU TỐ YÊU CẦU

Thảo luận và Chốt có ô tick “Thêm yêu cầu” và nút “Sửa…” riêng.
Bật: thêm hậu tố vào cuối nội dung gửi đi. Tắt: không tự thêm; chữ bạn tự nhập vẫn giữ.
Trong Sửa: thay nội dung rồi bấm Lưu; Hủy giữ mẫu cũ. Mẫu mặc định chỉ điền lại ô sửa,
bấm Lưu mới áp dụng. Lựa chọn được lưu cho lần mở sau, không sửa lịch sử đã gửi.
Hai phần độc lập; GỬI thường không thêm hậu tố. Mặc định dùng mẫu yêu cầu đã có.

TELEGRAM (TÙY CHỌN TỪ BẢN 2)

Bấm TELEGRAM trên máy. Tạo bot riêng bằng @BotFather, nhập token tại màn hình
cấu hình, rồi bấm Kiểm tra và lưu. Token được mã hóa theo tài khoản Windows;
không dán token vào chat hoặc gửi người khác.
Tạo mã ghép, gửi đúng lệnh /start vào bot trong cuộc trò chuyện riêng. Quay lại
máy, đối chiếu tài khoản đang chờ và xác nhận. Chỉ bật các dự án bạn cần dùng.
Trên điện thoại gửi /menu, chọn dự án và việc. Tin thường là Chat; các nút
Thảo luận, Việc mới, CHỐT mở bản nháp nhiều phần. Xem trước và xác nhận CHỐT
sau khi chọn phương án/người làm. Có thể gửi tệp .txt UTF-8 trong bản nháp.
Lịch sử, trạng thái, báo cáo và hậu tố dùng chung với GUI. Nút cũ sau khi đổi
việc có thể bị từ chối: chọn lại đúng việc, không bấm gửi lặp.
Máy, app và phiên agent phải đang chạy, có mạng; thu nhỏ được, ngủ/tắt máy
thì chưa thực thi. Telegram giữ update chưa nhận tối đa 24 giờ. Nếu kết quả
gửi chưa xác định, kiểm tra lịch sử và biên nhận trước khi gửi lại. Không có
dịch vụ tự khởi động hay thay đổi chế độ ngủ Windows.
Biên nhận ĐÃ LƯU chỉ là nội dung đã vào TraoDoi; hoàn tất công việc phải dựa
vào báo cáo thực hiện và review. Tắt Telegram ngay tại màn hình cấu hình.
'''
