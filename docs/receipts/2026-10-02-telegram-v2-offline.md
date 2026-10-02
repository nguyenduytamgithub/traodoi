# Biên nhận ứng viên ClaudeGPT 2.0.0 — kiểm tra cô lập

Ngày 02/10/2026. Đây là ứng viên để nghiệm thu Telegram, chưa phải biên nhận sử dụng thực tế hoặc phát hành.

Cập nhật sau lượt kiểm offline: chủ đã yêu cầu cài dùng thử và cấp bot. Trạng thái cài đặt mới được ghi riêng trong [biên nhận cài 2.0.0](2026-10-02-telegram-v2-install.md); các kết quả bên dưới mô tả thời điểm kiểm offline trước khi cài.

## Danh tính và phạm vi

- Nguồn private: nhánh `codex/telegram-v2`, tách từ `cfb370bcafc341544f99adcff62e94fed9ec26ab`.
- Nguồn sản phẩm dùng để build: `6b6375e234b3a93b96902df01ce6a2bb8a7084b5`. Các commit bàn giao tiếp theo chỉ bổ sung script nghiệm thu/biên nhận/tài liệu.
- Phiên bản EXE và Setup: `2.0.0`, Windows resource `2.0.0.0`.
- Build: `5aa075309ee8cc52944b697d`.
- Setup SHA-256: `fb1d060750f28430ca5eeb2748eb82414cad8464b3916283f7ef0133910b9269` (11.523.251 byte).
- Runtime manifest SHA-256: `c9887250d8836a004b88c62dad53758926a3c3d1fe8d470884ada4651e7be6bd`.
- Bộ cài ứng viên: `dist/exe/TraoDoi-Setup.exe` trong worktree này. Không đổi `current`, không tạo Release, không đẩy EXE hoặc mã nguồn lên kho public.
- Bản cài thật được kiểm lại ngày 02/10: **1.0.15**, build `7132b512da719f069eb78202`, vẫn ở `%LOCALAPPDATA%/TraoDoi/app`. Không cài đè hoặc thay hook thật trong lượt này.

## Phần đã triển khai

Telegram là giao diện thứ hai của app: Chat, Thảo luận, CHỐT/phương án/người nhận, dự án/việc mới/chọn/đóng/mở lại, cho phép trao đổi/thêm lượt, hậu tố riêng, trạng thái, lịch sử phân trang và tải toàn bộ `.txt`. Hành động đi qua cửa sổ dự án và lệnh lõi hiện có; không tạo kết nối AI riêng hoặc viết lại vòng review.

Token bảo vệ theo tài khoản Windows bằng DPAPI. Ghép tài khoản bằng mã ngắn hạn và xác nhận trên PC; chỉ chat riêng và numeric ID đã ghép. Không thêm framework, dịch vụ Windows, tác vụ khởi động, máy chủ ngoài hoặc thay chính sách hệ thống.

Yêu cầu có mã ổn định, bản xem trước đóng băng và kiểm lại cửa sổ/dự án/việc khi thực hiện. Tin đến quá muộn phải xác nhận kèm đích nhận rõ ràng. Kết quả gửi không chắc chắn không tự phát lại. Bản nháp GUI giữ riêng theo việc; hậu tố phát hiện xung đột khi lưu. Nội dung dài được giữ đầy đủ.

## Bằng chứng nguồn và kiểm thử

- Baseline trước sửa: 478 tests, OK (583,394 giây).
- TDD từng phần có ca RED trước sửa và GREEN sau sửa: owner adapter/rollback, API redirect, tài khoản giả, queue đúng thứ tự, đổi việc A→B→A, hậu tố CAS, tin cũ cần xác nhận, xem trước ghi đúng đích, export lịch sử, launcher Nuitka.
- Các lượt review độc lập về owner adapter, API, state, desktop và worker đã khép các phát hiện cụ thể. Đây là review nguồn và fixture, không chứng minh hành vi của AI thật.
- Full suite cuối: **583 tests, OK (skipped=1)**, 719,813 giây, exit 0. Một ca tạo symlink bỏ qua vì Windows không cấp quyền tạo symlink; không tắt hoặc đổi chính sách hệ thống để vượt qua. Log `full-suite-final-2.log`.
- Kiểm tra EXE vòng CHỐT/review: **13 tests OK**, 64,482 giây; `compiled-iterative.log`, cùng build ở trên. Kiểm lệnh tạo từ snapshot và các vòng sửa/review bằng EXE thật, không giả lập hành vi AI.
- Log nằm tại `.local-test/telegram-v2/` (Git bỏ qua); ledger chi tiết ở `.superpowers/sdd/2026-10-02-telegram-v2/progress.md`.

SHA-256 chứng cứ: full suite `bdec5fc6b2322206e1428efd13df3c82af5795f80a742a1d1573b31dcb50f60f`; biên nhận Setup `7b7dd0ce1c8afd817e23bf192105359c9fec1b68c77fb75f97aced5830772254`; log review EXE `2f3f27dc02e37806214811b9b51ee3a65f1657c4a113e8ea0c32bb5de2978c15`.

## Build và Setup thực tế trong hồ sơ tạm

Toolchain giữ nguyên: Python 3.14.5, Nuitka 4.2.1, Zig 0.16.0, NSIS 3.12. Build exit 0; cả hai EXE tự kiểm manifest thành công. Log `build-final-2.log`; biên nhận nối Setup/runtime/report ở `dist/exe/TraoDoi-Setup.build.json`.

`accept_telegram_exe.py` chạy chính Setup/EXE, mỗi đường dẫn home/profile/local/desktop đều nằm trong fixture riêng:

| Phép kiểm | Kết quả |
|---|---|
| Cài mới, hash runtime và shortcut | Đạt |
| Chưa cấu hình thì worker không bật | Đạt |
| GUI EXE tự mở đúng child EXE, đúng home | Đạt; PID/parent/path được đối chiếu |
| Kết nối lỗi không làm chết GUI | Đạt trong fixture proxy loopback luôn từ chối |
| Cài 1.0.15 rồi nâng 2.0.0, giữ lịch sử/cấu hình ngoài vùng quản lý | Đạt |
| Cài lại 2.0.0, giữ nguyên byte lịch sử | Đạt |
| Bộ cài cũ từ chối hạ bản, không đổi lịch sử/cấu hình | Đạt; exit 1 là kết quả mong đợi |
| Phục hồi runtime 1.0.15 đã xác minh + cấu hình, không ghi đè lịch sử bằng backup | Đạt; EXE cũ đọc lại lịch sử được |

Biên nhận máy: `.local-test/telegram-v2/setup-acceptance-final/receipt.json`. Dùng token giả và proxy loopback không chuyển tiếp; không gọi Telegram thật. Bài thử launcher đã thất bại với gói trước sửa và qua trên gói cuối; lỗi là Nuitka trỏ `sys.executable` tới `python.exe` không được phân phối, nay chạy chính EXE đang mở.

Các lệnh nghiệm thu chính (chạy tại worktree ứng viên):

```powershell
& 'D:\TraoDoi-Build-20260911\Python314\python.exe' -B -m unittest discover -p 'test_*.py'
& 'D:\TraoDoi-Build-20260911\Python314\python.exe' -B accept_telegram_exe.py --runtime build/exe/TraoDoi.dist --setup dist/exe/TraoDoi-Setup.exe --previous-runtime C:/Users/Admin/AppData/Local/TraoDoi/app --output .local-test/telegram-v2/setup-acceptance-final
& 'D:\TraoDoi-Build-20260911\Python314\python.exe' -B accept_iterative_review_exe.py 'C:\Users\Admin\.codex\worktrees\traodoi-telegram-v2\traodoi\build\exe\TraoDoi.dist\TraoDoi.exe'
```

Script Setup yêu cầu thư mục output chưa tồn tại để không ghi đè chứng cứ cũ. Đường dẫn runtime 1.0.15 chỉ được đọc/sao chép, không chạy cài vào môi trường thật.

## Phần chưa nghiệm thu

- Chưa có token thật, chưa ghép điện thoại, chưa chứng minh gửi/nhận Telegram thực tế, gián đoạn mạng thật hoặc phản hồi Claude Desktop/Codex thật qua Telegram.
- Chưa cài ứng viên lên môi trường đang sử dụng hoặc phát hành bộ cài private. Không dùng kết quả unit test/Setup làm bằng chứng hội thoại thật.
- Máy phải bật, app và các phiên đúng dự án phải hoạt động; không tự đổi sleep hoặc cài service. Telegram không giữ vô hạn tin chưa nhận khi máy offline.
- Rollback đã thử bằng phục hồi runtime có kiểm chứng; không hứa bấm bộ cài 1.0.15 để hạ bản vì installer chủ động chặn.

## Việc tiếp theo của chủ dự án

Chuẩn bị bot riêng bằng BotFather. Token sẽ nhập trực tiếp trong cửa sổ **TELEGRAM → Kiểm tra và lưu token**, không dán vào Git hoặc báo cáo. Ghép đúng tài khoản bằng mã app tạo và xác nhận trên PC. Sau đó nghiệm thu điện thoại ↔ app trên dự án thử, gồm Chat, Thảo luận, CHỐT một/hai bên, sửa và review lại, mất kết nối, đổi việc giữa soạn và xác nhận. Chỉ sau bằng chứng này mới chuyển ứng viên thành bản đang dùng.
