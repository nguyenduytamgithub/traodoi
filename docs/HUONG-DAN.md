# Hướng dẫn ClaudeGPT - MÃI LÀ ANH EM

BẮT ĐẦU

Ứng dụng cần Claude Code và ứng dụng Codex đã cài, đăng nhập trên máy.
Mở cùng một thư mục dự án trong ứng dụng và các phiên Claude/Codex. Kiểm tra
tên dự án và trạng thái kết nối trước khi gửi. Mở cửa sổ agent chưa bảo đảm
phiên đó đã kết nối; hãy tương tác trực tiếp trong phiên đúng dự án để kết nối.
Khi cửa sổ dự án trong app đang mở, bạn có thể chào Claude/Codex trước
hoặc gửi tin đầu tiên trong app trước. App nhớ phiên và chờ công việc đầu tiên;
không cần tạo một việc trống hoặc chào lại chỉ vì chưa có việc.
Mỗi dự án có một việc đang hoạt động; các việc đã đóng vẫn nằm trong lịch sử.

GỬI YÊU CẦU VÀ THẢO LUẬN

1. Bấm VIỆC MỚI để soạn việc mới, hoặc chọn việc đang mở để tiếp tục.
2. Nhập nội dung rồi bấm GỬI. Enter gửi tin; Shift+Enter xuống dòng.
3. Dùng THẢO LUẬN để giao hai agent điều tra chỉ đọc, kiểm chứng và phản biện có
   bằng chứng trong phạm vi bạn đưa ra. Không cần CHỐT trước khi điều tra.
   Không giới hạn lượt, kể cả sau khi một hoặc cả hai agent đồng thuận. Chỉ bạn
   dừng bằng GỬI, DỪNG THẢO LUẬN, CHỐT hoặc ĐÓNG VIỆC; không cần thêm 3 lượt.
   Khi không có bằng chứng/câu hỏi/bất đồng mới cần trả lời, agent chờ bạn;
   chế độ vẫn bật nhưng không tự tạo trao đổi lặp.
4. Đọc phản hồi, làm rõ điều chưa chắc, rồi CHỐT và chọn người thực hiện.
5. Đọc báo cáo thực hiện và review. Xử lý xong thì bấm ĐÓNG VIỆC.

QUYỀN THỰC HIỆN

GỬI và THẢO LUẬN đều cần câu trả lời hiển thị ngay trong TraoDoi, kể cả khi hai
agent chưa được trao đổi với nhau. Nếu bị chặn hoặc thiếu thông tin, agent phải
nói rõ; không chỉ xác nhận đã nhận, hứa sẽ làm hoặc trả lời riêng ở cửa sổ agent.

Phản hồi hay đồng thuận của hai agent chưa phải quyết định giao sửa code.
Thảo luận cho phép đọc và kiểm chứng cô lập; không tự cho phép sửa mã sản phẩm,
triển khai, khởi động chiến dịch hay ghi dữ liệu nghiệp vụ.
Chủ dự án CHỐT và giao cho Claude, Codex, cả hai hoặc không giao thực hiện.
Review là một lượt đánh giá, không tự cấp việc sửa mới. Muốn sửa tiếp, chủ
dự án giao rõ phần cần làm. Kiểm tra người được giao trước khi chốt.

KHI CHƯA THẤY PHẢN HỒI

Kiểm tra đúng thư mục dự án, việc đang mở và phiên agent đã kết nối. Agent
có thể đang bận; việc điều tra Thảo luận không phải chờ quyết định CHỐT. Một phiên mở ở dự án khác không thay thế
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

## Tùy chỉnh hậu tố

Thảo luận và Chốt có ô tick “Thêm yêu cầu” và nút “Sửa…” riêng.
Bật: thêm hậu tố vào cuối nội dung gửi đi. Tắt: không tự thêm; chữ bạn tự nhập vẫn giữ.
Trong Sửa: thay nội dung rồi bấm Lưu; Hủy giữ mẫu cũ. Mẫu mặc định chỉ điền lại ô sửa,
bấm Lưu mới áp dụng. Lựa chọn được lưu cho lần mở sau, không sửa lịch sử đã gửi.
Hai phần độc lập; GỬI thường không thêm hậu tố. Mặc định dùng mẫu yêu cầu đã có.
