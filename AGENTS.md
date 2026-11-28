# Ghi nhớ khi bảo trì

## Tin đánh thức Codex và lỗi cuộn

Trước khi sửa `queue_codex_once`, cơ chế wake, hoặc đóng gói/nâng cấp bridge,
đọc [hồ sơ lỗi cuộn ngày 2026-10-21](docs/diagnostics/2026-10-21-codex-wake-scroll.md).

- Giữ tin `[TRAODOI_WAKE]` hiển thị trong Codex ngắn. Không nhúng lại toàn bộ
  hướng dẫn giao thức vào `codex queue --message`.
- Giữ đầy đủ hướng dẫn trong tệp UTF-8 có tên theo SHA256 nội dung; ghi thành
  công trước khi queue, và giữ tệp của các wake cũ còn có thể được xử lý.
- Giữ chống gửi trùng, snapshot, binding và ranh giới quyền như trước. Không
  chữa lỗi cuộn bằng cách reset cursor, phát lại tin hay chuyển session.
- Chạy các test được ghi trong hồ sơ khi thay đổi phần này. Không kết luận
  lỗi cuộn thật đã hết chỉ dựa trên unit test hoặc mô hình giao diện cô lập.

## 7 bản vá macOS và tối ưu idle loop (2026-11-28) — KHÔNG ĐƯỢC GHI ĐÈ

Trước khi đóng gói, cài đè lên MacBook, cắt bản phát hành mới hoặc gộp nhánh
chính, đọc [hồ sơ 7 bản vá macOS ngày 2026-11-28](docs/diagnostics/2026-11-28-mac-audit-7-fixes.md).

- **KHÔNG** đóng gói/cài đè lại TraoDoi lên MacBook (hoặc cắt bản phát hành mới)
  từ nhánh cũ (`claude/telegram-mirror` hoặc commit `13c4988` rời); mọi bản dựng
  và phát hành mới phải xuất phát từ nhánh đã hợp nhất (`main` / `antigravity/traodoi-4.1.1` / `antigravity/fix-traodoi-idle-loops` / `antigravity/fix-macos-4.1.1`) chứa đủ **cả** commit `06388ca` **và** 7 bản vá MacBook ngày `2026-11-28`.
- Phải giữ nguyên 7 hạng mục đã vá thực tế trên `macOS 27.0.1` + Python `3.14.10`:
  1. `install.py` (`antigravity_full_loop_access_grants`): nhánh regex POSIX an toàn cho đường dẫn `Application Support` có dấu cách (kèm test `posix_home_space` trong `test_antigravity_three_agent.py` và `test_macos_411_fixes.py`).
  2. `traodoi.py` (`_antigravity_command_note`): truyền `POSIX_COMMAND_NOTE` ở cả 3 luồng bật Antigravity trên macOS (không rơi về `WINDOWS_COMMAND_NOTE`).
  3. `traodoi.py` (`cmd_view` / `tk::mac::Quit`): gắn `WM_DELETE_WINDOW` và `tk::mac::Quit -> close_view` cho cả bản cài nguồn macOS.
  4. `traodoi_mac_autostart.py` (`_front_pid`): parse thêm định dạng `pid = <N>` nhiều dòng của `/usr/bin/lsappinfo info -only pid` trên `macOS 27.0.1`.
  5. `traodoi_autonomy.py` (`_read_process_command`): trên macOS ưu tiên `MacBackend.raw_command(pid)` (`sysctl KERN_PROCARGS2`) trước khi fallback `ps`.
  6. `install_mac_app.py` (`_legacy_current`): dùng `version_tuple(VERSION)` thay ngưỡng cứng `(4, 0, 9)`.
  7. `install_mac.py`, `install_mac_app.py`, `traodoi_codex_queue.py`, `traodoi_mac_autostart.py`, `traodoi_mac_bundle.py`: bắt `xml.parsers.expat.ExpatError` (và `plistlib.InvalidFileException` còn thiếu) quanh `plistlib.load`/`loads`.
- Lưu ý đồng bộ hiện tại:
  - **Git** (`main`, `antigravity/traodoi-4.1.1`, `antigravity/fix-traodoi-idle-loops`, `antigravity/fix-macos-4.1.1`) đã hợp nhất đủ `13c4988` + `06388ca` + 7 bản vá Mac + test.
  - Bản `TraoDoi.exe` đang chạy trên Windows (`13c4988`) hiện vẫn **chưa** rebuild lại từ commit hợp nhất; bản đang chạy trên MacBook đã có đủ 13 file khớp byte nhưng `install-manifest.json` còn giữ `source_sha: 13c498837e4f47902f0353ffb68a8c2e99f25af3` cho tới lần đóng gói/cài kế tiếp từ commit thống nhất.

