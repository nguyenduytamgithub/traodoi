"""Offline help content, shared by the app and distribution documentation."""

HELP_TEXT = '''BẮT ĐẦU

Mở đúng thư mục dự án trong ứng dụng và trong các cửa sổ Claude/Codex. Kiểm tra
tên dự án và trạng thái kết nối trước khi gửi yêu cầu. Mỗi dự án có một việc
đang hoạt động; các việc đã đóng vẫn nằm trong lịch sử để xem lại.

GỬI YÊU CẦU VÀ THẢO LUẬN

1. Bấm VIỆC MỚI để soạn việc mới, hoặc chọn việc đang mở để tiếp tục.
2. Nhập nội dung rồi bấm GỬI. Enter gửi tin; Shift+Enter xuống dòng.
3. Dùng THẢO LUẬN khi muốn hai agent trao đổi về phương án. GỬI đưa cuộc trao
   đổi về yêu cầu của chủ dự án.
4. Đọc phản hồi, làm rõ điều chưa chắc, rồi CHỐT và chọn người thực hiện.
5. Đọc báo cáo thực hiện và review. Khi đã xử lý xong, bấm ĐÓNG VIỆC.

QUYỀN THỰC HIỆN

Phản hồi hay đồng thuận của hai agent chưa phải quyết định giao sửa code.
Chủ dự án CHỐT và giao cho Claude, Codex, cả hai hoặc không giao thực hiện.
Review sau báo cáo là một lượt đánh giá; kết quả review không tự cấp việc sửa
mới. Nếu cần sửa tiếp, chủ dự án giao rõ phần cần làm.

KHI CHƯA THẤY PHẢN HỒI

Kiểm tra đúng dự án, đúng việc đang mở và đúng cửa sổ agent đã kết nối. Agent
có thể đang xử lý việc được giao hoặc chờ quyết định. Cửa sổ agent cũ, ứng dụng
đã đóng hay một bản xem trước lịch sử không thay thế kết nối đang hoạt động.
Nếu đang xem việc đã đóng, chọn việc đang mở hoặc dùng MỞ LẠI khi cần tiếp tục.
Không gửi lặp một bài chỉ vì chưa thấy thông báo thành công; kiểm tra lịch sử.

48 GIỜ DÙNG THỬ

Dùng thử cộng dồn 48 giờ ứng dụng mở khi máy thức. Để không, thu nhỏ, chuyển
sang ứng dụng khác hoặc để agent chạy vẫn tính. Máy ngủ/hibernate không tính.
Nhiều cửa sổ hoặc tài khoản Windows mở đồng thời chỉ tính một lần thời gian
chung. Đóng Help không dừng tính giờ nếu cửa sổ ứng dụng vẫn còn mở. Khi đóng
hết cửa sổ ứng dụng, bộ đếm ngừng; lần mở sau tiếp tục số giờ đã dùng.

Ứng dụng lưu mốc mỗi 5 giây và khi mở/đóng cửa sổ. Nếu bị tắt đột ngột, ứng
dụng giữ mốc đã lưu gần nhất và không đoán thêm thời gian sau khi đã dừng.

CÀI LẠI VÀ ĐỔI TÀI KHOẢN

Cài lại, nâng cấp hoặc đổi thư mục cài trên cùng Windows giữ số giờ cũ. Sổ
chung nằm ngoài thư mục ứng dụng; bản đối chiếu của tài khoản hỗ trợ phục hồi
khi thiếu một bản. Đổi tên hiển thị hoặc thư mục dự án không tạo 48 giờ mới.
Nếu sổ hỏng, mất quyền truy cập hoặc mã máy thay đổi, ứng dụng báo cần xử lý
và giữ dữ liệu. Không xóa sổ để sửa lỗi; liên hệ NDT nếu cần hỗ trợ.

KÍCH HOẠT VÀ HẾT HẠN

Mở GIỚI THIỆU / KÍCH HOẠT để xem thời gian còn lại, sao chép mã máy và nhập
key NDT cấp. Key dùng offline, gắn với đúng máy và có ngày hết hạn ghi rõ.
Nhập lại cùng key không cộng thêm thời hạn. Key của máy khác hoặc key bị sửa
sẽ bị từ chối. Liên hệ Facebook nguyenduytam3397 để được hỗ trợ.

Khi hết hạn, ứng dụng chặn yêu cầu, quyết định và lượt thảo luận mới. Bạn vẫn
đọc lịch sử, xem hướng dẫn, nhập key hoặc đóng ứng dụng. Phản hồi và báo cáo
đã được cấp quyền trước hạn được lưu nốt đúng phạm vi đã giao.

GIỚI HẠN CỦA BẢN OFFLINE

Sổ local hỗ trợ cài lại thông thường. Nó không bảo đảm giữ lịch sử nếu toàn bộ
bản lưu bị cố ý xóa, Windows được cài mới, máy được phục hồi từ snapshot cũ
hoặc chương trình bị sửa. Key theo ngày có giới hạn khi đồng hồ máy bị chỉnh.
Các thư viện đi kèm giữ giấy phép riêng, được ghi trong THIRD-PARTY-NOTICES.
'''
