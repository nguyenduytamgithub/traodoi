# ClaudeGPT - MÃI LÀ ANH EM cho macOS (3.x.x)

Dòng **3.x.x** là bản macOS của TraoDoi, tách riêng khỏi dòng Windows 2.x.x.
Dự án này nằm ở `~/Desktop/CODE/traodoi-mac`, nhánh `macos/3.x`. Commit import
`1c44203` lấy nguyên working tree Windows 2.2.4 (base `dd4f56a`). Từ đó đến nay
không có thay đổi nào được đưa ngược về repo Windows.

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
