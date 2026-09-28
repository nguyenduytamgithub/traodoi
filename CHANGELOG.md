# Thay đổi phiên bản

## DEMO 0.0.11 — 2026-09-28

- Đồng bộ bản vá đánh thức Claude từ chính thức 1.0.11: thử lại lỗi đọc trạng thái tạm thời và báo rõ lỗi listener kéo dài.
- Báo cáo `needs_user` hoặc `done` của agent còn lại được thông báo một lần, không cấp thêm quyền thực thi.
- Giữ kiểm tra hạn DEMO khi bắt đầu, sau chờ, trước lưu biên nhận và trước recovery wake khi gặp lỗi.

## 0.0.10 — 2026-09-27

- Thảo luận và Chốt có ô bật/tắt yêu cầu riêng, cùng nút Sửa để tùy chỉnh hậu tố.
- Lưu lựa chọn và nội dung cho lần mở sau; Hủy giữ mẫu cũ, Mẫu mặc định khôi phục trong ô sửa.
- Giữ nội dung trao đổi và người được giao việc; không tự chèn lặp hậu tố, không thêm khi tắt.


## DEMO 0.0.9 — 2026-09-25

- Đồng bộ các bản vá chung đến chính thức 1.0.9: giữ đúng phiên Claude khi làm việc trong Git worktree, nhận tin đến giữa lượt và không đánh thức lặp cùng một tin.
- Nhật ký hook có lý do thoát, khóa và lỗi; không lưu nội dung prompt/trao đổi.
- Nút THẢO LUẬN thêm nguyên khối YÊU CẦU đúng một lần, giữ nội dung trao đổi.
- Bộ cài phân biệt lỗi khởi chạy thành phần với app còn mở; giữ lịch sử và cấu hình.
- Giữ các kiểm tra hạn DEMO; 0.0.9 có 48 giờ riêng, cài lại cùng bản không reset. [Bằng chứng](docs/releases/0.0.9.md).

## DEMO 0.0.5 — 2026-09-16

- Sửa thứ tự chào agent/gửi tin đầu tiên như chính thức 1.0.5: nhớ phiên trong app đang mở dù chưa có việc, Claude chờ được tin đầu tiên.
- Hiện “ĐÃ NHỚ, CHỜ VIỆC”; giữ đúng dự án/phiên và dừng khi chuyển sang phiên tự động.
- Giữ kiểm hạn lúc ghi phiên, trong lúc chờ và trước khi đánh thức. 0.0.5 có lượt 48 giờ mới; cài lại cùng bản không reset.
- Giữ lịch sử, entry trial cũ và các bản vá 0.0.4. [Bằng chứng](docs/releases/0.0.5.md).

## DEMO 0.0.4 — prerelease cài thử ngày 2026-09-16

- Giữ nguyên lịch sử/quyền review khi thay việc thất bại; đồng bộ với báo cáo đến đồng thời (cùng bản vá chính thức 1.0.4).
- Kiểm tra hạn ngay trước khi đánh thức/bind agent; từ chối không làm mất lượt đánh thức khi khôi phục.
- Giữ đúng đầu ra EXE khi xem lịch sử sau hết hạn; báo đúng nguyên nhân không lưu/đọc được giờ và mã hỗ trợ.
- 48 giờ mở app cộng dồn cho từng phiên bản; không tính lúc đóng app hoặc máy ngủ/tắt.
- Cài lại cùng phiên bản giữ hạn; phiên bản DEMO mới được 48 giờ riêng.
- Hiện thời gian còn lại, thông báo hết hạn và liên hệ NDT; giữ lịch sử và kết quả công việc đã giao.
- Lưu trạng thái theo tài khoản Windows bằng file riêng và HKCU riêng của app, bảo vệ DPAPI; không có server/key/framework, service hoặc tác vụ định kỳ.
- Bản chính thức 1.x tiếp tục không giới hạn giờ. Nghiệm thu và giới hạn bằng chứng tại `docs/releases/0.0.4.md`.

## DEMO 0.0.3 — 2026-09-16

- Tách kênh DEMO `0.x.x`, nhánh nguồn private và trang tải riêng.
- Ghi DEMO trên app/bộ cài; tên tải về `TraoDoi-Demo-Setup.exe`.
- Giữ tính năng bản chính thức 1.0.3; không có giới hạn giờ hoặc kích hoạt.
- Dùng chung dữ liệu/shortcut để nâng lên bản chính thức; giữ chặn hạ từ 1.x.x về 0.x.x.
- Đã kiểm tra bộ cài cuối và tải lại cả hai kênh công khai; xem [bằng chứng phát hành](docs/releases/0.0.3.md).

## 1.0.3 — 2026-09-16

- Tên hiển thị **ClaudeGPT - MÃI LÀ ANH EM**, thông tin NDT và liên hệ hỗ trợ.
- Hướng dẫn trong ứng dụng; Giới thiệu giữ số phiên bản, mã build và sao chép thông tin hỗ trợ.
- Tên file, đường dẫn dữ liệu và giao thức TraoDoi giữ nguyên. Shortcut cũ chỉ được thay sau khi xác minh đúng target/home và có backup.
- Kèm hướng dẫn cài/sử dụng và thông tin thư viện. Không mang cơ chế dùng thử, mã máy, khóa kích hoạt hay thư viện crypto từ nhánh thử nghiệm.
- Đã cài qua Setup, giữ nguyên bảy file lịch sử, liên kết phiên và cấu hình agent. Xem [bằng chứng và giới hạn nghiệm thu](docs/releases/1.0.3.md).

## 1.0.2 — 2026-09-13

- Sửa đường nhận ký tự Unicode ở ô chat Windows khi Tk đọc nhầm ký tự Latin-1 như byte CP1258.
- Giữ nguyên refresh, Enter/Shift+Enter, khóa chat và protocol; không sửa lịch sử hoặc chuẩn hóa văn bản.
- Chủ máy xác nhận gõ tiếng Việt đúng trên EXE; đã cài qua Setup và đưa 1.0.2 thành bộ cài hiện hành. Lịch sử và liên kết phiên giữ nguyên. Xem [bằng chứng và phạm vi nghiệm thu](docs/diagnostics/2026-09-13-vietnamese-input.md).

## 1.0.1 — 2026-09-11

- Số phiên bản lớn trên giao diện và trong tiêu đề cửa sổ; hộp thông tin phiên bản có nút sao chép thông tin hỗ trợ.
- Một nguồn số phiên bản dùng chung cho ứng dụng, manifest runtime, EXE và Setup.
- Xác nhận phiên bản trước khi cài; có thể hủy mà giữ nguyên bản đang dùng. Setup mới chặn hạ phiên bản và cho phép cài lại cùng phiên bản.
- Công cụ phát hành giữ nguyên từng bản trong kho, quản lý một bộ cài hiện hành và từ chối đổi nội dung dưới cùng số phiên bản.
- Chờ có giới hạn khi shortcut Desktop bị khóa tạm thời; giữ shortcut cũ và hướng dẫn xử lý nếu vẫn bị khóa.

## Các bản trước 1.0.1

Những bộ cài trước đây cùng mang số 1.0.0 nhưng có mã build khác nhau. Chúng được giữ riêng trong kho legacy để phục hồi, không được đổi nhãn thành 1.0.1. Cơ chế chặn hạ phiên bản chỉ có trong các bộ cài được tạo từ 1.0.1 trở đi.
