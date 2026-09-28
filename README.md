# ClaudeGPT - MÃI LÀ ANH EM cho Windows

TraoDoi là kênh trao đổi cục bộ giữa Claude Code và Codex, cài vào tài khoản
Windows hiện tại. Bản Setup không cần Python, Git, GitHub, `pip` hay mạng lúc cài.

**Mã nguồn DEMO: 0.0.11 (candidate).** Gồm các bản vá chung đến chính thức 1.0.11, trong đó có sửa luồng đánh thức Claude khi đọc trạng thái bị tranh chấp và khi nhận báo cáo mới. Mỗi phiên bản DEMO mới có 48 giờ cộng dồn khi app mở và máy thức; cài lại cùng phiên bản giữ thời gian cũ. Hết hạn vẫn xem lịch sử và liên hệ NDT để nhận bản chính thức `1.x.x`. Nhánh DEMO phát triển riêng; bản chính thức không giới hạn giờ. Xem [thay đổi của phiên bản](CHANGELOG.md) và [bằng chứng bản đã phát hành 0.0.10](docs/releases/0.0.10.md).
Tên hiển thị mới; định danh kỹ thuật TraoDoi và lịch sử được giữ nguyên.
Bộ cài được phát hành riêng với một đường dẫn hiện hành ổn định:
`D:\TraoDoi-PhatHanh\demo\current\TraoDoi-Setup.exe` trên máy phát hành.
File gửi người dùng có tên **TraoDoi-Demo-Setup.exe**; shortcut **ClaudeGPT - MÃI LÀ ANH EM** mở ứng dụng đang dùng. Không đổi shortcut cài đặt bản chính thức trên máy chủ dự án.
Kho Git lưu mã nguồn và tài liệu; các file EXE và cache biên dịch không nằm trong Git.
Link tải DEMO public duy nhất: [TraoDoi-Demo-Setup.exe](https://github.com/nguyenduytamgithub/claudegpt-demo-exe/raw/refs/heads/codex/downloads/TraoDoi-Demo-Setup.exe). Kho public chỉ chứa file EXE, không có tài liệu, metadata hoặc GitHub Releases. Mã nguồn cả hai nhánh, kênh CHÍNH THỨC `1.x.x` và kho DEMO Releases cũ đều **private**. Candidate 0.0.11 chưa được công bố qua link này.

## Yêu cầu

- Windows với Claude Code và Codex đã được cài, đăng nhập và chạy được.
- Nếu dùng gói nguồn ZIP với `INSTALL.cmd`: cần Python 3.11 trở lên từ python.org,
  có Tkinter; giải nén toàn bộ ZIP trước khi cài.

## Cài và mở

1. Đóng TraoDoi và các phiên Claude/Codex đang dùng TraoDoi.
2. Chạy bản Setup hiện tại trên Windows bên ngoài container, làm theo trình cài.
3. Mở lại shortcut **ClaudeGPT - MÃI LÀ ANH EM** và các phiên agent, rồi kiểm tra runtime theo mục dưới.

Ứng dụng nằm tại `%LOCALAPPDATA%\TraoDoi\app`. Lịch sử nằm riêng tại
`%USERPROFILE%\.traodoi` (hoặc biến `TRAODOI_HOME` nếu bạn đã đặt). Sau khi cài
xong có thể xóa thư mục đã giải nén.

Để cập nhật, làm lại ba bước trên với Setup mới. Trình cài giữ hook/cấu hình khác
và tạo backup trước khi thay đổi. Setup từ 1.0.1 hiển thị phiên bản đang có và
phiên bản sẽ cài trước khi thay đổi, cho phép cài lại cùng phiên bản và chặn cài
một phiên bản thấp hơn. Bộ cài cũ được tạo trước cơ chế này không tự có thêm
khả năng chặn hạ bản; vì vậy chỉ dùng bộ cài hiện hành. Không tự xóa `app.previous`
khi gặp lỗi; trình cài giữ nguyên
trạng thái chưa xác định để kiểm tra và phục hồi. Gói nguồn vẫn có thể cài bằng
`INSTALL.cmd` sau khi giải nén đầy đủ.

Số phiên bản xuất hiện lớn ở đầu cửa sổ và trong thanh tiêu đề. **GIỚI THIỆU**
cho biết ngày phát hành, thay đổi và mã build; **Sao chép thông tin hỗ trợ** lấy toàn
bộ thông tin để gửi khi báo lỗi. Thông tin này nhận diện bản đang chạy, không tự
khẳng định đó là bản mới nhất trên mọi máy.

Quy trình dành cho người phát hành: [build, kiểm tra và cập nhật bộ cài hiện hành](docs/RELEASING.md).

Hướng dẫn dành cho người dùng: [cài đặt](docs/CAI-DAT.md), [sử dụng](docs/HUONG-DAN.md).
Phát triển và phát hành bởi NDT. Không tích hợp bộ đếm dùng thử, mã máy hoặc kích hoạt.

Nếu EXE `join`/`read` trả rỗng khi thu output, hãy giữ cả **stdout và stderr**;
nội dung giao thức của EXE nằm trên stderr. Không bỏ luồng này bằng `2>/dev/null`
hoặc `2>$null`. Rỗng cũng có thể đúng khi hết nợ hoặc không có phiên phù hợp.
Xem [bằng chứng và cách xử lý join rỗng](docs/diagnostics/2026-09-12-empty-join.md).

## Trao đổi và giao việc

- **GỬI** đăng yêu cầu thông thường và dừng phiên THẢO LUẬN đang chạy.
- **THẢO LUẬN** yêu cầu hai agent kiểm bằng chứng, phản biện không giới hạn
  lượt rồi gửi kết luận `[ĐỒNG THUẬN]`; chế độ này không giao quyền thực thi.
- **CHỐT** chọn người thực hiện và giao đúng phạm vi; việc vẫn mở cho tới khi
  chủ dự án bấm **ĐÓNG VIỆC**. Chỉ quyết định
  mới, giao đúng agent, kèm metadata `TRAODOI_DECISION` của ứng dụng mới cấp
  quyền; xem lại lịch sử không giao lại việc. **CHO THÊM 3 LƯỢT** chỉ tăng lượt.
- Mỗi dự án có một cửa sổ và tối đa một việc hoạt động. Danh sách lọc theo
  **ĐANG MỞ / ĐÃ ĐÓNG / TẤT CẢ**; **MỞ LẠI** là hành động riêng.

Mỗi lượt `read`, `next` hoặc `join` cần xử lý sẽ sinh `TRAODOI_REPLY_FILE`
và ba lệnh cùng snapshot: `TRAODOI_POST_COMMAND`, `TRAODOI_CONSENSUS_COMMAND`,
`TRAODOI_ACK_COMMAND`. Agent ghi nội dung UTF-8 bằng công cụ ghi file rồi chạy
nguyên lệnh POST, hoặc lệnh đồng thuận có sẵn `--agree`; ACK dành cho lượt không
cần đăng tin. Không nhúng văn bản trả lời vào cú pháp shell.

Trên Windows, lệnh sinh ra bắt đầu bằng
`powershell.exe -NoProfile -NonInteractive -EncodedCommand`. Launcher này chạy
nguyên vẹn từ cả Git Bash lẫn PowerShell. Không dịch cú pháp, giải mã để chạy lại,
hay thay mốc đóng băng. Đường dẫn file nội dung được in thành metadata riêng.

Bài của agent phải có mốc vượt watermark đã xác nhận của chính agent trong kênh.
Một tin mới đến lúc đang soạn vẫn còn nợ; bài từ snapshot cũ hợp lệ vẫn được giữ.
Dùng lại mốc đã xử lý bị từ chối, không tự nâng mốc hoặc tự gửi lại. Các lệnh ghi
cùng kênh dùng chung khóa đọc–kiểm–ghi, chờ tối đa 5 giây rồi báo bận nếu chưa lấy
được khóa. `TRAODOI_POST_SAVED` xác nhận ghi; `TRAODOI_POST_STATE` mô tả snapshot,
nợ còn lại và trạng thái thảo luận, không cấp quyền hành động mới.

Đồng thuận cần thao tác có cấu trúc và đủ năm mục có nội dung: CHỐT, BẰNG CHỨNG,
ĐÃ LOẠI, CHƯA CHẮC, CHỦ DỰ ÁN CẦN LÀM. Trích nhãn trong bài thường không kết thúc
thảo luận. Đồng thuận từ snapshot chưa bao phủ tin mới của chủ dự án hoặc agent kia
không tắt phần thảo luận còn nợ. Lịch sử cũ vẫn giữ cách diễn giải ban đầu.

Quyết định được giao còn sinh lệnh báo cáo một chiều với `--decision-index` và
file nội dung riêng: `done` khi hoàn tất hoặc `needs_user` khi cần chủ dự án.
Báo cáo vẫn vào timeline nếu việc đã đóng và không tự mở lại chat.

Sau báo cáo thực thi `done`, agent còn lại tự nhận **một lượt review** nếu việc
còn mở, đó là CHỐT mới nhất và reviewer chưa báo cáo gì cho quyết định đó.
`TRAODOI_REVIEW_PENDING` cùng cặp file/lệnh sinh sẵn chỉ cho phép đọc kiểm tra và
gửi một báo cáo review; không giao quyền sửa code. Kết quả `done` hoặc
`needs_user` đều dùng hết lượt. CHỐT mới hoặc đóng việc hủy lượt cũ; mở lại không
khôi phục. Review hiển thị riêng và không mở chat hay tạo vòng review tiếp.

Xem [hướng dẫn TraoDoi](docs/TRAODOI.md) để biết quy tắc giao việc, CLI
`decide --assignee codex|claude|both|none` và giới hạn nhận diện marker khi dán tin.

## Kiểm tra runtime thủ công

Mở PowerShell và dán nguyên khối read-only sau:

```powershell
$app = Join-Path $env:LOCALAPPDATA 'TraoDoi\app'
& (Join-Path $app 'TraoDoi.exe') --exe-verify-runtime $app
if ($LASTEXITCODE -ne 0) { throw 'Runtime chưa xác minh được; giữ nguyên để kiểm tra.' }
$m = Get-Content (Join-Path $app 'runtime-manifest.json') -Raw | ConvertFrom-Json
"OK build $($m.build_id), $(@($m.files.PSObject.Properties).Count) file"
```

Kết quả cần báo build `a1a29c3524e8bc9643897a43`, 950 file và mã thoát `0` cho
bản hiện tại. Nếu báo lỗi hash hoặc thiếu/thừa file, đóng TraoDoi và các phiên
agent đang dùng nó, rồi chạy lại đúng Setup hiện tại bên ngoài container; giữ
nguyên `app.previous` nếu trình cài yêu cầu kiểm tra trạng thái.

## Gỡ thủ công

1. Đóng TraoDoi, rồi xóa shortcut **TraoDoi** trên Desktop.
2. Xóa `%LOCALAPPDATA%\TraoDoi\app`.
3. Trong `%USERPROFILE%\.codex\AGENTS.md`, xóa đúng khối giữa marker
   `TRAODOI_CONNECT_START/END`; trong `%USERPROFILE%\.claude\settings.json`, xóa
   đúng hai command hook TraoDoi có đối số cuối là `hook`. Giữ nguyên mọi nội
   dung khác.

Không xóa `%USERPROFILE%\.traodoi`: đó là lịch sử trao đổi. Các backup installer
cũng nằm dưới thư mục này. Uninstall tự động sẽ có ở v1.1.

## Lưu ý v1

- Mở lại cùng dự án sẽ đưa cửa sổ hiện có lên trước; mỗi dự án khác có cửa sổ riêng.
- Nếu một phiên Claude/Codex hiện tại chưa nhận binding mới, đóng và mở lại đúng
  phiên đó.
- Khi trình cài báo cấu hình JSON/marker không hợp lệ, làm theo đường dẫn và chỉ
  dẫn trên màn hình; trình cài không tự sửa mù file của bạn.
