# TraoDoi 4.0.5 trên Mac

Chủ đã giao trực tiếp Codex tự hoàn thiện và cài bản Mac, được SSH máy chính,
không push/merge. Claude gần hết quota; không được ghi nhận review độc lập nếu
Claude chưa thực hiện. Giữ bản cài 4.0.4 và sao lưu đến khi có bản thay thế đã kiểm.

## Bằng chứng và thiết kế

Máy chính DESKTOP-KGCHMET chạy 4.0.4/source
33468be368567fa5d9f9c2cbd9b49a49acf947e3. Kiểm SSH nối 12 request từ intent
đến `dispatch.start.result=invoked` và READY. Request New Work 763d54ad… đã
published. Một audit mới nhất expired dù có READY: không suy thành công từ tệp
READY đơn lẻ. Bằng chứng nằm tại
`/Users/tam/.traodoi/evidence/405-proposal-20261111/main-machine-*.json`.

Mac dùng native `own_initiative`, `fresh`, `use_worktree=false` cùng grant
Tự Start theo request. Không dùng `user_asked` cho lượt tự động, không để Claude
tự điều khiển cửa sổ của mình. TraoDoi chỉ bấm đúng thẻ đã được chủ cho phép,
giữ mọi fence của Windows: idle 120 giây, request/deadline/binding/READY,
parent call/result/bootstrap, một intent bền vững trước một Invoke. Không thử lại
khi đã có intent hay kết quả không rõ. Thiếu quyền/AX hoặc không nhận diện được
thẻ thì dừng an toàn và báo cần thao tác tay, không báo đạt tự động hoàn toàn.

Phiên cha phải ở thư mục thường đúng project; child không được kế thừa một
worktree khác. Không sửa metadata hoặc nới kiểm cwd để giấu sai thư mục.
Giữ receiver cũ đến khi native SID/cwd/bootstrap và READY của child đều khớp.
Việc bố trí phiên cha gốc cần kiểm thật và không được tự chuyển receiver trước.

Probe cô lập đã có parent SID 09cf450a-1186-447d-b1f4-72d003cf0aed, child SID
b18aa51a-f70c-4696-bf82-c47be4b657ec. Cả hai cwd đúng
`/Users/tam/.traodoi/evidence/405-native-card-probe-20261111/project`, không worktree.
Parent gọi đúng một `start_session`. Child native input thật có `promptSource=sdk`,
`turnOrigin=host_synthetic`, fixed background/task header và notes dưới
`~/Library/Application Support/Claude/side-session-notes/local_<uuid>`.
Toàn bộ bootstrap khớp. Child bị quota chặn trước khi chạy công cụ; chưa có
READY và chưa chứng minh Auto Start AX. Nguyên mẫu nằm trong `*-native-input.json`
của thư mục probe. Không cần thực hiện lại phần bằng chứng còn hợp lệ.

## Thức sau mở lại

SessionStart vẫn đồng bộ và thoát nhanh. Một worker có giới hạn thời gian, tách
stdio/session, dùng socket/token từ env của chính phiên; không thu token của
tiến trình khác, không ghi token vào argv/tệp/log. Chỉ arm cho đúng primary đang
bind, app live, project ON và unblocked, không scheduled/subagent/compact.
Worker tái dùng waiter/receipt hiện có và chỉ gửi một tín hiệu kỹ thuật ngắn.
Dừng khi cha thoát, binding/revision đổi, STOP/OFF, Stop listener tiếp quản hoặc
hết hạn. Không đổi inbound controls/sandbox/Trust. Không tính tin kỹ thuật là
human turn hay execution authority. Không gửi lại khi kết quả gửi không rõ.

Wire message sau auth có mẫu tái hiện tại Anthropic issue 93720; đó chỉ là giả
thuyết cho kiểm runtime. Thành công socket không đồng nghĩa Claude đã đọc.
Nghiệm thu phải thấy Claude tự join/trả lời đúng tin sau đóng/mở thật, không có
prompt GUI giúp thức, không giữ prompt đầu, không trùng wake. Log SessionStart
chỉ ghi source/duration/hash/length/cờ có unread, không nội dung tin hoặc token.

## Cài và kiểm

Làm từng phần với test âm trước sửa. Giữ Windows, prompt-origin và chống replay.
Chạy toàn bộ suite cùng các test bắt buộc trong hồ sơ lỗi cuộn 2026-10-21.
Build từ commit sạch, sao lưu độc lập và kiểm hash rồi cài bằng installer chuẩn.
Kiểm launcher production không sinh bản thứ hai. Các phép thử chuyển receiver
chỉ dùng fixture runtime đã cài. Không đánh dấu đạt runtime/install bằng test mô
phỏng. Quota Claude là giới hạn chưa chứng minh, không được viết thành PASS.

Chỉ dọn fixture/candidate sau kiểm và review hợp lệ; giữ nguyên D12, các backup,
gate0 c93, dữ liệu dự án khác và đường dẫn còn được wake cũ tham chiếu. Không
reset queue/cursor, xóa chat hay gỡ worktree đang hoạt động để dọn.
