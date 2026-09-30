# Kiểm lại và cài bản chính thức 1.0.12

**Goal:** Kiểm bản vá Chat/Thảo luận đã commit, build đúng nguồn và nâng cấp máy chủ dự án từ 1.0.10 lên 1.0.12.
**Architecture:** Giữ pipeline Nuitka/NSIS, snapshot Git bất biến trên D, biên nhận source/build/hash, bộ cài transaction hiện có. Không thêm framework hoặc sửa luồng không liên quan.
**Tech Stack:** Python 3.14.5, Nuitka 4.2.1, Zig 0.16, NSIS 3.12, unittest.

## Phạm vi đã được duyệt

- User: “kiểm kĩ lần nưa ok thì cài luôn đi”. Đây là quyền build/cài mới, thay phạm vi source-only của bước trước.
- Nguồn bắt đầu `5891472`; bản vá `543a327`. Tiếp tục nhánh `codex/fix-discussion-chat-authority`, không merge/push/public source hay bộ cài.
- Chỉ bản chính thức 1.x cho máy này. Tăng 1.0.12 để phân biệt candidate 1.0.11 cũ. Không sửa/bật trial DEMO.
- Giữ lịch sử, cấu hình không do TraoDoi quản lý, tài khoản, CodeGraph và Superpowers. Không tác động bảo mật Windows.
- Cập nhật phần hướng dẫn/hook do installer quản lý là một phần của cài nâng cấp. Không tự đóng Claude/Codex hoặc mượn phiên dự án khác.
- Kiểm tự động với EXE/hook trên bus tạm không được gọi là auto wake từ Desktop thật. Phiên Claude đang mở có thể cần người dùng mở lại để nạp hook mới.

## Thực hiện

- [x] Review độc lập diff `2e885d0..5891472`, ưu tiên quyền mới/ACK/snapshot/giới hạn review và đường cài. Không còn blocker nguồn đã xác nhận; `.local-test/authority-012/preinstall-review.md`. Dry merge cấu hình thực giữ phần không do TraoDoi quản lý.
- [x] Cập nhật VERSION/RELEASE_DATE/RELEASE_NOTES + CHANGELOG/README và test danh tính 1.0.12. Full suite 427 tests, OK, 155.852s, exit 0; `.local-test/authority-012/source-final-green.txt`. Log trước đó còn giữ: chỉ fail assertion số 1.0.11 cũ.
- [x] Snapshot commit `83c32e9bd6b10d73b5f99f04354682f2207c127b`, build 237.62s; runtime `22eff91cbe6a7d90fb5b1e69`, 953/953 file khớp. Package/privacy/compiler audit đạt; cả ba PE có version số `1.0.12.0`. Candidate cũ giữ nguyên.
- [x] EXE cô lập: join 9 test, transport 5 test, Discussion, report/Windows contention, Claude wake/worktree và review 2 test đều đạt. Setup thật: cài mới 1.0.10, nâng 1.0.12, cài lại, từ chối hạ về 1.0.10, cài mới 1.0.12; giữ dữ liệu và 7 artifact của máy chủ. Lỗi test review đọc nhầm banner đã sửa đúng cột metadata, 3 regression tests đạt; giữ toàn bộ log đỏ. Không đổi runtime/Setup sau build.
- [x] Backup `D:/TraoDoi-PhatHanh/rollback/1.0.10-before-1.0.12-20260930-225210`: runtime + 317 file dữ liệu + 4 cấu hình; snapshot bổ sung ngay trước Setup. Đóng GUI bằng CloseMainWindow, không kill Claude/Codex/hook. Setup 1.0.12 /S exit 0.
- [x] Bản đã cài khớp manifest candidate, cả hai launcher verify exit 0; 11 history file giữ nguyên tiền tố, 4 file cấu hình/preferences/bindings giữ nguyên, managed guidance/hooks khớp merge đã kiểm. `current` nội bộ lên 1.0.12; GUI PID 63104 đúng Salework/thread cũ, title có v1.0.12, Responding=True. EXE đã cài chạy join acceptance 9/9 trên bus tạm, exit 0.
- [x] Báo cáo `docs/releases/1.0.12.md` và commit bàn giao. Không push hoặc công bố qua mạng; chỉ cập nhật bộ cài current trên máy.

## Baseline

Trước cài: runtime 1.0.10/build `3e935aa5ea47c1ec9b12cea1`. GUI PID 30048, đường dẫn chuẩn `%LOCALAPPDATA%/TraoDoi/app/TraoDoi-GUI.exe`. `current/release.json` là 1.0.10. Join bắt buộc đầu lượt trả rỗng; không gửi/poll bus sản xuất.

## Kết quả

Đã cài và mở lại bản chính thức 1.0.12. Automatic Desktop wake sau nâng cấp chưa được chứng minh bằng một lượt đối đáp live; không dùng GUI heartbeat hoặc synthetic hook làm bằng chứng đó. Nghiệm thu Desktop trước cài là manual source join, đã ghi riêng trong diagnostics. Các phiên mở trước khi nâng cấp cần nạp hướng dẫn/hook mới; không tự đóng Claude/Codex của người dùng.
