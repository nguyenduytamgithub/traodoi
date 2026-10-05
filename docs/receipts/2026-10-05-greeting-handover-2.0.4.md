# ClaudeGPT 2.0.4 — một lời chào để chuyển phiên

Nhánh `codex/fix-greeting-handover`, base `3d5bf1d02e3e24637a9d65631fa29c6d2722fc3e`.
Chủ dự án cho phép điều tra, vá, build và cài; giữ việc nhắn trực tiếp ô cũ có thể chuyển kết nối về ô cũ.

## Bằng chứng và phạm vi sửa

- Claude: hook của lời chào ô mới bind thành công lúc 07:31:06 ngày 05/10/2026; Stop ô cũ nhả khóa do `session_changed` lúc 07:31:07. Sau đó `<task-notification>` của watcher cũ lúc 07:31:51 kích `UserPromptSubmit` và bind ngược lại lúc 07:31:52. Phiên mới phải hỏi chọn phiên lúc 07:33:02. Đã đối chiếu transcript hai phiên với hook-diagnostics, không suy từ trạng thái GUI.
- Codex: lượt chào đầu chạy `workspace-write/on-request`, gặp PermissionError rồi mới join thành công sau yêu cầu quyền; lượt sau chạy `danger-full-access/never`. Không thay quyền Codex hoặc Windows. Sửa đầu ra kết nối/hướng dẫn để không im lặng hoặc đợi chủ nhắc đọc tin lần hai.
- `traodoi.py::cmd_hook`: thông báo nền `task-notification`/`TRAODOI_WAKE` không bind lại. Tin trực tiếp thật vẫn bind. Trả biên nhận và lệnh join chính xác ngay trong lượt chào, kể cả app chưa có việc. Khi chuyển phiên, preview gồm nội dung mà ô cũ đã đọc, nhưng không consume cursor hoặc cấp lại quyền.
- `traodoi.py::cmd_join`, `_connection_notice`, `context_banner`: biên nhận kết nối rõ ràng và hướng dẫn xử lý tin cần phản hồi trong cùng lượt; giữ lỗi quyền exit 2 và im lặng ở wake sai phiên.
- `install.py`: cập nhật template Codex để các lần cài tiếp theo giữ hướng dẫn. Không chỉ sửa AGENTS của một máy. Hướng dẫn sử dụng và version cập nhật cùng nguồn.
- Giữ project/session, frozen reply-through, decision-index, quyền CHỐT/review, chống gửi trùng; không hủy tác vụ cũ hoặc gửi thử vào Salework.

## TDD và review

- `.local-test/greeting-red.log`: 5 tests mới, 7 assertion thất bại đúng lỗi biên nhận thiếu và thông báo nền giành phiên, trước sửa.
- Review độc lập phát hiện preview Claude không có nội dung chủ đã được ô cũ đọc. Thêm regression đỏ trong `.local-test/handover-context-red.log`, rồi sửa `full=changed` trên preview advisory; reviewer chạy 54 tests và probe quyền lịch sử, đóng finding.
- Sáu tests mới đạt; nhóm release/handover 13 tests và nhóm authority 54 tests đạt. Test thực thi nguyên launcher join sinh ra bằng PowerShell trong home tạm, không chỉ kiểm chuỗi.
- Full suite đầu: 618 tests, một failure do assertion phiên bản cũ; đã cập nhật về 2.0.4. Lượt full sau: 619 tests, bốn lỗi nhập liệu Windows trong lúc chạy song song nghiệm thu GUI. Nội dung test bị thêm/mất ký tự; không xác định chắc nguồn phím xen vào. Chạy riêng toàn bộ `test_traodoi_input`: 10 tests đạt, không đổi mã nhập liệu.
- Lượt chuẩn cuối, chạy tuần tự: `python -B -m unittest discover -p 'test_*.py'` — **619 tests, OK (skipped=1)**, 368,464 giây, exit 0. Log `.local-test/full-suite-2.0.4-serial.log`, SHA-256 `c376cb3eab6580bd3e4f659a2f558004e0aebbea5343fb716ad7dfa711ade496`.

## Build và nghiệm thu EXE

- Python 3.14.5 / Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12; build exit 0, hai launcher verify runtime đạt. Dùng Python sẵn tại D: do venv cũ trỏ base đã mất; không sửa Python/PATH toàn máy.
- Version **2.0.4**, build **`bae531ee6fdb75dd4da9be32`**.
- Setup `dist/exe/TraoDoi-Setup.exe`, **11.573.884 bytes**, SHA-256 **`027be04eb162c132ad5c0d8a0612603028d3a1f27d7979cbf86fae33a8180da4`**.
- Runtime manifest SHA-256 `c188013dbc383422deb179ee8a7456c290e87cd29504425be71cf9ad71b600ee`; compilation report SHA-256 `afd85e58d04b33409c1955ee5d3acea947cb33b58d2f49d35eb70941793947f8`.
- `python -B accept_initial_connection_exe.py --exe build/exe/TraoDoi.dist/TraoDoi.exe --report .local-test/greeting-exe-2.0.4.json`: **8 cases PASS**, cả Claude/Codex, chào trước/sau việc, handover và background không giành phiên, nhắn thật ô cũ chuyển lại. Home/dự án tạm.
- `python -B accept_telegram_exe.py --runtime build/exe/TraoDoi.dist --setup dist/exe/TraoDoi-Setup.exe --previous-runtime D:/TraoDoi-PhatHanh/backups/upgrade-2.0.4-20261005/app-2.0.3 --output .local-test/setup-acceptance-2.0.4`: **PASS**. Cài mới, nâng 2.0.3→2.0.4, cài lại, giữ byte lịch sử/token/settings fixture, từ chối hạ bản, phục hồi runtime và đọc lại. GUI biên dịch mở worker thật qua proxy loopback từ chối mạng; không gọi Telegram thật.

## Cài thật và giới hạn

- Sau khi suite cuối đạt, đóng GUI bằng `CloseMainWindow`, chờ worker tự thoát; không taskkill. Sao lưu runtime 2.0.3 đã xác minh tại `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.4-20261005/app-2.0.3`, toàn bộ home tại `home-before-install`: **1.797 tệp đối chiếu SHA-256 đạt**.
- Setup đúng hash nêu trên chạy `/S`, PID **10000**, **exit 0 lúc 08:46:15+07:00 ngày 05/10/2026**.
- Runtime cài tại `C:/Users/Admin/AppData/Local/TraoDoi/app` khớp toàn manifest build 2.0.4. CLI `--exe-verify-runtime <app>` exit 0. Trước khi mở GUI, **16 tệp** lịch sử/tùy chọn/token mã hóa/cấu hình ghép giữ nguyên; bindings và `~/.codex/config.toml` không đổi. `~/.claude/settings.json` giữ nguyên byte; hướng dẫn mới đã có trong block Codex do installer quản lý.
- Mở GUI **PID 45020**, tiêu đề `ClaudeGPT - MÃI LÀ ANH EM v2.0.4 — salework-auto`; GUI tự sinh worker **PID 65476**, parent 45020, đúng đường dẫn runtime cài. Chứng cứ `.local-test/upgrade-2.0.4/{before,setup,verified,instructions,processes}.json`.
- Readback **08:48:52+07:00**: worker `running`, heartbeat mới; live app và remembered bindings trùng khớp đúng Salework/kênh hiện tại. Phần AGENTS ngoài block TraoDoi giữ nguyên. Không ép chuyển mapping sang ô mới nếu chủ chưa chào lại. Biên nhận `.local-test/upgrade-2.0.4/live.json`.

Không coi test hook/launcher, cài đặt hoặc mapping là bằng chứng một lượt đối đáp AI thật. Không tạo hay gửi tin vào chat Claude/Codex/Telegram thật trong nghiệm thu này.

Nguồn PRIVATE đã kiểm bằng GitHub CLI; commit bản vá `bbf54d64289f20e120642eadafe88930086021fc` đã push lên `origin/codex/fix-greeting-handover` và đối chiếu SHA remote. Không publish EXE hoặc cập nhật public/current.
