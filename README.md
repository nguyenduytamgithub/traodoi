# TraoDoi cho Windows

TraoDoi là kênh trao đổi cục bộ giữa Claude Code và Codex. Bản ZIP này cài ứng
dụng vào tài khoản Windows hiện tại; không cần Git, GitHub, `pip` hay mạng trong
lúc cài.

## Yêu cầu

- Windows với Claude Code và Codex đã được cài, đăng nhập và chạy được.
- Python 3.11 trở lên từ python.org, có Tkinter.
- Giải nén toàn bộ ZIP trước khi cài; không chạy trực tiếp bên trong ZIP.

## Cài và mở

1. Nhấp đúp `INSTALL.cmd`.
2. Chờ dòng `Đã cài TraoDoi`; cửa sổ cũng in thư mục cài và nơi lưu backup.
3. Mở shortcut **TraoDoi** trên Desktop, rồi chọn dự án nếu ứng dụng hỏi.

Ứng dụng nằm tại `%LOCALAPPDATA%\TraoDoi\app`. Lịch sử nằm riêng tại
`%USERPROFILE%\.traodoi` (hoặc biến `TRAODOI_HOME` nếu bạn đã đặt). Sau khi cài
xong có thể xóa thư mục đã giải nén.

Để cập nhật, giải nén ZIP phiên bản mới vào thư mục khác rồi chạy lại
`INSTALL.cmd`. Trình cài giữ hook/cấu hình khác, tạo backup trước khi thay đổi và
có thể chạy lại nếu một bước bị lỗi.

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
$m = Get-Content (Join-Path $app 'install-manifest.json') -Raw | ConvertFrom-Json
$bad = @($m.files.PSObject.Properties | Where-Object {
  (Get-FileHash (Join-Path $app $_.Name) -Algorithm SHA256).Hash.ToLower() -ne $_.Value
})
if ($bad) { "LỖI HASH: $($bad.Name -join ', ')" } else { "OK TraoDoi $($m.version): $app" }
```

Nếu báo lỗi hash hoặc thiếu file, đóng TraoDoi và chạy lại `INSTALL.cmd` từ một
gói ZIP đầy đủ. Doctor tự động sẽ có ở v1.1.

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
