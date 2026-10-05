# ClaudeGPT 2.0.5 — sửa kết nối trực tiếp từ worktree

Base `d72bc078573d13d426c6543886db1a7225ca4886`, nhánh `codex/fix-direct-worktree-handover`.
Phạm vi được chủ duyệt: điều tra báo cáo phiên Claude 911a9b54/d0a28865, vá phần còn sót, build và cài; giữ nguồn private, giữ hành vi nhắn trực tiếp ô cũ được chuyển về.

## Đối chiếu báo cáo với bằng chứng thực tế

- Báo cáo đúng về triệu chứng không nhận tin ở phiên mới. Nhưng không xác minh được giả thuyết `join --bind` phụ thuộc tin chưa đọc hoặc GUI tự ghi đè binding mới.
- Transcript ghi hai lệnh join root bằng EXE đã cài lúc **08:46:58 và 08:47:07**, output rỗng. Khi đó GUI đang đóng để nâng cấp; GUI 2.0.4 PID45020 bắt đầu lúc **08:47:21**. Mốc 08:49 trong báo cáo là thời gian xem trạng thái, không phải thời gian hai lệnh này.
- **08:52:16**, cùng lệnh EXE root đã in `TRAODOI_CONNECTION` và ghi cả `bindings.json` lẫn `apps/<hash>.json` sang đúng 911a9b54. Readback tiếp theo tới 08:55 vẫn giữ phiên mới. Không sửa tay bindings/cursor, không chạy join giả làm Claude trên home thật.
- Lỗi còn sót độc lập: **08:47:34 và 08:48:46**, UserPromptSubmit 2.0.4 nhận cwd `salework-auto/.worktrees/multi-profile-node-coordinator`; session không còn sở hữu parent nên `session_project` trả cwd worktree không có app. Stop 08:48:13 ghi `app_missing`. Đây là chính sách fallback chỉ cho owner hiện tại áp dụng nhầm cả tin trực tiếp.

## Thay đổi

- `traodoi_bridge.py::session_project(for_bind=False)`: chỉ đường gọi bind trực tiếp được tìm app duy nhất còn live trong cùng Git common directory dù session mới chưa là owner. Kiểm thư mục ứng viên còn tồn tại. Exact live app tại cwd có ưu tiên; không chọn nếu có nhiều đích, khác repository hoặc stale.
- `traodoi.py::cmd_join`: truyền ý định rõ từ `--bind`; join đọc bình thường/compose không đổi.
- `traodoi.py::cmd_hook`: chỉ UserPromptSubmit có prompt trực tiếp hợp lệ dùng quyền chọn đích mới. Stop/SessionStart/thông báo tác vụ nền/TRAODOI_WAKE/scheduled không giành phiên. Tin trực tiếp old/new cùng tuân thủ chính sách lần bind trực tiếp thành công sau cùng.
- Không thay hàm lưu hai binding, heartbeat GUI, format lịch sử, cursor, frozen reply-through, decision-index, CHỐT/review hoặc gửi trùng. Không thêm registry/service/framework, không thay quyền Windows/Codex/Claude.
- Cập nhật test policy cũ: từ chặn mọi phiên mới ở worktree sang chỉ chặn background/nonbinding. Các regression đổi owner giữa resolve/read vẫn giữ cho Stop và join không bind.

## TDD và review độc lập

- `.local-test/worktree-handover-red.log`: 7 tests mới, 6 failures trước sửa, đúng lỗi direct hook/join không nhận app parent trong worktree.
- `.local-test/worktree-handover-green.log`: 41 tests đạt. `.local-test/worktree-handover-authority.log`: 124 tests đạt trước finding review cuối.
- Chạy chính EXE 2.0.4 trong Git worktree/home tạm bằng `accept_initial_connection_exe.py`: thất bại tại receipt của direct worktree hook, sau tám cases cũ. Log `.local-test/worktree-exe-2.0.4-red.log`. Không dùng kênh thật làm fixture.
- Reviewer phát hiện worktree đã xóa còn heartbeat có thể gây false connection/false ambiguity. Thêm test hai biến thể đỏ ở `.local-test/worktree-removed-red.log`, thêm validation `_current_project(candidate)`, chạy 23 tests xanh ở `.local-test/worktree-removed-green.log`; reviewer chạy độc lập lại test đó và đóng P2, không còn finding trong phạm vi đã review.
- Lượt full trước finding đã chủ động dừng, không tính là test đạt. Lượt cuối `python -B -m unittest discover -p 'test_*.py'`: **627 tests, OK (skipped=1)**, 408,815 giây, exit 0; log `.local-test/full-suite-2.0.5-final.log`. Sau sửa release-note cũ mâu thuẫn, chạy thêm 7 tests version: đạt. Không chạy nghiệm thu GUI song song với full suite.

## Build/cài và giới hạn

- Build 2.0.5 bằng Python 3.14.5 / Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12: **exit 0**, cả hai launcher verify runtime đạt. Build **`c96d314683605d102dfdf2b0`**; cả CLI/GUI/Setup có FileVersion **2.0.5.0**.
- Setup **11.572.116 bytes**, SHA-256 **`ee8cacdcb9d2a008a8d84f5340e42e48a1ed37f8c8d4a2c93e821aa9a80f412d`**. Manifest SHA-256 `dd70d4559d979d1263c79d369038afef39f0115dfc25950f7b2d9178aa68a799`; compilation report `99104b41a8ee49a69489fa3b135aac359651e3b00912b1460c6bdf9f0a4d52a4`.
- `python -B accept_initial_connection_exe.py --exe build/exe/TraoDoi.dist/TraoDoi.exe --report .local-test/worktree-exe-2.0.5.json`: **11 cases PASS**, exit 0. Bổ sung worktree Git thật, không unread, kiểm cả persistent/live mapping qua ba heartbeat, background không chiếm, hai đích không chọn nhầm. Cùng harness đã fail trên EXE 2.0.4 trước đó.
- Full-suite log SHA-256: `7b0e29432132d967c8c32c9efb742d86dcb2cfe4041e3acc34f634c6b6e2a545`.
- `accept_telegram_exe.py` với runtime trước 2.0.4: **PASS**, cài mới/nâng/cài lại, giữ lịch sử/token/settings fixture, chặn hạ bản và restore/readback. Log `.local-test/setup-acceptance-2.0.5.log`, biên nhận `.local-test/setup-acceptance-2.0.5/receipt.json`; không gọi Telegram thật trong harness.
- Runtime 2.0.4 đã sao lưu và verify tại `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.5-20261005/app-2.0.4`. Đóng GUI bằng CloseMainWindow và chờ worker tự thoát sau lần poll, không taskkill; sao lưu home tại `home-before-install`, **1.858 tệp so SHA-256 đạt**.
- Setup PID **70196**, **exit 0 lúc 09:21:20+07:00**, đúng hash nêu trên. Runtime cài tại `C:/Users/Admin/AppData/Local/TraoDoi/app` khớp manifest **2.0.5/c96d314683605d102dfdf2b0**; CLI verify exit 0.
- Trước mở GUI: **16 tệp** lịch sử/tùy chọn/token/settings giữ nguyên hash; bindings, Codex config và Claude settings không đổi. Biên nhận `.local-test/upgrade-2.0.5/{before,setup,verified}.json`.
- GUI **PID58360** mở đúng project Salework, tiêu đề `ClaudeGPT - MÃI LÀ ANH EM v2.0.5 — salework-auto`; worker tự sinh **PID44636**, đúng parent/path. Readback **09:22:13**: cả persistent/live mapping trỏ Claude **911a9b54-6895-4373-8e7c-6d4df6f22686**, không sửa tay. GUI heartbeat mới; worker đang hoàn tất lần kết nối đầu.
- Readback cuối **09:23:07**: worker `running`, heartbeat app/worker mới, mapping vẫn đúng. Phần AGENTS ngoài block TraoDoi không đổi. Biên nhận `.local-test/upgrade-2.0.5/live.json`.

Nghiệm thu EXE dùng Git repo/worktree và home tạm, không gửi Chat/CHỐT hay thực hiện nghiệp vụ Salework. Cài đặt/heartbeat/mapping không thay thế bằng chứng một lượt đối đáp Claude/Codex thật. Chỉ push nguồn/test/tài liệu lên kho PRIVATE; không publish EXE hoặc đổi public/current.

Commit bản vá **c4882d5d37f068f5b3fa7dfb1e7f5f27e451044f** đã push `origin/codex/fix-direct-worktree-handover`; SHA remote trùng local và kho nguồn PRIVATE đã xác minh.
