# DEMO 0.0.4 — vá kết quả kiểm duyệt độc lập

> Thực hiện trong worktree DEMO hiện có, theo systematic-debugging, TDD và verification-before-completion. Người dùng đã yêu cầu sửa và hoàn tất; không cần hỏi lại phê duyệt kế hoạch này.

**Goal:** Đóng F1/F2/F3 và S1/S2 trong báo cáo independent-review, kiểm tra và build lại ứng viên 0.0.4, push nguồn DEMO private.

**Architecture:** Giữ hai module trial và GUI/CLI hiện có. Chuyển việc thay công việc vào ranh giới handler để kiểm hạn trước khi đóng việc cũ; retry đăng ký cửa sổ trên nhịp refresh hiện có; gom kiểm hạn tại chỗ phát read/join. Không framework/dependency mới.

**Tech stack:** Python standard library, Tk, ctypes/winreg; Nuitka/NSIS hiện có.

## Ràng buộc

- Base `314d7f6`; nhánh `codex/traodoi-demo`, phiên bản vẫn 0.0.4 vì chưa công bố. Không sửa 1.0.3, Unicode widget hay dữ liệu thật.
- Test fake IO và home tạm; cấm backend trial production. Không SSH hoặc cài DEMO vào tài khoản chủ; native acceptance vẫn chờ máy được chỉ định.
- Không hồi sinh quyền review sau đóng/mở thật; không thêm cờ bypass trial; không giữ khóa trial khi ghi hội thoại/gọi agent.
- Giữ candidate cũ làm evidence; ứng viên mới đặt dưới `demo/candidates/0.0.4-r2`, chỉ một file ứng viên mới được chỉ dẫn cho lần test tiếp theo. Không đổi public/current.
- Nguồn public vẫn không công bố. Không tự thay chính sách repo tải.

## Task 1 — S1/S2, hai nơi lưu và đường dẫn

Files: `traodoi_demo_trial.py`, `traodoi_demo_windows.py`, `test_demo_trial.py`, `test_demo_windows.py`.

- [x] Test RED: protected JSON null từng mirror phải unavailable và giữ bytes; null không tương đương missing. Test reparse dangling không được bỏ qua kiểm thuộc tính; chỉ missing được trả False, các lỗi khác fail closed.
- [x] `_decode` yêu cầu kết quả JSON là dict khi blob có mặt; giữ `None` chỉ cho blob không tồn tại.
- [x] `_is_reparse_point` kiểm đối tượng đường dẫn qua WinAPI, không dùng exists() đi theo target trước. Không tạo native state/Registry để test.
- [x] Chạy core/adapter regression GREEN; ghi evidence. Task độc lập với thay đổi GUI/CLI.

## Task 2 — F1/F2/F3, handler và vòng đời GUI

Files: `traodoi.py`; test mới `test_demo_review_fixes.py`; chỉ cập nhật test cũ nếu assertion phụ thuộc cấu trúc đã thay hợp lệ.

- [x] Dùng các fixture audit để viết test RED theo hành vi đúng: hết hạn/lỗi giữa xác nhận new/reopen phải giữ nguyên bytes và quyền review cũ; report cũ vẫn lưu được.
- [x] Handler new/reopen nhận danh sách việc được phép thay qua keyword nội bộ, không parser flag. Kiểm danh sách conflict và trial sau bước chuẩn bị, trước mọi đóng/ghi; không có lần kiểm trial có thể từ chối sau khi đã đóng. GUI bỏ đoạn đóng trước handler. Giữ xác nhận user và rollback lỗi IO hiện có.
- [x] Test RED: lỗi open_gui tạm, refresh retry phải lấy lại lease của chính cửa sổ và đếm giờ; lỗi hỏng dữ liệu vẫn unavailable, không reset. Thêm hàm nested refresh_trial để dùng cùng vòng refresh, không timer/thread mới.
- [x] Test RED: active→expired/unavailable trong channel resolution/rendering, read và join không phát decision/action commands, không tiến cursor; next kết thúc yên lặng. Writer lỗi vẫn không consume.
- [x] `_deliver_read` kiểm cuối sau render; join dùng chung đường delivery. Khi inactive trả preview (read/join) hoặc im lặng (next); không grant/presence mới.
- [x] Chạy targeted GREEN và toàn suite có constructor guard; adapter chạy riêng. Bằng chứng RED/GREEN ở `.local-test/demo-004-fixes/`.

## Task 3 — Review, build, kiểm gói và lưu nguồn

- [x] Reviewer ngữ cảnh mới kiểm diff, closure của cả 5 finding, không dựa riêng test count. Sửa finding còn đúng trong cùng phạm vi.
- [x] Đối chiếu 4 artifact chính thức, history/config trước-sau; source/worktree official không đổi. Commit các file đã duyệt, không đưa fixture hoặc bí mật lên Git.
- [x] Build từ commit sạch bằng harness hiện có với output/caches riêng cho `0.0.4-r2`; source-input hashes trước-sau phải trùng. Không đọc `scons-debug.py`.
- [x] Kiểm manifest/hash, PE/version, receipt, module biên dịch và policy không ship source/test; verify CLI và GUI launcher chỉ qua `--exe-verify-runtime`.
- [x] Cài mới/cài lại/nâng official/chặn downgrade trong hồ sơ Setup cách ly bằng harness, không mở GUI trial thật. Ghi rõ native sleep/DPAPI/locks/EXE expiry chưa nghiệm thu.
- [x] Cập nhật release evidence, push nhánh DEMO private; kiểm remote SHA khớp. Không publish hoặc chuyển current.

## Ledger

- 2026-09-16: Bắt đầu từ HEAD sạch 314d7f6; review trước có 366 test PASS nhưng tìm thêm ba lỗi P2 và hai gap P3. Direct join ở root một lần, output rỗng; không có action channel.
- S1/S2: RED 28 subcase thất bại đúng nguyên nhân; GREEN core+adapter 49 test. Chỉ đổi bốn file được giao, evidence `storage-red.txt`, `storage-green.txt`, `storage-patch-report.md`.
- F1/F2/F3: 13 test mới, trước vá có 11 lỗi/2 positive control đạt; sau vá 13/13 đạt. Handler kiểm trial trước mọi displacement, refresh retry đăng ký cửa sổ, read/join dùng common delivery gate; evidence `integration-red.log`, `integration-green.log`.
- Full suite trước review: 356 guarded + 27 adapter = 383 PASS. Reviewer phát hiện thứ tự ghi danh sách rollback sau cmd_close khác bản cũ; đã tái hiện lỗi stdout sau append, sửa lại thứ tự trước cmd_close, thêm regression. Targeted cuối 14/14 PASS; đang chạy lại full suite cuối.
- Reviewer độc lập xác nhận không còn finding actionable ở source; 22 test fixture (14 checked-in + 8 bổ sung) và 4 phương thức regression storage đạt. Báo cáo `patch-review.md`; chưa dùng native backend/SSH/GUI trial thật.
- Harness build/Setup r2 đã chuẩn bị ở `build/demo-004-r2/`, chỉ thay thư mục output so với harness đã kiểm; source/runtime/output đang chờ full suite cuối và commit sạch.

- Full suite cuối sau vá rollback: 357 guarded + 27 adapter = **384 PASS**, 0 fail/error/skip. Sáu hash source/test khớp báo cáo reviewer; git diff --check đạt. Chuẩn bị commit rồi build đúng mã này.

- Source đã commit sạch c1150fb; build r2 thành công với build ID d059823a1e67ea908c7fb09d. Hai lần dừng đầu chỉ do env thiếu cache/zig PATH; đã kiểm tool discovery, giữ output/log cũ, không sửa source. Setup SHA-256 a8659e62e11b7c16afd7d87fa3eca9e0bd06b6895138653ed544aac98939fd9a; 11,142,036 byte.
- Package: 953 hash khớp; 43 source input không đổi; không file dư/thiếu/source/test/reparse; module trial compiled cả hai launcher. Hai launcher verify exit 0, trial production vẫn absent. FileVersion cả ba PE 0.0.4.0; assertion ProductVersion ban đầu dùng sai kỳ vọng 4 thành phần cho NSIS, đã đối chiếu định nghĩa Setup (0.0.4) và xác minh lại, không đổi artifact.
- Setup r2: cả sáu tình huống đạt (từ chối downgrade exit 1 đúng kỳ vọng), bốn file fixture giữ hash, một shortcut đúng target; production trial unchanged. 4 artifact official, 7 lịch sử cũ và 3 config thật giữ hash. Có thêm một việc dự án khác lúc 18:03:24 trong khi build, chỉ xem metadata và giữ nguyên.
- Evidence release đã cập nhật. Chờ commit docs/push và kiểm remote; native acceptance, public promotion và SSH chưa thực hiện.

- Source c1150fb đã push lên origin/codex/traodoi-demo và ls-remote xác nhận SHA đầy đủ khớp. Repo nguồn xác nhận private; nhánh official trên remote vẫn 495cf718. Tài liệu evidence được commit/push tiếp cùng nhánh, không đổi source/runtime đã build. Toàn bộ phạm vi vá/build/Setup cách ly hoàn tất; bước tiếp theo duy nhất của nghiệm thu runtime là máy thử được chủ máy cấp, chưa SSH hoặc công bố cộng đồng.
