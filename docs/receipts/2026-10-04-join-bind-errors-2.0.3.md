# ClaudeGPT 2.0.3 — báo lỗi đổi phiên chính xác

Ngày 04/10/2026. Nhánh `codex/fix-join-bind-errors`, base `312fe7e40d68a6fc8213bbf5839eec835ee5046b`.
Theo yêu cầu đọc báo cáo của ô **Chào nhé**, đồng kiểm, vá và build. Không cài vào hồ sơ đang dùng.

## Kết luận và thay đổi

Báo cáo `traodoi-join-bind-investigation-20261004.md` của phiên `01a106e8-418d-7482-9447-f519f81d3449` đúng về lỗi thất bại âm thầm: `cmd_join` bắt lỗi đọc/ghi trạng thái rồi trả 0. Thiếu quyền ghi khiến phiên cũ vẫn nhận tin trong khi lệnh đổi phiên mới trông như thành công. Chưa có trace xác định syscall đầu tiên bị chặn trong lần lỗi thật; không quy chắc cho riêng `bindings.json` hoặc cho hai GUI tranh quyền.

- `traodoi.py:2030`: lỗi ở resolve/bind/active-channel trả exit 2, in `TRAODOI_JOIN_ERROR` gồm operation, loại lỗi, home, filename nếu có, errno/winerror. Không in exception body hoặc nội dung file trạng thái. Không cấp metadata khi bind lỗi, không advance cursor.
- `install.py:213`: template hướng dẫn Codex phân biệt join lỗi và join im lặng; không coi output rỗng là chứng minh listener khỏe. Không tự nâng quyền, sửa binding/cursor hoặc gửi lại bài. Cơ chế cấp quyền của nền tảng vẫn phải được tuân thủ.
- `test_join_errors.py`: sáu trường hợp lỗi khóa, ghi dở remembered/live registry, JSON/schema hỏng, đọc không bind, app chưa mở/session sai và chuyển phiên thành công trong đúng dự án.
- `accept_join_errors_exe.py`: thử hai EXE với cùng khóa chia sẻ file Windows trong home tạm, rồi kiểm chuyển phiên sau khi bỏ khóa.
- Version, README, CHANGELOG và hướng dẫn cập nhật 2.0.3. Không đổi chính sách bind, hook, scope dự án, quyền thực thi, mốc trả lời đóng băng hoặc chống gửi trùng.

## Kiểm thử nguồn và review

- TDD trước vá: sáu test mới cho năm assertion thất bại đúng lỗi exit 0 (JSON/schema là hai subcase). Sau vá nhóm join/initial/worktree đạt 35 tests; bổ sung kiểm version đạt **42 tests**, exit 0, 9,099 giây.
- Review độc lập chạy lại sáu test mới: đạt. Reviewer phát hiện script nghiệm thu ban đầu đọc nhầm stdout của EXE; đã sửa kiểm metadata trên stderr theo launcher, reviewer kiểm lại và đóng finding. Không còn finding trong phạm vi đã đọc.
- Lệnh chuẩn: `python -B -m unittest discover -p 'test_*.py'` — **613 tests, OK (skipped=1)**, 351,787 giây, exit 0. Log `.local-test/full-suite-2.0.3.log`, SHA-256 `68bb6ca4bd7dc2837215e1f26ebec4d5cbf8a2094991e4e2568ada2b28bfeb41`.

## Build và nghiệm thu bộ cài

- Build exit 0 bằng Python 3.14.5 / Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12 đã ghim. Hai launcher tự kiểm runtime đạt.
- Version **2.0.3**, build **`546b6a17fa34ad15938def90`**. Setup FileVersion `2.0.3.0`, ProductVersion `2.0.3`.
- Bộ cài: `dist/exe/TraoDoi-Setup.exe`, **11.566.224 bytes**, SHA-256 **`d0b9d2ce1b40711314d5a795a8b772513ce6a2ebe9efd849f299554d511858ab`**.
- Build receipt: `dist/exe/TraoDoi-Setup.build.json`. Runtime manifest SHA-256 `5bb4b7c9611fca0d9afebf58f4b29360cff8df9bcbb22b4410804973437eb9bb`; compilation report SHA-256 `7c09431e37a05e46e365b11d0c52a4d14c07553621e31bdc941bb1f1c5e58a3f`.
- `python -B accept_join_errors_exe.py --exe build/exe/TraoDoi.dist/TraoDoi.exe --previous-exe C:/Users/Admin/AppData/Local/TraoDoi/app/TraoDoi.exe --output .local-test/join-errors-exe-2.0.3`: **PASS**. Cùng file tạm bị khóa: EXE 2.0.2 exit 0 im lặng; EXE 2.0.3 exit 2 với PermissionError/WinError 5; receiver cũ và cursor không bị đổi. Sau bỏ khóa: EXE 2.0.3 exit 0, phát metadata, receiver mới ở cả hai state; phiên cũ không đọc được. Không đổi ACL hoặc bảo vệ Windows.
- `python -B accept_telegram_exe.py --runtime build/exe/TraoDoi.dist --setup dist/exe/TraoDoi-Setup.exe --previous-runtime C:/Users/Admin/AppData/Local/TraoDoi/app --output .local-test/setup-acceptance-2.0.3`: **PASS**. Cài mới, nâng 2.0.2→2.0.3, cài lại, giữ byte lịch sử/token fixture/settings, từ chối hạ bản và phục hồi runtime/readback. GUI thật mở worker thật qua proxy loopback từ chối mạng; không gọi Telegram thật. Biên nhận ở thư mục output tương ứng.

## Máy đang dùng và giới hạn

Readback lúc 21:28:44+07:00: remembered binding và live registry của Salework đều trỏ phiên **Chào nhé** `01a106e8-418d-7482-9447-f519f81d3449`, kênh `20261004-1934-chao-nhe`, GUI PID 22912. Đây là ảnh chụp trạng thái, không phải chứng minh một lượt đối đáp AI mới.

Máy thật vẫn cài **2.0.2**, build `8af2b0b45e5dc6ed051493fe`. Không cài 2.0.3 vào home thật, không sửa settings/hook/AGENTS live, không dừng GUI hay worker thật. Chưa nghiệm thu lượt Claude/Codex thật trên 2.0.3. Bản vá không cấp quyền vượt sandbox; nếu nền tảng chặn ghi home thì cần cơ chế cấp quyền phù hợp của nền tảng. Chưa thay chính sách cùng dự án: lần `join --bind` thành công sau cùng chọn receiver.

Kho nguồn đã kiểm là PRIVATE. Chỉ lưu nguồn/test/biên nhận trên nhánh vá private; không công bố source hoặc EXE public, không chạy publisher/current.
