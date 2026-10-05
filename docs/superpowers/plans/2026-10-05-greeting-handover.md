# Kết nối ngay sau một lời chào — kế hoạch và biên bản

> Thực hiện trực tiếp theo quyền chủ dự án ngày 05/10/2026: điều tra, vá, build và cài. Dùng TDD, verification-before-completion và review độc lập trước build.

**Goal:** Một tin trực tiếp trong ô mới cùng dự án chuyển kết nối; thông báo nền của ô cũ không được giành lại. Cả Codex và Claude biết đã kết nối và xử lý trao đổi cần phản hồi ngay trong lượt đó.

**Architecture:** Giữ bind_session và chính sách lần bind trực tiếp thành công sau cùng thắng. Sửa phân loại UserPromptSubmit của Claude; thêm biên nhận kết nối chỉ là thông tin, không cấp quyền thực thi. Hook đưa lệnh join chính xác để đọc metadata hiện hành, không hỏi người dùng chọn lại phiên. Cập nhật template Codex và banner dùng chung.

**Tech Stack:** Python hiện có, unittest, Nuitka/NSIS hiện có; không dịch vụ hoặc framework mới.

## Bằng chứng và quyết định

- Base private: 3d5bf1d02e3e24637a9d65631fa29c6d2722fc3e (2.0.3), worktree đã gắn với task; nhánh codex/fix-greeting-handover.
- Claude mới 911a9b54 được bind 07:31:06; Stop cũ d0a28865 nhả khóa vì session_changed 07:31:07. Nhưng task-notification của watcher cũ lúc 07:31:51 kích UserPromptSubmit lúc 07:31:52, bind ngược lại. Phiên mới phải hỏi chủ chọn phiên 07:33:02. Đây là lỗi phân loại thông báo nền, không phải một tin chủ gõ lại.
- Codex lượt chào chạy workspace-write/on-request, gặp PermissionError; kết nối thành công 07:58 sau yêu cầu quyền. Lượt sau đã full access/never. Không sửa config quyền hoặc bảo vệ Windows; biên nhận phải phân biệt thành công với lỗi.
- Chọn vá tại hook và đầu ra join. Không thêm registry/session manager riêng; không yêu cầu nút chuyển phiên thủ công; không reset cursor để chạy lại lịch sử.

## Ràng buộc

- Chỉ tin trực tiếp đổi receiver; Stop, SessionStart, task-notification, TRAODOI_WAKE và scheduled không giành lại phiên. Người dùng nhắn lại ô cũ vẫn được chuyển về ô cũ.
- Biên nhận không là CHỐT, REWORK hoặc discussion grant. Peek/hook preview không consume cursor; lịch sử không khôi phục quyền đã đọc. Giữ snapshot và chống gửi trùng.
- App rỗng vẫn xác nhận đã nhớ phiên; thiếu app/stale/sai project/permission denied không báo connected.
- Không gửi tin thử vào Salework hoặc sửa dữ liệu nghiệp vụ. Giữ source và EXE 2.x private. Sao lưu trước cài; bảo toàn Telegram, lịch sử, cấu hình.

## Thực hiện

- [x] Đọc trace hai nền tảng, xác định nguyên nhân; CodeGraph sync/explore và source hook/join.
- [x] TDD: viết test hook ô mới chào, task-notification ô cũ, wake ô cũ, lời chào thật quay lại; chạy đỏ trước sửa. Test receipt cho app rỗng/có việc, không cấp quyền hoặc đổi cursor từ preview, lỗi quyền không receipt.
- [x] Sửa tối thiểu traodoi.py; hướng dẫn install.py, banner, docs. Kiểm lệnh join sinh sẵn chạy thật trong home tạm, gửi phản hồi bằng snapshot và chống trùng.
- [x] Chạy nhóm regression rồi full unittest. Review độc lập diff; đóng các finding trước build.
- [x] Tăng 2.0.4, build pinned toolchain; nghiệm thu EXE hook/join và Setup cô lập nâng từ 2.0.3.
- [x] Sao lưu runtime/home/settings, đóng GUI có kiểm soát, cài Setup, verify manifest/bảo toàn, mở GUI đúng project, kiểm worker/binding. Ghi giới hạn nghiệm thu AI thật.
- [x] Commit nguồn/test/biên nhận với Co-Authored-By; push nhánh private, không publish public. Commit bản vá `bbf54d64289f20e120642eadafe88930086021fc` đã đối chiếu SHA remote; kho PRIVATE.

## Lệnh kiểm tra

`python -B -m unittest test_greeting_handover test_initial_connection test_join_errors test_hook_worktree test_hook_diagnostics test_trusted_decisions test_discussion_authority`

`python -B -m unittest discover -p 'test_*.py'`

Build và Setup theo docs/RELEASING.md; log và acceptance JSON ở .local-test; bằng chứng cài thật ở .local-test/upgrade-2.0.4. Bản cũ giữ trong thư mục backup, không xóa dữ liệu thật để rollback.

### Nhật ký kiểm tra nguồn

- Regression ban đầu: 5 tests / 7 failures đúng receipt thiếu và background giành phiên; đã loại import fixture gây unittest đếm trùng.
- Nhóm initial/join/hook/authority đạt 98 tests. Review độc lập phát hiện Claude thiếu body câu hỏi đã được phiên cũ đọc; thêm test đỏ rồi sửa full=changed chỉ trên advisory preview. Sáu tests mới đạt. Reviewer kiểm 54 tests và probe quyền lịch sử, đóng finding.
- Full suite lượt đầu: 618 tests, chỉ 1 failure do test phiên bản còn ghim 2.0.3 (skip1); đã cập nhật cả version và WindowsVersion về2.0.4. Nhóm release+handover13 tests và authority54 tests đạt. Đang chạy lại full suite cuối trên nguồn đã chốt.
- Toolchain venv cũ trỏ Python314 đã không còn ở C:. Dùng bản Python3.14.5 sẵn tại D:/TraoDoi-Build-20260911/Python314, PYTHONPATH trỏ thư viện Nuitka4.2.1 cũ; PATH Zig0.16.0 và NUITKA_CACHE_DIR chỉ đặt cho tiến trình build. Không sửa Python/PATH toàn máy.
- Full lượt kế có 4 lỗi test nhập liệu Windows khi chạy cùng nghiệm thu GUI; chạy riêng 10 tests input đạt, không sửa mã input. Lượt cuối tuần tự chuẩn: **619 tests, OK (skipped=1)**, 368,464s, exit0. Không kết luận chắc nguồn ký tự xen vào ở lượt lỗi.
- EXE 8 cases đạt; Setup cài mới/nâng/cài lại/bảo toàn/chặn hạ/restore đạt. Đã cài thật 08:46:15, exit0; GUI 2.0.4 PID45020, worker65476 running. 1.797 tệp backup được so hash, 16 tệp dữ liệu quan trọng giữ nguyên, config quyền/bindings không đổi. Xem docs/receipts/2026-10-05-greeting-handover-2.0.4.md.
- Chưa thực hiện một lượt AI thật trong ô mới; không gửi tin vào Salework/Telegram để thay cho chủ. Test EXE mô phỏng chính payload gây lỗi và kiểm state thật trong home tạm.
