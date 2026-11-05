# ClaudeGPT - MÃI LÀ ANH EM cho macOS (3.2.8)

Từ **3.2.8**, Windows và macOS dùng chung phiên bản và source commit. Bản vá
này hợp nhất Windows 2.2.6 cùng các vá SessionStart/ClaudeTele/Telegram và
dòng Mac 3.2.7, giữ Keychain, AppKit, khóa POSIX và wake ngắn. Chưa có tính năng 4.0.
Checkout phân phối theo nhánh `main` trong repository hiện có; các nhánh/worktree
cũ được giữ lại, không pull/reset đè thay đổi cục bộ. Pull nguồn không tự cập nhật
runtime đã cài; cần chạy bộ cài và mở lại cửa sổ TraoDoi.

Lịch sử trước 3.2.8: nguồn Windows được nhập vào `upstream/windows`, rồi merge sang `macos/3.x`.
Bản 2.2.6 lấy từ snapshot build `official-2.2.6-notice-codex-20261021` (commit
`74813e3`). Commit Mac `e2785e8` đã được hợp nhất trở lại nguồn chung cho 3.2.8.
Repository là private: tải Release bằng trình duyệt đã đăng nhập tài khoản có quyền
hoặc `gh` đã đăng nhập; không cần tạo token mới nếu đã có quyền. Kiểm SHA256 của
gói tải về theo tệp hashes của Release trước khi cài, không chép bí mật vào lệnh/tài liệu.

Khi bảo trì wake/Codex, đọc [hồ sơ lỗi cuộn và quy tắc chống tái phạm](docs/diagnostics/2026-10-21-codex-wake-scroll.md).
Tin đánh thức phải ngắn; hướng dẫn đầy đủ nằm trong tệp cục bộ, không nhúng lại
toàn bộ vào nội dung hiển thị của Codex.

## Yêu cầu

- Mac Apple Silicon. Đã kiểm trên macOS 26.6.2, M1.
- Python bản python.org 3.14 có Tk 9 tại
  `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`.
  Python 3.9 của hệ thống và Python Homebrew (thiếu `_tkinter`) không dùng được.
- Claude.app (Claude Code) và ChatGPT.app (Codex) đã cài và đăng nhập. Codex CLI
  được tìm thấy trong `ChatGPT.app/Contents/Resources/codex-cli/bin/codex`.

## Cài và cập nhật

Chạy trong thư mục dự án:

```sh
./INSTALL-MAC.command
```

Bộ cài làm các bước sau:

- Kiểm Python/Tk, Codex CLI và cấu hình hiện có.
- Sao lưu `~/.claude/settings.json` và `~/.codex/AGENTS.md` vào `~/.traodoi/backups/`.
- Cài runtime vào `~/Library/Application Support/TraoDoi/app`.
- Ghép hook Claude và khối hướng dẫn Codex. Cấu hình khác của bạn được giữ nguyên.
- Tạo ứng dụng mở `~/Applications/ClaudeGPT - MÃI LÀ ANH EM.app` và một liên kết
  trên Desktop.

Chạy lại lệnh trên để cập nhật. Chạy lại nhiều lần không tạo hook trùng.
Sau khi cập nhật, đóng rồi mở lại các cửa sổ TraoDoi đang chạy để dùng mã mới.

## Mở nhiều dự án

- Mỗi dự án có một cửa sổ riêng. Trong cửa sổ đang mở, bấm **MỞ DỰ ÁN KHÁC...**
  để mở thêm cửa sổ cho dự án khác.
- Bấm lại ứng dụng trên Desktop hoặc Dock chỉ đưa cửa sổ đang chạy lên trước
  (macOS không mở thêm bản thứ hai). Mở lại đúng dự án đã có cửa sổ cũng chỉ đưa
  cửa sổ đó lên, không tạo cửa sổ trùng.
- Trong Claude.app và ChatGPT.app, mở một phiên mới đúng thư mục của từng dự án.
  Phiên ở thư mục con không có Git được gắn về dự án cha gần nhất đang có cửa sổ.
- Agent chỉ nhận tin của việc đang được chọn trong cửa sổ của dự án đó.

Lịch sử trao đổi nằm ở `~/.traodoi` (hoặc `TRAODOI_HOME`). Trên Mac, đây là lịch sử
riêng; không lấy binding hay cursor từ máy Windows.

## Gỡ tích hợp

```sh
./INSTALL-MAC.command --uninstall
```

Lệnh này gỡ hook, khối Codex, ứng dụng mở và runtime. Dữ liệu `~/.traodoi` được giữ.

## Khác biệt so với Windows

- Dán ảnh hoặc tệp từ clipboard bằng **Command+V**.
- Token Telegram lưu trong **Keychain** của người dùng. File chỉ ghi tên mục Keychain.
- Lệnh sinh sẵn cho agent là lệnh **POSIX shell**. Agent chạy nguyên văn một lần, không sửa.
- Định danh dự án theo đúng tên lưu trên đĩa, nên `Desktop/code` và `Desktop/CODE`
  là một kênh.
- Cửa sổ chạy bằng Python.org, nên Dock và thanh menu có thể hiện chữ "Python".

## Kiểm thử

```sh
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py
```

Runner đóng stdin của test và có watchdog cho từng test (`TRAODOI_TEST_TIMEOUT`,
mặc định 120 giây): test chạy quá giờ thì in stack và trả mã thoát 3. Unit test
không ghi vào Keychain thật. Hai phép thử thật phải bật riêng:

- `TRAODOI_TEST_CASE_SENSITIVE_VOLUME=1`: tạo và gắn tạm một ảnh đĩa APFS phân
  biệt hoa thường, sau đó tháo ra.
- `TRAODOI_TEST_KEYCHAIN=1`: ghi, đọc rồi xóa mục `TraoDoi Telegram Test`. Phải
  chạy trong phiên đăng nhập GUI; phiên SSH bị macOS chặn (-25308).
