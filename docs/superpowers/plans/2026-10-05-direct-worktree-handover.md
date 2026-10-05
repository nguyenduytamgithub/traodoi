# Chuyển phiên bằng tin trực tiếp khi Claude/Codex đang ở worktree

Yêu cầu nối tiếp đã được chủ duyệt: điều tra, vá đúng chỗ, build/cài; không buộc chào thêm hoặc chọn phiên cũ/mới. Base `d72bc07`, runtime 2.0.4.

## Bằng chứng và thiết kế tối thiểu

- Báo cáo `join --bind` chỉ thành công khi có tin mới chưa đúng: transcript ghi hai lần output rỗng 08:46:58 và 08:47:07, trước khi GUI mở lại 08:47:21 trong đợt cài. Lúc 08:52:16 lệnh cùng EXE ghi bền vững cả bindings và app sang 911a9b54. Readback nhiều lần tới 08:55 vẫn đúng, không có dấu hiệu GUI tự đổi về cũ.
- Lỗi còn lại có thật: UserPromptSubmit 08:47:34/08:48:46 ở worktree không tìm thấy parent khi session đã mất ownership. `session_project` chỉ tìm parent đã thuộc session; tin trực tiếp vì vậy cũng bị chặn như Stop nền.
- Tách đúng ý định: `session_project(..., for_bind=True)` dành riêng `join --bind` hoặc prompt trực tiếp hợp lệ. Exact live app luôn ưu tiên; nếu không có exact app, chỉ nhận duy nhất một live project cùng Git common directory. Không đoán khi có hai đích; repo khác hoặc app stale không nhận. Không thêm file trạng thái/service/framework.
- Stop, SessionStart, compose, join không bind, task-notification, TRAODOI_WAKE và scheduled vẫn dùng routing owner-only. Chào/tin trực tiếp hợp lệ trong worktree được chuyển giống tin trực tiếp ở root, không cần quyền owner cũ. Hướng này thay chính sách cũ cố ý chặn mọi phiên mới trong worktree; phạm vi mới là yêu cầu chuyển ô dễ dàng của chủ, không cấp quyền sửa/chạy nghiệp vụ.
- Không đổi cmd_bind ghi state, GUI heartbeat, reply snapshot/cursor/CHỐT/review. Thêm test không có unread và heartbeat liên tiếp để kiểm chính giả thuyết trong báo cáo.
- Lựa chọn đã loại: ép sửa bindings thật (che lỗi), tự bind trong Stop (giành phiên), registry theo dõi cửa sổ mới (không cần).

## Thực hiện

- [x] TDD đỏ: direct Claude/worktree và Codex bind/worktree đổi được cả state kể cả channel rỗng/đã đọc; heartbeat không đổi ngược. Background, khác repo, hai app, exact app và quyền lịch sử giữ đúng.
- [x] Sửa chỉ routing/intention; review độc lập và nhóm test liên quan. Đối chiếu điểm cần thay ở test policy cũ, không đổi assertion chỉ để xanh.
- [x] Tăng 2.0.5; full test chạy tuần tự; build và EXE acceptance trong Git worktree tạm, cài đè cô lập. 627 tests OK (skip1), 11 EXE cases pass; Setup fresh/upgrade/reinstall/preservation/downgrade refusal/restore pass.
- [x] Sao lưu runtime/home; cài thật theo RELEASING, giữ cấu hình/lịch sử, mở đúng project, verify. Không gửi tin/CHỐT hay làm nghiệp vụ Salework. Readback09:23:07 worker running; mapping đúng và config giữ nguyên.
- [x] Commit/push private với Co-Authored-By, biên nhận riêng từng tầng. Commit bản vá c4882d5d37f068f5b3fa7dfb1e7f5f27e451044f đã đối chiếu SHA remote, kho PRIVATE. AI end-to-end chưa thử đã nêu rõ.

## Tiến độ kiểm chứng

- `worktree-handover-red.log`: 7 tests, 6 failures trước sửa. Sau sửa: nhóm 41 tests và 124 tests authority/bridge đạt. EXE 2.0.4 cũng thất bại đúng tình huống worktree trong `worktree-exe-2.0.4-red.log`, toàn bộ home tạm.
- Reviewer phát hiện candidate worktree đã xóa vẫn khớp Git qua ancestor, gây kết nối sai/nhầm ambiguity. Thêm regression hai biến thể đỏ, thêm `_current_project(candidate)` trong try rồi chạy 23 tests xanh. Reviewer kiểm lại riêng regression và đóng P2. Full suite đang chạy bị dừng trước sửa, không được tính là nghiệm thu; khởi chạy lại `.local-test/full-suite-2.0.5-final.log`.
- Bản sửa chỉ thay traodoi_bridge.py/session_project và hai entrypoint direct trong traodoi.py; không sửa cơ chế lưu binding/GUI heartbeat. Cập nhật release notes cũ vốn nói chặn mọi phiên mới trong worktree để không mâu thuẫn policy mới.
- Build2.0.5 c96d314683605d102dfdf2b0 và cài thật exit0 09:21:20. GUI58360, worker44636. 1.858 tệp backup so hash; 16 tệp quan trọng giữ nguyên. Readback09:23:07 cả binding trỏ đúng911a9b54, worker running. Biên nhận docs/receipts/2026-10-05-direct-worktree-handover-2.0.5.md.
