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
- [ ] Dùng pipeline snapshot có sẵn, phiên bản 1.0.12, build ra `D:/TraoDoi-PhatHanh/candidates/1.0.12`. Đối chiếu hash Git/snapshot/working tree, manifest runtime và resource của CLI/GUI/Setup. Không thay bytes candidate cũ.
- [ ] Nghiệm thu EXE cô lập: Chat không ACK được, Discussion intent/peek/giả/lịch sử, frozen snapshot/duplicate, report/wake Windows, review. Kiểm Setup thật trong layout tạm giữ cấu hình/lịch sử. Không cài thật trước khi đạt.
- [ ] Backup dữ liệu/home và cấu hình + giữ runtime 1.0.10; ghi hash. Đóng riêng GUI TraoDoi có đúng đường dẫn; chạy Setup 1.0.12 /S. Lỗi thì giữ bằng chứng, không lặp mù; xác minh rollback trước xử lý tiếp.
- [ ] Xác minh app đã cài: hash manifest trùng candidate, cả hai launcher verify, managed guidance/hooks giữ phần ngoài marker; lịch sử còn nguyên. Cập nhật bộ cài `current` nội bộ sau nghiệm thu, mở GUI mới theo đúng dự án đang dùng. Ghi chính xác bằng chứng runtime/kết nối, phần Desktop wake chưa chứng minh và cách nạp lại hook.
- [ ] Lưu báo cáo release/install, commit kết quả, bàn giao phiên bản/đường dẫn rollback và giới hạn. Không push/publish.

## Baseline

Trước cài: runtime 1.0.10/build `3e935aa5ea47c1ec9b12cea1`. GUI PID 30048, đường dẫn chuẩn `%LOCALAPPDATA%/TraoDoi/app/TraoDoi-GUI.exe`. `current/release.json` là 1.0.10. Join bắt buộc đầu lượt trả rỗng; không gửi/poll bus sản xuất.

## Kết quả

Review và full suite đạt. Chuẩn bị build snapshot từ commit metadata; chưa thay bản cài.
