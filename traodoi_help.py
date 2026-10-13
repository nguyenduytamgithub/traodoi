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

ĐÍNH TỆP VÀ DÁN ẢNH (MÁY TÍNH)

Bấm Thêm tệp… ở dưới ô soạn để chọn ảnh hoặc tệp. Hoặc sao chép ảnh/chụp màn
hình, đặt con trỏ trong ô soạn rồi Ctrl+V; có thể dùng nút Dán ảnh. Văn bản
Ctrl+V vẫn dán như trước. Chọn tên tệp trong danh sách rồi bấm Bỏ tệp để bỏ nhầm tệp.
Thêm mô tả yêu cầu, kiểm tra danh sách rồi GỬI hoặc THẢO LUẬN. CHỐT luôn cần
viết rõ lý do/phạm vi; ảnh không thay thế nội dung quyết định. Tệp nháp ở ô chat
và ô CHỐT được giữ riêng theo việc khi chuyển qua lại trong cửa sổ đang mở.

App lưu bản sao nên đổi/xóa tệp gốc sau khi đính không làm mất tệp đã gửi.
Tối đa 10 tệp/tin, 25 MiB/tệp, tổng 50 MiB. Claude và Codex nhận đường dẫn bản
sao để mở bằng công cụ đọc tệp/ảnh của từng agent. Chỉ thấy tên tệp chưa có
nghĩa là agent đã đọc nội dung; định dạng đặc biệt có thể cần công cụ riêng.
Trên Telegram, gửi ảnh hoặc tệp bằng nút kẹp giấy và bấm mũi tên gửi để bot nhận.
Bot giữ trong bản nháp; thêm lời mô tả, bấm Xem trước rồi Xác nhận để đưa vào việc.
Telegram nhận tối đa 20 MiB/tệp. Ảnh trong album được thêm dần vào cùng bản nháp.
Bấm CHỐT/Thảo luận trên bàn phím bot chỉ chọn chế độ; nút đó không gửi phần chữ
còn nằm trong ô nhập của Telegram. Bạn cần bấm mũi tên gửi phần chữ đó trước.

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
Sau ghép, bot tự hiện hội thoại đang xem trên PC nếu chỉ có một dự án được
phép đang mở; nhiều dự án thì bấm tên cần dùng. Nút chính nằm dưới ô nhập:
Chat, Thảo luận, CHỐT, Việc mới, Danh sách việc, Xem tin nhắn, Cấu hình. Nếu bị thu gọn,
bấm biểu tượng bàn phím cạnh ô nhập để mở lại; không cần gõ lệnh hằng ngày.
Bấm Chat rồi gõ và gửi bằng mũi tên Telegram là tin thường. Nếu đang có nháp,
chọn giữ hoặc hủy rõ ràng trước khi chuyển; không tự xóa nháp hoặc thu hồi
yêu cầu đã gửi. Thảo luận/Việc mới/CHỐT mở bản nháp nhiều phần.
Xem trước rồi xác nhận; CHỐT chọn phương án/người làm. Hủy để bỏ bản nháp.
Có thể gửi tệp .txt UTF-8 trong bản nháp. Xem tin nhắn hiện tin gần nhất,
có Cũ hơn/Mới hơn. Danh sách việc để chuyển việc; Cấu hình chứa dự án, hậu tố,
trạng thái và các tùy chọn ít dùng. Tin mới và báo cáo tự hiện trong bot.
Mỗi tin và mỗi phần tin dài ghi rõ Bạn / Claude / Codex, loại tin hoặc review.
Khi PC đổi việc, bot cập nhật phần đọc và yêu cầu xác nhận đích Chat đầu.
Nếu đang soạn, giữ bản nháp; bấm Hủy soạn và theo PC khi muốn bỏ nháp cũ.
Nút cũ có thể bị từ chối; xem trước lại, không bấm gửi lặp.
Máy, app và phiên agent phải đang chạy, có mạng; thu nhỏ được, ngủ/tắt máy
thì chưa thực thi. Telegram giữ update chưa nhận tối đa 24 giờ. Nếu kết quả
gửi chưa xác định, kiểm tra lịch sử và biên nhận trước khi gửi lại. Không có
dịch vụ tự khởi động hay thay đổi chế độ ngủ Windows.
Biên nhận ĐÃ LƯU chỉ là nội dung đã vào TraoDoi; hoàn tất công việc phải dựa
vào báo cáo thực hiện và review. Tắt Telegram ngay tại màn hình cấu hình.
'''
