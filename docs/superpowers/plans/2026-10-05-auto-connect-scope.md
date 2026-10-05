# TraoDoi 2.0.7 — giới hạn tự kết nối theo dự án

Base: `7eaef18acb0b5f392c258b47be812105942dcc2b`. Nhánh `codex/fix-auto-connect-scope`, dùng worktree phát hành hiện có.

## Nguyên nhân và phạm vi

Hướng dẫn Codex toàn cục gọi `join --bind` ở mọi lượt người dùng. Từ 2.0.6, yêu cầu bind chủ động với app_missing/heartbeat_stale trả lỗi rõ. Kết hợp hai điều này khiến dự án không được chọn cũng báo lỗi TraoDoi. Đã đối chiếu chat LUONG: lệnh phát sinh từ lượt người dùng, không phải wake, không nhận nội dung Salework; app registry/bindings chỉ có Salework.

Sửa tại runtime và template installer. Không sửa dữ liệu kênh thật, không gửi tin thử vào Salework, không thay quyền Windows, không thêm dịch vụ/framework. Nguồn và EXE 2.x giữ private.

## Thiết kế

- Thêm `join --auto-bind`, loại trừ với `--bind`. Tự kết nối chỉ khi tìm được app sống đúng dự án hoặc duy nhất một app trong cùng Git theo resolver hiện có.
- Không có app phù hợp / heartbeat cũ / fallback mơ hồ: mã 0, không output, không tạo state hay đổi binding/cursor. Đây là không áp dụng, không phải xác nhận đã kết nối.
- Kiểm tra chỉ đọc trước bind; vẫn kiểm lại trong transaction. Nếu app đóng giữa hai bước, bỏ qua yên lặng. Lỗi I/O/state thật vẫn báo lỗi; không nuốt lỗi tùy tiện.
- `join --bind` chủ động giữ chẩn đoán 2.0.6; join wake không bind giữ kiểm tra owner. Auto-bind thành công dùng nguyên luồng bind/read/metadata hiện có, không sửa snapshot, CHỐT, review, chống trùng.
- Template Codex dùng auto-bind cho lượt trực tiếp; wake/compose bỏ cả hai cờ. Hướng dẫn rõ không báo app vắng mặt, không retry/fallback sang bind khi auto im lặng. Claude hook hiện tự bỏ qua dự án không mở; kiểm hồi quy, không thay cơ chế origin.

## Ledger

- [x] Test đỏ tái hiện từ command template và chế độ auto; dự án khác không bị chạm.
- [x] Vá nhỏ runtime/template; test xanh greeting, worktree, lỗi thật, explicit bind, race đóng app, background không giành phiên.
- [x] Review độc lập và toàn bộ suite; không coi test cô lập là đối đáp AI thật.
- [x] Bump 2.0.7, build; EXE/installer acceptance home tạm; bảo toàn 2.0.6 để rollback.
- [x] Backup, cài và mở máy hiện tại; đối chiếu runtime/hash, cấu hình và dữ liệu bảo vệ. Không thử tin thật.
- [x] Ghi receipt nguồn/test/build/cài/giới hạn; commit Co-Authored-By và push nhánh private.

## Lệnh kiểm tra

Python: `D:/TraoDoi-Build-20260911/Python314/python.exe`.
Focused: `python -B -m unittest test_auto_connect_scope test_join_errors test_initial_connection test_direct_worktree_handover test_wake_origin_regressions`.
Full: `python -B -m unittest discover -p 'test_*.py'`.
Build/installer theo `docs/RELEASING.md`; lưu log `.local-test/`, biên nhận trong `docs/receipts/`.

## Bằng chứng đang có

- `.local-test/auto-connect-red.log`: 13 regression thất bại trước sửa. Riêng test thực thi command template tái hiện exit 2/app_missing ở dự án không mở, không phải chỉ kiểm chuỗi.
- `.local-test/auto-connect-green.log`: 51 tests đạt, 12.684s. Reviewer chạy riêng cũng 51 tests đạt.
- Full suite `.local-test/full-2.0.7.log` và build `.local-test/build-2.0.7.log` đang chạy; chưa gọi đó là đạt.
- Backup runtime, Setup, Codex AGENTS/config và Claude settings 2.0.6 tại `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.7-20261005`; runtime manifest và Setup SHA-256 khớp trước build.
- Khi giao bản: phiên Codex còn giữ hướng dẫn cũ trong context có thể vẫn gọi explicit --bind. Installer sửa hướng dẫn bền vững; không giả vờ đã thay instruction trong bộ nhớ mọi cuộc chat, không gửi tin hay restart Codex tự động.

- Full suite PASS: 650 tests, skipped=1, 343.392s, exit 0; SHA-256 log `bdce8c9cc6b73eb27e63068a6d9a2a6e303b9cc46a6f3b6bd4fbe5c141a78958`.
- Review độc lập: không có finding cần sửa; 51 focused + 7 checks auto-bind về frozen CHỐT/review, output failure và giả metadata đạt.
- Build PASS: 2.0.7 / `798002026e85dcda6654324c`, 954 files; CLI/GUI/Setup 2.0.7.0. Setup SHA-256 `095c557700d57dbbf08ed9686d7dddab04fabb965a70a4d974b770b2b504254c`.
- EXE PASS: auto scope 6 cases; initial/worktree 11 cases; wake/origin 5 nhóm; iterative 13 tests. Các command installer thực sự được chạy với home tạm; chưa xem đó là AI Desktop live.
- Installer acceptance PASS. Backup 2.065 files; cài thật exit 0 lúc 14:55:53. Readback giữ 16 tệp bảo vệ/config/bindings; GUI48024 mở Salework, Telegram87556 running sau bước connecting. Nguồn `39842688b515e60279650ce88f74f21d9505f646` đã push private, SHA remote khớp. Chi tiết trong `docs/receipts/2026-10-05-auto-connect-scope-2.0.7.md`.
