# ClaudeGPT 2.0.6 — chống đánh thức lặp và lệnh lịch giành phiên

Base `9a136008b50bdee076ca6c2167fc2d7bd01e6649`, nhánh `codex/fix-wake-origin-206`.
Chủ dự án duyệt sửa, build và cài ngày 05/10/2026. Nguồn và bộ cài 2.x giữ private.

## Đối chiếu và sửa đúng phạm vi

1. `wait_for_unread` trước đây cho pending execution/review bỏ qua mốc chống lặp. Dùng receipt wake hiện có, khớp project/session/channel để mỗi mốc chỉ đánh thức một lần. Lần đầu sau consuming read, report tạo review và vòng sửa mới vẫn nhận được.
2. `_iterative_task_output` chỉ in thân CHỐT khi chưa in trong cùng output. Không thay quyền CHỐT/rework hoặc lệnh báo cáo.
3. `cmd_hook` xác minh UserPromptSubmit bằng envelope trong transcript, khớp sessionId + promptId. Metadata human cho phép tự chuyển; scheduled/background/unknown không chuyển. Helper bỏ qua tool_result cùng promptId, thử đọc lại ngắn khi transcript ghi chậm. Không lấy quyền từ prompt text; không đánh dấu vĩnh viễn cả phiên tương tác chỉ vì một lượt lịch. Explicit join --bind giữ nguyên.
4. `join --bind` với app_missing/heartbeat_stale trả exit 2 và TRAODOI_JOIN_ERROR; không đổi binding/cursor. Join không bind vẫn yên lặng khi không có nội dung.

Không thêm dịch vụ, registry, framework, quyền Windows hoặc cơ chế tự gửi lại. Không sửa dữ liệu/campaign Salework. Không gộp giả thuyết GUI tự tắt vào bản vá này.

Log thực tế có sáu wake upto=34 trên 2.0.5. Hai sự kiện giành phiên 08:24:08 (scheduled) và 08:38:49 (task_notification) thuộc **2.0.3**, không quy cả hai là Cron trên 2.0.5. Lỗi scheduled plain text còn tái hiện được trong source 2.0.5; task_notification prefix đã được chặn trước bản vá này.

## TDD và review

- Regression ban đầu: `.local-test/wake-origin-red.log`, 7 failures đúng bốn nhóm lỗi; nhóm mới xanh sau sửa. Cập nhật fixtures cũ để có sessionId/promptId/origin thật, giữ các assertion quyền/cursor/binding; test missing/wrong metadata riêng vẫn từ chối.
- Tool_result dùng chung promptId: test đỏ trước/xanh sau. Đóng gói source runtime thiếu helper: test Python -I trên bản sao runtime đỏ ModuleNotFoundError trước/xanh sau khi bổ sung RUNTIME_FILES.
- Reviewer độc lập: 74 tests đạt; sau các bổ sung kiểm riêng 1 test tool_result và 4 tests packaging/fixture đều đạt, không còn finding chặn trong phạm vi review.
- Chính EXE 2.0.5 lưu riêng thất bại tại assertion thân CHỐT in một lần trong harness mới; `.local-test/wake-origin-exe-2.0.5-red.log`.

## Giới hạn bằng chứng

Test hook sử dụng envelope tổng hợp theo transcript thực tế, không phải cuộc đối đáp AI trên Desktop. Theo [tài liệu Claude](https://code.claude.com/docs/en/hooks#common-input-fields), transcript có thể ghi trễ; fixture chứng minh retry nhưng chưa chứng minh mọi lượt Desktop ghi envelope trong 500 ms. Khi chưa xác minh được, app báo rõ và không tự giành phiên. Cài thành công, heartbeat và binding đúng không thay bằng chứng end-to-end của greeting/cron thật.

## Kết quả phát hành

- Full suite: `python -B -m unittest discover -p 'test_*.py'`, Python 3.14.5: **637 tests, OK (skipped=1)**, 359.713s, exit 0. Log `.local-test/full-2.0.6-final-isolated-gui.log`.
- Lượt full trước đó bị fatal Tk/PyEval_RestoreThread trong test bố cục khi xử lý callback; không tính là đạt. Test real-mainloop chuyển sang tiến trình riêng, giữ assertion/timeout/native exit. Reviewer xác nhận không che kiểm tra; entrypoint chạy file trực tiếp cũng đạt 1/1 sau sửa tên module.
- Build Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12 **exit 0**. Build **674f53c7ef5fd4ba2408b899**, manifest có **954 tệp**; CLI và GUI verify runtime đạt, CLI/GUI/Setup cùng FileVersion **2.0.6.0**.
- Setup **11.586.445 bytes**, SHA-256 **680eba8335e097f0b9314bf843a0d77942187b6ad2ce8fa103e5b8e5ca669b82**. Manifest SHA-256 `11a762de323ab6f618e50ec889d72af34cf226f3923f7c082e4a36d9ed1bd7a5`, compilation report `de5d11d4bc0f90484278cc13565209666a765b5de5a31a6cd13d10ff4c480ec1`.
- `accept_wake_origin_exe.py`: **5 nhóm PASS**; `accept_initial_connection_exe.py`: **11 cases PASS**; `accept_iterative_review_exe.py`: **13 tests PASS**. Các harness dùng home riêng. Harness mới đã sửa đọc cả stdout/stderr trước phép so 2.0.5/2.0.6; lần chưa đọc đủ output không được tính làm bằng chứng ứng dụng lỗi.
- `accept_telegram_exe.py`: **PASS**, cài mới/nâng 2.0.5/cài lại, giữ history/token/settings fixture, từ chối downgrade và restore/readback. GUI biên dịch tự mở worker được kiểm qua proxy loopback từ chối mạng. Không gọi Telegram thật trong harness.
- Runtime và Setup 2.0.5 đã sao lưu, đối chiếu manifest/hash tại `D:/TraoDoi-PhatHanh/backups/upgrade-2.0.6-20261005`.
- Đóng GUI 2.0.5 PID40360 bằng CloseMainWindow lúc 13:55:19; chờ worker/hook tự thoát, không taskkill Claude. Backup home đối chiếu SHA-256 **2.016 tệp** trước cài.
- Setup PID61368 **exit 0 lúc 13:57:04+07:00**, đúng hash đã nghiệm thu. Runtime tại `C:/Users/Admin/AppData/Local/TraoDoi/app` khớp đủ manifest **2.0.6/674f53c7ef5fd4ba2408b899**; CLI verify exit 0.
- Trước mở GUI: **16 tệp** lịch sử/tùy chọn/token/settings giữ nguyên hash; bindings, Codex config và Claude settings không đổi. Biên nhận `.local-test/upgrade-2.0.6/{before,setup,verified}.json`.
- Mở GUI qua Shell.Application, PID36720, tiêu đề **ClaudeGPT - MÃI LÀ ANH EM v2.0.6 — salework-auto**, Responding=true; worker PID25772 là child đúng executable. Parent của lần ShellExecute là PowerShell đã thoát, không gọi đó là bằng chứng parent Explorer.
- Readback **13:58:47**: app heartbeat mới, Telegram **running**, session Claude **911a9b54-6895-4373-8e7c-6d4df6f22686**, Codex **01a10979-04e1-7ed1-82f6-c9012ac4d01e**. Toàn bộ persistent bindings giữ nguyên sau mở GUI; AGENTS ngoài block TraoDoi không đổi. `.local-test/upgrade-2.0.6/live.json`.
- Commit nguồn **df9544e2c1be8904506b3bd81184248c4359d913** đã push `origin/codex/fix-wake-origin-206`; SHA remote trùng. Nguồn, traodoi-download và traodoi-demo-download PRIVATE; kho claudegpt-demo-exe PUBLIC chỉ đúng một EXE demo, không Releases. Không publish EXE 2.x hay đổi current/public.

Full-suite log SHA-256: `431af52d864c774a00013c41a9a31c5771c70e9b8326c085ede29ac882f43250`.
