# TraoDoi 2.0.8 — điều tra và vá Claude lỡ tin ngày 05/10/2026

Máy May_Chinh. Nguồn ban đầu `57532a2bbfc22db78515184bfbc42ab09eb94236`, nhánh `codex/fix-auto-connect-scope`, worktree `C:/Users/Admin/.codex/worktrees/traodoi-telegram-v2/traodoi`. Chủ cho phép điều tra, vá, test, commit và build; chưa cho phép cài/phát hành. Mọi fixture đều dùng home riêng; không thử gửi tin trên kênh thật.

## Nguyên nhân và xử lý

| Mục | Bằng chứng và nguyên nhân | Bản sửa / giới hạn |
| --- | --- | --- |
| L1 | `traodoi_bridge.py` tại base, dòng 677–679: `bound_channel=None` làm listener trả về ngay. `traodoi.py` base dòng 2274–2277 cũng thoát trước khi vào wait nếu app đã offline. Log thật: 09:09:03.818137Z heartbeat_stale, PID48024, age30.051; nhả lock rồi exit0. | `traodoi_bridge.py::owned_channel` và `wait_for_unread`, `traodoi.py::cmd_hook`: tiếp tục chờ chỉ cho phiên đã sở hữu persisted binding. Khi app trở lại phải kiểm lại app sống/owner/channel trước wake; dừng khi đổi chủ, scheduled hoặc hết timeout. Giữ receipt xuyên qua app missing và kênh rỗng khi GUI khởi động, không wake lại cùng revision. Không tự bind. |
| L2 | Heartbeat cuối suy ra khoảng 16:08:33.767; GUI mới PID22764 bắt đầu17:24:05. Không có TraoDoi WER/crash/dump tương ứng, runtime files không có mốc thay sau15:00. Normal close thành công sẽ ghi heartbeat0, khác mẫu age30.051. | Chưa đủ bằng chứng kết luận crash, hang, forced termination hay close ghi state thất bại. Không có defect GUI đã chứng minh để vá; không tạo test crash giả. [Hồ sơ L2](2026-10-05-missed-claude-l2.md) ghi đầy đủ Event Viewer, lịch sử file, giới hạn Security log và nguồn. |
| L3 | 4/4 human rows xác minh tại transcript dòng3467/3616/3633/3804. Binary Claude Code2.1.281 cho thấy SDK chờ UserPromptSubmit hoàn tất rồi mới record user row; timestamp tạo trước không phải thời điểm ghi đĩa. Poll0.5s trong `traodoi_prompt.py` base7–54 không thể vượt thứ tự này. | `traodoi_prompt.py::prompt_handover`, `traodoi.py::cmd_hook`, `install.py::merge_claude_command`: lưu identity không có body; kiểm exact session/prompt/transcript tại PreToolUse; Stop fallback cho lượt không tool. Thiếu/sai ID, subagent, background, scheduled, expired1h đều không cấp handover. New submit thay pending cũ, xác minh không giữ lock, áp dụng kiểm lại dưới lock. Thứ tự human submit và manual reconnect được kiểm trong bind transaction; bind đúng project đã xác minh. [Hồ sơ L3](2026-10-05-missed-claude-l3-timing.md) có hash binary và byte offsets. |
| L4 | `session_project` base128–148 resolve đúng khi app sống; khi app gốc chết nó bỏ ứng viên rồi log `app_missing` tại cwd worktree. Compose base901–906 chỉ báo lỗi chung. | Resolve offline chỉ dựa binding sẵn của đúng session/repository; vẫn từ chối scope mơ hồ. `cmd_compose` báo project gốc cùng app_missing/heartbeat_stale, không phát grant và không ghi thread. |

Sự kiện owner POST17:28:15 và wake sau gõ tay17:29 phù hợp với listener đã thoát. Không dùng những dòng `app_missing` tại worktree để khẳng định JSON app gốc bị xóa, hoặc suy ra tất cả dự án từng có một app sống riêng.

Vị trí mã sau vá (trong worktree nêu trên): L1 `traodoi_bridge.py:307`, `traodoi_bridge.py:698`, `traodoi.py:2305`; L3 `traodoi_prompt.py:28`, `traodoi_bridge.py:248`, `traodoi.py:2172`, `install.py:168`; L4 `traodoi_bridge.py:128`, `traodoi.py:901`. Phân tích L2 trỏ mã base bất biến trong hồ sơ riêng, vì chưa chứng minh được lỗi GUI để sửa.

## TDD và review

- L1/L4: `.local-test/missed-claude-red-l1-l4.log`, 8 failures đúng hành vi sau khi sửa fixture; xanh ở nhóm mới.
- L3: `.local-test/missed-claude-red-l3.log`, 4 failures cho lifecycle và cài PreToolUse; không phải test giả định transcript tồn tại trước hook.
- Review tìm và kiểm lại race: owner đổi trong thời gian đọc transcript; submit mới trong lúc hook cũ xác minh; A/B human xác minh ngược thứ tự; GUI startup qua kênh rỗng; explicit reconnect cùng owner/A→B→A; app child xuất hiện sau project validation. Mỗi case có test đỏ trước sửa, log `red-origin-race`, `red-pending-lock`, `red-review`, `red-review-final`; 39 focused tests xanh sau tất cả sửa.
- Reviewer cuối xác nhận không còn blocker trong phạm vi; không lấy báo cáo reviewer làm thay thế full suite hoặc EXE acceptance.
- Baseline EXE2.0.7 build `798002026e85dcda6654324c` chạy `accept_missed_claude_exe.py`: 7 lỗi hành vi tái hiện, 3 guard đã đúng. Log/JSON `.local-test/missed-claude-exe-207-red.*`.
- Quyền CHỐT/review/rework/POST, snapshots và cursors không thay đổi. Handover receipt chỉ bảo vệ thứ tự chọn phiên, không phải quyền thực thi công việc.
- Full suite cuối, Python3.14.5: **672 tests, OK (skipped=1), 411.006s**, exit0; `.local-test/missed-claude-208-isolated-full.log`. Nguồn giữ nguyên trong lượt chạy,8/8 fingerprint khớp. `git diff --check` qua.
- Giữ lại lượt full trước (`missed-claude-208-final.log`):4 lỗi nhập Unicode với ký tự lạ lọt vào widget `focus_force`. Cùng10 test không sửa mã chạy lại đều qua; chạy trên Windows desktop riêng chưa hiển thị cũng10/10 qua. Full672 trên desktop riêng ở trên qua; không tắt test, không đổi keyboard layout hoặc mã GUI để che lỗi. Mẫu lỗi phù hợp nhiễu bàn phím desktop chung, không xác định người/tiến trình gây nhiễu.

## Giao thức Claude

Đối chiếu [Claude Code hooks reference](https://code.claude.com/docs/en/hooks#common-input-fields): common payload có prompt_id từ2.1.196, transcript có thể ghi trễ; PreToolUse hỗ trợ additionalContext. Không phát permissionDecision hoặc tự cho phép tool. Thứ tự ghi sau UserPromptSubmit được chứng minh riêng từ binary2.1.281 trong hồ sơ L3, không suy diễn chỉ từ tài liệu chung.

## Cách cài sau khi chủ đồng ý

1. Dùng đúng Setup2.0.8 và SHA-256 trong biên nhận build bên dưới. Giữ bản rollback2.0.7; sao lưu runtime, `.traodoi`, Claude settings và hướng dẫn Codex trước thay đổi.
2. Đóng GUI có kiểm soát, chờ worker và hook cũ dừng, rồi chạy `TraoDoi-Setup.exe` của bản2.0.8. Không chạy các helper nâng cấp cũ hoặc trỏ installer vào nhầm home.
3. Mở lại Claude sessions để nạp PreToolUse hook mới (có thể resume hội thoại cũ); mở TraoDoi đúng dự án và gõ một tin trực tiếp để xác minh human. Không dùng `--bind` làm đường vòng.
4. Sau cài mới nghiệm thu live: giữ Claude idle với listener đã gắn → đóng/mở GUI → gửi một tin kiểm có chủ chấp thuận → xác nhận đúng session wake một lần; kiểm human origin và log root project từ worktree. Các test cô lập không thay thế bước live này.

## Giới hạn vận hành

- Listener vẫn có timeout hiện có32390s (~9h), không phải dịch vụ chạy vô hạn. Phiên Claude phải còn sống và đã nạp hook mới; hook cũ đã thoát trên2.0.7 không tự đổi mã khi chỉ build.
- L2 chưa xác định nguyên nhân GUI ngừng heartbeat. Bản vá giảm việc lỡ tin khi app trở lại, không tuyên bố chữa crash GUI.
- Bản cài thật được kiểm trước build:2.0.7, build798002026e85dcda6654324c, manifest954 entries. Chưa cài, phát hành, restart app thật hoặc gửi tin thử vào thread thật trong công việc này.
