# ClaudeGPT 2.0.7 — tự kết nối đúng dự án

Nhánh `codex/fix-auto-connect-scope`, base `7eaef18acb0b5f392c258b47be812105942dcc2b`, commit nguồn `39842688b515e60279650ce88f74f21d9505f646`. Nguồn và EXE 2.x giữ private.

## Nguyên nhân và bản vá

Chat LUONG bị gọi từ hướng dẫn Codex toàn cục ở mỗi lượt người dùng, không phải wake hay tin Salework bị chuyển sai. Mẫu trước đây dùng `join --bind`, trong khi 2.0.6 đã làm bind thiếu app/stale trả lỗi rõ. App/bindings thật chỉ có Salework.

- `install.py::_codex_block_command`: dùng `--auto-bind` khi tự kết nối, hướng dẫn bỏ qua yên lặng khi không có nội dung; không fallback/retry sang bind hoặc dự án khác. Wake/compose bỏ cả hai cờ.
- `traodoi.py::cmd_join`: auto resolve theo quy tắc project/worktree có sẵn; kiểm read-only trước khi tạo lock/bind; chỉ bỏ qua app vắng/stale. App đóng giữa preflight và transaction cũng không phát biên nhận sai.
- `traodoi_bridge.py::app_is_live`: helper kiểm liveness chỉ đọc. Transaction bind hiện có vẫn kiểm lại trước ghi.
- `join --bind` chủ động, lỗi I/O/state thật, takeover bằng lời chào, session/project guards, cursor/CHỐT/review vẫn dùng luồng cũ. Không thay Claude hook, Telegram, quyền Windows hoặc thêm framework/dịch vụ.

## Kiểm chứng nguồn

- TDD `.local-test/auto-connect-red.log`: 13 tests đỏ trước sửa; test chạy chính command installer tái hiện exit 2/app_missing tại dự án không liên quan.
- Sau sửa `.local-test/auto-connect-green.log`: 51 focused tests đạt. Các test kiểm no-home, byte-identical state khi không áp dụng, stale/explicit, read/lock error, đóng app giữa lượt, first greeting, takeover/background, worktree duy nhất/mơ hồ/repository khác và command template chạy thật.
- Reviewer độc lập: không có finding cần sửa; tự chạy 51 tests và thêm 7 checks qua auto-bind về CHỐT lịch sử, output failure/cursor, metadata giả, report/review cũ và trùng đều đạt.
- Full: `D:/TraoDoi-Build-20260911/Python314/python.exe -B -m unittest discover -p 'test_*.py'`: **650 tests, OK (skipped=1), 343.392s, exit 0**.
- Log `.local-test/full-2.0.7.log`, SHA-256 `bdce8c9cc6b73eb27e63068a6d9a2a6e303b9cc46a6f3b6bd4fbe5c141a78958`.

## Build và EXE

- Nuitka 4.2.1 / Python 3.14.5 / Zig 0.16.0 / NSIS 3.12, build exit 0; log `.local-test/build-2.0.7.log`.
- Version **2.0.7**, build **798002026e85dcda6654324c**, **954 tệp** trong runtime manifest; CLI, GUI, Setup đều FileVersion **2.0.7.0**. Runtime verification của cả hai launcher đạt.
- Setup **11.591.123 bytes**, SHA-256 **095c557700d57dbbf08ed9686d7dddab04fabb965a70a4d974b770b2b504254c**.
- Manifest SHA-256 `fec5d033ab53030a5cf3d47f3aa1827c7ddf0bed4bd00394a0a80f3441d1081a`; CLI compilation report `b44f08000a280082b90f55d6464fb90869eed62e8ad5afae3d680d8180ecc133`.
- `accept_auto_connect_exe.py`: 6 cases PASS bằng command template + EXE thật, home tạm; `accept_initial_connection_exe.py`: 11 cases PASS, Codex greeting/worktree dùng auto-bind; `accept_wake_origin_exe.py`: 5 nhóm PASS; `accept_iterative_review_exe.py`: 13 tests PASS.
- `accept_telegram_exe.py`: PASS cài mới/nâng 2.0.6/cài lại, giữ history/token/settings fixture, chặn downgrade, restore/readback và GUI khởi chạy worker qua proxy loopback từ chối mạng. Receipt `.local-test/installer-2.0.7/receipt.json`.

## Cài máy hiện tại

- Backup runtime/Setup 2.0.6 và configs tại `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.7-20261005`, manifest/hash khớp trước build. Đóng GUI PID36720 nhẹ lúc 14:54:06; worker tự thoát, không đóng Claude/Codex.
- Sao lưu home sau khi dừng, đối chiếu SHA-256 **2.065 tệp**. Setup PID73572 exit 0 lúc **14:55:53+07:00**.
- Runtime cài tại `C:/Users/Admin/AppData/Local/TraoDoi/app` khớp toàn bộ manifest 2.0.7/build trên; CLI verify exit 0. **16 tệp bảo vệ** lịch sử/tùy chọn/token/settings, bindings, Claude settings và Codex config giữ nguyên hash trước khi mở GUI.
- GUI PID48024 đã mở đúng **salework-auto**, tiêu đề **ClaudeGPT - MÃI LÀ ANH EM v2.0.7 — salework-auto**, Responding=true. Readback lúc **14:57:46+07:00**: heartbeat mới, worker PID87556 **running**, bindings khớp persistent state và giữ đúng hai session trước nâng cấp; phần AGENTS ngoài block TraoDoi không đổi. `.local-test/upgrade-2.0.7/live.json`.
- Lần kiểm ngay sau mở app chưa đạt vì Telegram còn `connecting`; chờ phản hồi rồi kiểm lại mới đạt. Không sửa/reset token hay tự ghép lại.
- Sau khi hướng dẫn mới được nạp, lệnh auto-bind tại cwd dự án TraoDoi (không phải Salework đang chọn) trả **exit 0, output rỗng** trên chính EXE đã cài. Không nhận kênh hay thông báo app_missing.
- Nguồn push nhánh private, remote SHA khớp commit nguồn. Không publish EXE, không thay current/public.

## Giới hạn

Các test thực thi CLI và installer là môi trường cô lập, không phải đối đáp live của Claude/Codex. Không gửi tin thử vào kênh thật. Hướng dẫn toàn cục đã được installer cập nhật; không coi đó là bảo đảm mọi agent đang giữ context cũ đã đọc lại. Phiên còn gọi explicit --bind theo hướng dẫn cũ cần nạp lại hướng dẫn/mở phiên mới, không sửa binding hoặc cursor bằng tay.
