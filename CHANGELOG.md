# Thay đổi phiên bản

## 4.3.1 — 2026-12-11 (vá sau deep audit; macOS trước)

- **Sửa lỗi Capture-then-Lock Antigravity trong cùng giây (`traodoi_session_lock.py`)**: transcript Antigravity ghi `created_at` theo giây nguyên (`YYYY-MM-DDTHH:MM:SSZ`), nay đối chiếu theo mốc giây nguyên `floor(started_ns)` cho Antigravity (vẫn chặn mọi lượt từ giây trước trở về trước).
- **Tự điền tên hiển thị phiên sau Bắt phiên (`traodoi_session_lock.py`, `traodoi.py`, `traodoi_antigravity.py`, `traodoi_session_lock_ui.py`)**: bổ sung `update_lock_label_if_empty` chạy ngoài transaction hot của hook để thanh trạng thái GUI và Telegram `/status` hiện ngay `🔒[Tên phiên]` thay vì đuôi UUID.
- **Tối ưu quét phiên quy mô lớn & GUI (`traodoi_sessions.py`, `traodoi.py`, `traodoi_session_lock_ui.py`)**: lọc `archived`/`subagent` ngay trong SQLite + tăng cửa sổ đọc (Codex 2000, Antigravity 1500), bổ sung tra cứu đích danh `.jsonl` cho phiên Claude Desktop của dự án, gom đọc file khóa trong `refresh()` xuống 1 lần/tick và chuẩn màu Dark Mode cho ô lọc phiên.
- **Test hồi quy (`tests/test_session_lock.py`)**: bổ sung ca kiểm chứng Antigravity whole-second capture + backfill label.

## 4.3.0 — 2026-12-11 (macOS trước; mã nguồn sẵn sàng build Windows)

- **Khóa phiên nhận tin chính theo từng mô hình (`traodoi_session_lock.py`, `traodoi_bridge.py`, `traodoi.py`, `traodoi_antigravity.py`)**:
  - Cho phép bật/tắt khóa độc lập từng mô hình (`Claude`, `Codex`, `Antigravity`) theo từng dự án (mặc định tắt = giữ nguyên 100% cơ chế tự nối cũ).
  - Tuân thủ Phương án A bảo toàn nguyên byte `bindings.json`, `apps/<hash>.json`, `antigravity_bindings/<hash>.json`; lưu thuần cục bộ tại `~/.traodoi/session_locks/<sha256(project)>.json` (không đồng bộ qua TraoDoi Sync, fail-closed khi tệp hỏng).
  - Khi đang khóa vào phiên A: chat Claude mới thoát im lặng ở `UserPromptSubmit`/`Stop` (không ghi `pending_prompts`, vẫn chạy rào Rà mù `PreToolUse` và phiên phụ rà độc lập); Codex `--auto-bind` thoát `0` im lặng khớp `AGENTS.md`, còn `--bind` chủ động bị chặn cứng `exit 2` (`reason=session_locked`); Antigravity `PreInvocation` trả `{}` im lặng, `SessionStart` giữ nguyên dòng 1 `TRAODOI ANTIGRAVITY CONTEXT` để không ảnh hưởng xác minh READY của Rà độc lập.
  - Chặn `Việc mới → Phiên mới` (`traodoi_owner.py`, `traodoi_launch.py`) nếu nhắm vào mô hình đang khóa, đồng thời giữ nguyên 100% Rà độc lập Mức 2/3/N (`purpose='audit'`). Ghi hàng rào timestamp khi khóa/mở khóa và cấp ngữ cảnh lịch sử 60.000 ký tự một lần (`pending_context`) khi chủ chuyển phiên thủ công.
- **Nhận diện phiên chống gán nhầm & giao diện Desktop/CLI/Telegram (`traodoi_sessions.py`, `traodoi_session_lock_ui.py`, `traodoi.py`, `traodoi_telegram.py`)**:
  - Đọc metadata native chỉ-đọc cho cả 3 mô hình trên macOS và Windows (Claude Desktop `local_*.json` + CLI `.jsonl` + trạng thái listener; Codex `state_*.sqlite` + `session_index.jsonl` + `rollout-*.jsonl`; Antigravity `conversation_summaries.db` + `transcript.jsonl`), tự loại trừ subagent và phiên phụ rà độc lập.
  - Thêm nút **`KHÓA PHIÊN`** trên cửa sổ Desktop, nhãn `🔒` trên thanh trạng thái và `/status` Telegram, hộp thoại **Quản lý Khóa Phiên** với 3 cách khóa: **Khóa phiên đang nối**, **Bắt phiên bằng 1 câu chat** (*Capture-then-Lock* 90 giây), và **Chọn từ danh sách** kèm xem trước câu đầu/cuối + nút **Mở đúng chat Claude**.
  - Bổ sung CLI chỉ dành cho chủ: `traodoi session-lock status|list|lock|unlock|capture|cancel-capture|reset-corrupt` (`--by user`).
  - Đăng ký `traodoi_session_lock.py`, `traodoi_sessions.py`, `traodoi_session_lock_ui.py` vào `install.py` (`RUNTIME_FILES`) và `install_mac.py` (`verify_installed`).
  - **Lưu ý triển khai Windows**: đợt này cài nghiệm thu trên MacBook trước; khi nâng cấp máy chính Windows cần đồng bộ commit này, chạy `build_exe.py` / `release_exe.py` tạo bộ cài Windows mới (Nuitka tự kéo 3 module mới qua import tĩnh trong `traodoi.py`/`traodoi_bridge.py`) và test đường dẫn `%LOCALAPPDATA%\Claude-Data` + nút `Mở đúng chat Claude` trên Windows.
- **Unit test hồi quy (`tests/test_session_lock.py`)**: 12 nhóm kiểm thử bao phủ đầy đủ 3 mô hình, Capture-then-Lock, fail-closed, Rà mù, Launch/Audit, discovery native, CLI và GUI Tk thật.

## 4.2.2 — 2026-12-04

- **Vá dứt điểm treo 600s khi mở phiên mới nhiều agent (`traodoi_launch.py`, `traodoi_launch_dispatch.py`, `traodoi.py`)**:
  - Thêm `LaunchManager.invalidate_stale(project, request_id, reason)` chuyển ngay các agent còn `pending` sang `failed` kèm lý do và đóng yêu cầu chuẩn bị sang `cancelled` kèm `invalidated_reason` (giữ nguyên `uncertain` nếu có agent chưa rõ kết quả gửi ngoài, giữ tương thích schema Phương án A).
  - `DesktopLaunchWorkflow.poll()` kiểm nhẹ `owner._check(req, attachments=False)` sau `_autostart` để phát hiện bản xem trước bị vô hiệu hóa ngay lập tức thay vì giữ `pending` suốt 600s.
  - `desktop_answer()` trên GUI mở khóa ngay ô soạn thảo/nút `GỬI` khi nhận `expired` / `invalidated` / `cancelled`, giữ nguyên bản nháp và hiển thị rõ lý do.
- **Chặn vòng lặp lỗi 1s/lần và tự cập nhật `agy-sidecar` (`traodoi_antigravity.py`)**:
  - `_dispatch_antigravity_launches()` dừng ngay vòng lặp `launch_claim` sau 1 lần khi gặp lỗi bất biến (`ValueError` / `InvalidStateError` / `LaunchExpired`) bằng `invalidate_stale` / `fail` / `expire_due`.
  - Ghi `runtime_version` trong heartbeat của `touch_sidecar()` và cho `run_sidecar()` tự thoát sạch (`return 0`) khi `runtime-manifest.json` trên đĩa đã nâng cấp để supervisor khởi chạy lại đúng bản mới, triệt tận gốc lệch `control_revision` giữa sidecar cũ trong RAM và GUI mới.
- **Unit test hồi quy (`tests/test_launch_claim_stuck_regression.py`)**: bổ sung 5 ca hồi quy tái hiện đầy đủ kịch bản 3 agent (`codex` ready, đổi `control_revision` việc cũ trước khi `claude`/`antigravity` claim), xác minh sidecar không lặp vô hạn, GUI Tk thật tự mở khóa ngay và giữ bản nháp, bảo toàn trạng thái `uncertain`, và tự thoát khi nâng cấp runtime.

## 4.2.1 — 2026-12-03

- **Tự đánh thức khi mở rộng/đóng vòng review (`traodoi_bridge.py`)**: bổ sung sự kiện `review_cycles_extend` của chủ dự án vào `_is_wake_revision_event`, chống lặp cursor khi chuyển vòng rework, đánh thức reviewer một lần khi `--clear-churn`, và dọn sạch nhiệm vụ chờ khi `--accept`.
- **CHỐT chỉ ghi nhận (`traodoi.py`, `traodoi_owner.py`)**: khi chọn `Chưa giao - chỉ ghi nhận` (`assignee='none'`), không gửi hoặc đóng dấu `max_auto_cycles` / `convergence_gate`.
- **An toàn Rà mù & Rà nhiều đợt (`traodoi_audit.py`, `traodoi_blind.py`, `traodoi.py`)**: sửa lỗi `KeyError: 'status'` khi bật Tạm vắng trong pha `comparing` của CHỐT nhiều đợt mù; xác minh đủ artifact trong khóa ở `audit-review-confirm` khi verdict là `pass` (cả `--check` và lưu); tự chuyển `phase='cancelled'` và dọn phiên rà mù đang thu khi bấm `Chấp nhận & Dừng` (`review-extend --accept`).
- **3 cải tiến UX Desktop (`traodoi.py`, `install.py`, `install_mac.py`)**:
  - Tự chuyển bộ lọc danh sách việc từ `Đã đóng` sang `Đang mở` khi tạo việc mới để cửa sổ chọn đúng việc mới và đánh thức agent ngay.
  - Tự phát hiện và dọn `projectId` mồ côi trong `config.json` khi tệp `projects/<projectId>.json` không còn trên đĩa (cả nút GUI và CLI `agy-plugin --enable-project` / `--enable-sidecar`).
  - Mặc định chọn nhóm `Cả ba` cho `Việc mới` khi Antigravity đã sẵn sàng, kiểm tra sẵn sàng ngoài luồng Tk và tạm khóa `GỬI` / `THẢO LUẬN` / `Enter` trong lúc lượt kiểm đầu tiên chưa trả về để không lưu nhầm nhóm 2 agent.

## 4.2.0 — 2026-12-03

- **Rà mù Commit–Reveal (GĐ 1–2 & GĐ 3)**: thêm chế độ `Rà mù` (`Tắt`, `Ẩn nhau / peer_blind` cho Thảo luận và CHỐT; `Mù hoàn toàn / strict_blind` cho CHỐT), lưu bản nộp kín dưới `sealed_submissions/<blind_id>/` với chữ ký SHA-256, chỉ ghi `blind_commit_v1` cho đến khi đủ thành viên nộp rồi mở niêm phong nguyên tử `blind_reveal_v1` kèm `disagreement_matrix`, rào `PreToolUse` / `agy-hook` chặn đọc lịch sử/nháp peer khi đang khóa kín, chống PASS rỗng (`independent_verification`), nút **Mở sớm** của chủ, và chỉ báo **Tự làm mới ngữ cảnh** từ vòng 2.
- **Tích hợp Rà mù cho Rà độc lập nhiều đợt (`audit_level = 2/3/N`)**: niêm phong nhận xét `findings` của cả Thảo luận và CHỐT nhiều đợt, loại trừ thành viên đã nộp kín khỏi `audit_task` và danh sách đang chờ, tự mở pha `comparing` cùng lệnh `audit-review-confirm` để đối chiếu khi reviewer lệch kết luận trong CHỐT nhiều đợt mù, giữ nguyên hành vi cũ khi rà mù tắt.
- **3 phanh tối giản chống xoáy vòng lặp review**:
  1. **Trần vòng review tự động (`max_auto_cycles`)**: mặc định `3 vòng` trên GUI (`3 vòng` / `5 vòng` / `Không giới hạn`, bỏ trống = không giới hạn cho việc cũ theo Phương án A); chạm trần tự dừng `needs_user` để chủ chọn **+2 vòng** (`review-extend --add-cycles`) hoặc **Chấp nhận & Dừng** (`review-extend --accept`).
  2. **Khóa phạm vi hội tụ (`[BLOCKER P0/P1]` vs `[NON-BLOCKING / NIT]`)**: từ chối `changes_requested` chỉ gồm mục `[NON-BLOCKING/NIT]`, yêu cầu tối thiểu 1 mục `[BLOCKER P0/P1]` từ vòng 2 khi bật `convergence_gate`, và ghim tóm tắt `CÒN VƯỚNG` vòng trước lên đầu lời mời review từ vòng 2.
  3. **Cảnh báo phình diff vòng muộn (`CHURN_WARNING`)**: từ vòng 3 trở đi, đo `git diff --numstat` và tệp thêm mới so với vòng `N-1`; nếu thêm >200 dòng hoặc thêm tệp mới thì gắn `churn_warning`, tạm dừng CHỐT có trần chờ chủ xác nhận **Tiếp tục review** (`--clear-churn`) hoặc **Chấp nhận & Dừng**.

## 4.1.1 — 2026-11-24

- Lọc các lựa chọn **LÀM THEO phương án**, **GIAO CHO** và **Phiên** khi mở việc mới hoặc CHỐT theo đúng nhóm tham gia đang hoạt động (`N6`).
- Thêm nút **Bật Antigravity cho dự án này** (toàn quyền) trên cửa sổ Desktop: cài plugin dự án, standalone Sidecar, ghi backup cố định theo dự án, bảo vệ chống hạ cấp quyền và hỗ trợ **Gỡ khỏi dự án** sạch cả plugin lẫn Sidecar (kể cả dự án đã cài trước bằng CLI); thêm tùy chọn mặc định tắt **Tự bật Antigravity cho dự án mới** chỉ chạy từ Desktop trong luồng nền có nút **Dừng** (`N7`, `N9`, `N10`).
- Thêm công tắc **Tạm vắng** cho công việc 3 thành viên (giữ tối thiểu 2 thành viên hoạt động, giữ nguyên lịch sử và `participants` gốc, không đánh thức hay tính nợ cho bên tạm vắng, bỏ qua yêu cầu review/rà còn thiếu và vẫn giữ nguyên review đã nộp trước khi tạm vắng) (`N8`, `N9`).
- Hỗ trợ CHỐT giao Antigravity chạy trực tiếp qua TraoDoi (tự đánh thức phiên Antigravity mới với bộ quyền toàn quyền trong sidecar của dự án, báo `done` kèm SHA/kết quả kiểm thử cho Claude review).
- Sửa các lỗi vòng chờ readiness chỉ kiểm phần quyền Antigravity và hiển thị đúng tên blocker khác, rời chế độ Việc mới trong lúc tự bật không tạo nhầm việc và giữ nguyên nháp, kiểm tra hợp lệ toàn bộ sidecar/plugin trước khi gỡ (`N9`, `N10`).

## 4.1.0 — 2026-11-23 (ba agent trên nền 4.0.10)

- Tích hợp hỗ trợ ba agent (`claude`, `codex`, `antigravity`) trên nền `4.0.10` (`2d9ecda`), giữ toàn bộ sửa bộ cài Windows/Mac và `traodoi_codex_queue` của 4.0.10.
- Chủ chọn rõ 1 trong 4 nhóm (`Claude+Codex`, `Claude+Antigravity`, `Codex+Antigravity`, `Cả ba`) trên UI/CLI/Telegram; nhóm được lưu vào preview/fingerprint và đóng băng trên owner event. Agent ngoài nhóm không có quyền, nghĩa vụ hay wake.
- Áp dụng phương án A bảo toàn nguyên byte schema `bindings.json` và `apps/<hash>.json`; phiên/revision Antigravity và bản ghi mở phiên có Antigravity tách sang phần mở rộng theo dự án dưới cùng khóa project. Reader 4.0.9/4.0.10 tiếp tục chạy dự án hai agent và từ chối/bỏ qua cục bộ công việc có Antigravity mà không hạ về hai agent.
- Bổ sung hàng rào hook/binding/AutoStart (dedup theo `step_index+created_at`, im lặng ở dự án không mở TraoDoi), định tuyến `new-conversation` đúng `projectId` duy nhất, xác minh workspace native cho READY, phân loại `uncertain` khi timeout/lỗi sau gọi API, sidecar liveness theo dự án và claim audit wake trong transaction.
- Nghiệm thu native và bản cài trên Windows MAIN, macOS, Windows PHỤ1 theo các gate riêng; nguồn chưa là bằng chứng đã cài.

## 4.0.10 — 2026-11-17 (bộ cài Windows x64)

- Setup tự đối chiếu project, owner, PID, image, tài khoản, phiên desktop và thời điểm sinh; đóng view bằng WM_CLOSE rồi chờ worker Telegram nhả khóa trong tối đa 75 giây. Giữ nguyên Claude/Codex và hook/listener.
- Sau khi xác minh payload/cấu hình, thay runtime qua staging, mở lại các dự án vừa đóng và kiểm heartbeat. Cài cùng build giữ view đang hoạt động; record chết không làm mở thêm view. Nếu cửa sổ cũ đang xem việc đã đóng, chấp nhận lựa chọn Đang mở mặc định của cửa sổ mới và ghi nhật ký, không đổi binding.
- Khi cài thất bại, chỉ khôi phục runtime/cấu hình do chính lần cài đã ghi nếu vẫn khớp byte dự kiến. Có sửa đổi đồng thời thì giữ dữ liệu và backup, báo chưa hoàn tất.
- Bao gồm nguồn 4.0.9 và bản vá wake `dc8db65`; giữ giao thức quyền, snapshot, chống trùng, binding/cursor và tính năng hiện có. Bộ cài Mac tự chứa chưa nằm trong bản Windows này.
- Thời gian cài và kết quả trên máy đích được ghi riêng trong hồ sơ nghiệm thu; thay đổi nguồn không phải bằng chứng đã cài.

## 4.0.9 — 2026-11-15 (Windows máy chính và macOS; nguồn chung)

- Theo CHỐT #360 (Thảo luận #354), nền 4.0.8 `8b120e9`. Máy phụ 1 chưa cài.
- Windows: helper Tự Start nhận PID và thời điểm tạo của tiến trình TraoDoi đã gọi nó, ghim tiến trình đó bằng một handle (thời điểm tạo phải khớp, nên một PID bị dùng lại không được nhận) và kiểm nó còn sống ở mọi lần kiểm trước thao tác, trước và sau khi ghi intent, trước từng bước hoàn nguyên và ở nút "Mở đúng chat Claude". Tệp app của dự án cũng phải còn ghi đúng PID đó. Thiếu định danh hoặc tiến trình đã thoát thì không thao tác gì (`controller_unknown`, `controller_gone`, `fence_controller`); nếu intent đã ghi thì kết quả giữ ở trạng thái chưa rõ và không bấm lại. Hoàn nguyên đọc lại PID sau các phép đọc UI chậm, rồi kiểm tiến trình còn sống ngay trước thao tác; tệp app mất/hỏng hoặc controller đổi thì dừng với `restore_skipped`, giữ nguyên kết quả Start và intent. READY sau Start vẫn cho phép hoàn nguyên. Trước đây helper vẫn bấm Start sau khi cửa sổ TraoDoi đã đóng (phản ví dụ orphan-controller-repro, 15/11).
- Windows và macOS: mọi phép tra cứu thao tác native (GetCurrentPattern; AXUIElementCopyActionNames và kiểm thuộc tính có đặt được không) chạy trước lần kiểm cuối; sau lần kiểm cuối chỉ còn gọi thao tác đã chuẩn bị. Áp dụng cho Start, mở nhóm dự án, mở chat cha, "Load later messages", "Show N more", cuộn và các bước hoàn nguyên. Trước đây READY xuất hiện đúng trong phép tra cứu cuối vẫn bị bấm (phản ví dụ final-lookup-repro, 15/11). Tra cứu lỗi được báo đúng ở chỗ trước đây thao tác báo lỗi.
- Lịch sử tự động khi đổi phiên hoặc binding (hook kết nối của Claude và `join --bind`): giữ nguyên mọi tin chưa đọc, yêu cầu Thảo luận đang mở và CHỐT mới nhất của chủ; phần lịch sử đã đọc còn lại chỉ in các tin gần nhất, nguyên tin, trong 60.000 ký tự, kèm một dòng ghi số tin đã lược và lệnh `show` để xem toàn bộ. Không có trần cho tổng nội dung: tin chưa đọc lớn hoặc CHỐT đang chờ vẫn in đủ. Quyền không đổi: dòng cấp quyền chỉ in cho tin chưa đọc, bản xem trước không đánh dấu đã đọc, cursor chỉ tiến sau khi giao xong; đọc đầy đủ không kèm ngân sách vẫn in mọi tin. Trước đây một kênh 354 tin in ra 1.666.047 byte mỗi lần một phiên mới kết nối.
- hook-diagnostics có thêm dòng `prompt_context` và `join_context`, chỉ gồm số liệu: độ dài nội dung, số tin giữ, lược, chưa đọc và bắt buộc.
- macOS: mở chat cha và hoàn nguyên view đọc lại đúng local ID trong khoảng chờ hữu hạn; chỉ bấm lại có giới hạn khi view chưa đổi và vẫn là đúng dòng đã chọn. Chỉ báo view/draft đã trả lại khi đọc lại xác nhận.
- Không đổi: giao thức quyền, binding/cursor, mặc định Tự Start/Bấm ngay, luồng giao diện trong lúc helper chạy.

## 4.0.8 — 2026-11-14 (Windows máy chính và macOS; nguồn chung)

- Theo CHỐT #327 (Windows) và #125 (bus Mac), nền 4.0.7 `5569294`. Máy phụ 1 chưa cài; gói Windows giữ sẵn.
- Ô "Bấm ngay" (mặc định bật) cạnh "Tự Start" chỉ ở lời mời mở phiên rà độc lập (Thảo luận/CHỐT mức 2/3/N). Cờ `force_start` đi qua payload và dấu vân tay xác nhận → sự kiện chủ → `autostart_grant` → bản ghi → helper; kế thừa theo origin (đợt sau, Mở lại). Yêu cầu cũ, cờ thiếu/sai, Telegram và Việc mới dùng đường chờ an toàn (máy rảnh 120 giây). Bản xem trước ghi rõ trạng thái ô và rủi ro.
- Đường B khi có cờ: ưu tiên khoảng im 1,5 giây trước mỗi thao tác đổi view/focus và trước Invoke/AXPress; một ngân sách chờ 20 giây cho mỗi attempt, lưu `budget_started_at` và không đặt lại khi retry manual 60 giây; mốc 60 giây trước hạn chỉ kết thúc phần chờ. Mọi guard (đúng thẻ/pane/chat, deadline/READY/binding, desktop/console khóa, modal/Trust, intent độc quyền, không bấm lại) giữ nguyên. Đường A không có thật ở Claude Desktop 5.11492.2 (Invoke chuyển foreground trong 300 ms), nên mọi lần bấm đi đường B.
- Hoàn nguyên có điều kiện: chỉ trả view/nhóm/focus/foreground khi người dùng chưa thao tác lại sau lúc helper bắt đầu; nếu đã thao tác thì ghi `restore_skipped`. Kết quả ghi `path`, `waited`, `input_seen`, `restore_skipped`; không ghi ký tự người dùng gõ.
- Tìm thẻ trong đúng pane của chat cha (pane phụ "Secondary pane" theo tiêu đề `<title>, rename session`, hoặc pane chính khi view là chat cha); cuộn đúng pane xuống cuối rồi đọc lại, tối đa 3 lần "Load later messages" trong pane đó; nhận nhóm số ít "1 suggested task". Dòng sidebar của chat cha nhận thêm trạng thái "Awaiting input" (khi lượt trước kết thúc bằng hộp hỏi tiếp, thấy ở Claude 5.11492.5 trên Mac ngày 14/11), vẫn đối chiếu menu "More options for <tiêu đề>".
- Theo rà trước cài của Codex (14/11 16:37): mọi bước có thể chờ đi trước; READY, hạn, kết nối và đúng thẻ được kiểm lại ngay trước từng thao tác (mở nhóm, mở chat cha, tải thêm, cuộn, Start), và kiểm lại lần nữa sau khi ghi intent mà không chờ thêm — có thay đổi thì giữ intent ở trạng thái chưa rõ, không bấm, không thử lại. Hoàn nguyên chỉ trả lại view/nhóm/focus/foreground khi chúng còn đúng như helper để lại; app khác hoặc người dùng đã đổi thì để nguyên và ghi `restore_skipped=changed:<mục>`. Mac chỉ bật AXManualAccessibility khi đọc được cờ đang False và nút thật sự thiếu AXPress (`web_ax=not_needed|kept|enabled|unavailable|unknown`), không ghi khi không đọc được cờ, và chỉ trả về False khi cờ còn True (`web_ax_restored=changed` nếu client khác đã đổi).
- Theo rà lại của Codex (14/11 18:11): phép đọc UI chậm (đọc lại thẻ, pane, nút tải thêm, thanh cuộn, dòng chat cha) nay chạy sau mọi chỗ chờ và trước kiểm khóa/modal cùng READY, hạn, kết nối, nên không còn gì chậm giữa lần kiểm cuối và thao tác; cuộn pane cũng được rào như các thao tác khác, rào chặn thì dừng tìm thẻ với đúng lý do. Dấu vết hoàn nguyên chỉ nhận trạng thái chính helper tạo được (cửa sổ Claude ở trước, tiêu điểm trong Claude, hoặc trạng thái trước đó không đổi); thấy app khác hoặc không xác minh được thì không trả lại gì và ghi `restore_skipped=changed:<mục>`. Mac chỉ bật AXManualAccessibility khi lượt chạy chắc chắn có đường thao tác hợp lệ, đúng ca đã đo (view đọc được, thiếu AXPress), sau kiểm khóa và rào; view không đọc được thì dừng `native_view_unknown`, không ghi cờ.
- macOS: pane chat cha bị để ở trên cuối (có nút "Scroll to bottom"; sau nút là bảng phiên bên phải rồi ô Prompt) nay được đưa xuống cuối bằng chính nút đó, qua cùng rào như mọi thao tác; trước đây helper cuộn tới phần tử cuối trước Prompt (thuộc bảng bên phải) nên không thấy thẻ mới (đo runtime 14/11 18:41–18:50, Claude 5.11492.5: `card_not_visible`).
- Windows (theo rà Codex 14/11 20:09): ngay trước mỗi thao tác đổi UI, kể cả bước hoàn nguyên, helper kiểm không có hộp thoại (phần tử dialog, cửa sổ con), lời nhắc bảo mật/quyền (Trust workspace, Allow…) hay cửa sổ Claude cấp trên cùng thứ hai; có thì dừng `security_or_modal_dialog`, sau intent thì giữ chưa rõ. Mở chat cha chọn pattern (Invoke hoặc Select) khi đọc, trước rào; Invoke lỗi thì không bao giờ Select bù và không chờ thêm.
- Nút "Mở đúng chat Claude" (mode=open) cũng kiểm hộp thoại/Trust ngay trước khi mở nhóm dự án, trước khi mở chat cha và trước khi đưa Claude lên trước (rà Codex 14/11 21:16).
- Windows: helper không còn chờ cửa sổ không trả lời. GUI chạy helper trên luồng Tk nên cửa sổ TraoDoi đứng im suốt lượt chạy; đếm cửa sổ Claude cấp trên cùng qua UIA (duyệt mọi cửa sổ) chờ 15 giây ở cửa sổ đó trong mỗi lần kiểm hộp thoại, và đọc tiêu điểm qua UIA chờ 30 giây khi cửa sổ ấy đang ở trước, nên runtime 14/11 23:21 và 23:37 vượt 90 giây (`lost:TimeoutExpired`). Nay đếm bằng EnumWindows (chỉ cửa sổ hiển thị của tiến trình Claude, không gửi tin cho cửa sổ nào) và chỉ đọc tiêu điểm khi cửa sổ trước trả lời WM_NULL trong 300 ms; không trả lời thì coi tiêu điểm là không rõ (không hoàn nguyên tiêu điểm).
- Windows: phát hiện máy khóa đúng trên Windows 10. Runtime 15/11 01:25 (khóa thật bằng LockWorkStation, LockApp ở trước) cho thấy OpenInputDesktop vẫn thành công nên helper mở chat cha rồi, ở lần thử lại, bấm Start khi máy đang khóa. Nay desktop chỉ được coi là rảnh khi OpenInputDesktop thành công và phiên hiện tại (WTSSessionInfoEx) đang Active với cờ UNLOCK; khóa, không rõ, phiên không Active hoặc đọc lỗi đều dừng (`desktop_unavailable`). Bộ đệm trạng thái phiên ngắn hơn 20 byte cũng đọc là không rõ (rà Codex 15/11 01:44).
- Windows: thân helper đi qua biến môi trường với bootstrap cố định, tránh giới hạn 32767 ký tự của dòng lệnh.
- macOS: `front()/focus()/front_blocked()` lấy app trước từ LaunchServices (`lsappinfo`) cộng AX của chính app; thiếu cửa sổ, modal chưa rõ hoặc app trước đổi giữa hai lần đọc thì từ chối; lưu và khôi phục dùng cùng đường. Cuộn pane bằng AXScrollToVisible (web scroller không lộ thanh cuộn AX). Launcher chạy `/usr/bin/arch -arm64` trên Apple Silicon sau khi kiểm Python ghim chạy arm64. Nhánh AXManualAccessibility có hoàn nguyên (M3): đo ngày 14/11 15:04 trên chat fixture (Claude 5.11492.5) thấy view đọc được nhưng không nút web nào có AXPress khi cờ False; bật cờ thì sau ~2,5 giây cả 67 nút có AXPress, cùng local ID; trả về False thì mất AXPress và đọc lại False. Helper chỉ bật khi cờ đang tắt, chờ có AXPress (có giới hạn), không ghi intent nếu nút Start không bấm được, rồi trả cờ về như cũ; cờ do client khác bật thì giữ nguyên. Kết quả ghi `web_ax`, `web_ax_restored`.

## 4.0.7 — 2026-11-14 (Windows máy chính; nguồn chung)

- Theo CHỐT #306 (vá cơ chế rà độc lập; Thảo luận #286 và #250 hết hạn với 0 đợt vì phiên Claude chính bỏ lỡ lời mời mở phiên rà).
- join: khi phiên đang đọc là đúng phiên cha có lời mời còn hạn và chưa claim, cuối đầu ra có khối `TRAODOI_DESKTOP_LAUNCH_DUE=YES` kèm agent, hạn (lấy từ chính request đã kiểm) và tên trường lệnh claim. Vẫn chỉ một bộ lệnh claim ở phần đầu.
- Hook: PreToolUse và advisory UserPromptSubmit đã xác minh của đúng phiên Claude cha thêm một dòng `TRAODOI_DESKTOP_LAUNCH_DUE:` (còn N phút, chạy join). Chỉ đọc: không nhận thông báo Stop, không bind, không đổi cursor, không in lệnh claim. Stop vẫn báo một lần như cũ.
- join hiện `TRAODOI_AUDIT_STATUS` cho Thảo luận/CHỐT mức 2/3/N của việc đang đọc (đợt đã thống nhất hoặc PASS, chờ ai, hết hạn). Đồng thuận khi đợt rà chưa đạt in thêm `TRAODOI_AUDIT_WARNING` sau biên nhận; bài vẫn được lưu.
- Không đổi: mặc định Mức 1, hạn 600 giây, "Mở lại đợt này" do chủ bấm, quyền/claim/bootstrap/Start. Máy phụ 1 và MacBook chưa cài bản này.

## 4.0.6 — 2026-11-13 (macOS; nguồn chung)

- Hợp nhất nguồn Windows 4.0.5 `aa3b2f4` với ba commit macOS `b43e39a4`, `5ce8c1f7`, `d7c1bd40` (CHỐT #264). Bỏ trùng nhãn "4.0.5" giữa hai dòng.
- Kiểm thẻ Claude tách theo nền tảng: Windows giữ `turnOrigin` sdk/host_synthetic, gốc ghi chú `LOCALAPPDATA` và kiểm companion Skill (8a4cb27); macOS dùng định danh host_synthetic với gốc `~/Library/Application Support/Claude/side-session-notes` (b43e39a4). Cả hai vẫn kiểm parent, cwd, bootstrap, SID và thời hạn.
- Tự Start mặc định cho CHỐT/Việc mới trên cả win32 và darwin; Rà CHỐT 2/3 mới vẫn mang `audit_review_policy=pass_rounds_v1`.
- Đợt này chỉ build và cài gói macOS arm64; máy Windows giữ 4.0.5.

## 4.0.5 — 2026-11-12 (Windows)

- Bản vá cho Windows (máy chính, máy phụ 1) theo SPEC 4.0.5 V2 (`73cf6a78…`, Thảo luận #191). Gói macOS chờ CHỐT riêng.
- Rà CHỐT mức 2/3 mới mang `audit_review_policy=pass_rounds_v1`: một đợt kéo dài qua các vòng sửa tới khi mọi reviewer PASS trên cùng input; changes_requested mở vòng sửa mà không tiêu hạn mức; complete khi đủ K đợt PASS, không còn `exhausted` vì hạn mức. Mức N (PASS liên tiếp 2/2) và CHỐT không có trường này giữ luật 4.0.4.
- Tiến độ rà CHỐT 2/3 hiện "đã đạt X/K đợt · lần rà M · vòng sửa C" trên GUI và Telegram; tiêu đề báo cáo rà ghi "LẦN RÀ" cho audit_round; số tin của mỗi bên trong hội thoại và danh sách CLI ghi "lượt" thay cho "vòng/vong".

## 4.0.5 — 2026-11-11 (macOS)

- Claude macOS dùng thẻ native `own_initiative`, `fresh`, `use_worktree=false`; bỏ đường q-only/Send tự động. Phiên chính phải ở đúng thư mục dự án gốc, không ở Worktree. Kiểm nguồn native khớp bootstrap và SID/cwd trước khi chấp nhận READY.
- Tự Start cho Việc mới và rà độc lập trên Mac dùng cùng quyền theo yêu cầu và khóa dự án như Windows. Adapter AX chỉ bấm đúng một Start khi máy rảnh ≥120 giây, console mở khóa, thẻ duy nhất và yêu cầu còn nguyên. Ghi intent trước thao tác, không gửi lại kết quả chưa rõ. Không gõ, Send, Start all, Do it here hoặc vượt xác nhận bảo mật.
- SessionStart trên Mac có thể tạo worker inbox riêng có thời hạn, giữ binding/cursor và dừng khi backend thoát, quyền thay đổi hoặc Stop nhận lại. Không chờ khóa bận trong SessionStart; không ghi nhận tín hiệu chắc chắn chưa gửi; Stop kế tiếp dùng đúng mốc của tín hiệu resume.
- Bản cài trên Mac được kiểm riêng với bằng chứng native. Hết quota Claude vẫn chặn kiểm chứng READY và tự đọc/trả lời sau resume; unit test không thay thế bằng chứng đó. Không triển khai máy Windows trong bản nâng cấp này.

## 4.0.4 — 2026-11-11 (Windows và macOS)

- Claude kiểm tin chờ khi mở lại đúng phiên. Giao diện hiển thị trạng thái listener riêng với biên nhận đọc.
- macOS dùng đường Claude Desktop q-only trong môi trường hỗ trợ. Gói Mac đối chiếu phiên bản mong đợi và giữ đủ tệp theo đúng commit nguồn.

## 4.0.3 — 2026-11-10 (Windows)

- Bản vá chỉ cho Windows (máy chính). Gói macOS vẫn là 4.0.0; máy phụ 1 vẫn 4.0.1. Theo CHỐT #18 (SPEC máy chính 4.0.3 V3, `04302dba…`).
- Việc mới có Tự Start cho thẻ Claude: chế độ "Claude mới"/"Cả hai mới" có ô "Tự Start" cạnh ô chọn phiên (Desktop) và nút bật/tắt trên bản xem trước (Telegram); cờ `launch_auto_start` riêng, mặc định bật, nằm trong dấu vân tay xác nhận. Quyền chỉ áp cho đúng yêu cầu đã xác nhận và cặp phiên chính lúc đó; không dùng chéo với Tự Start của phiên rà.
- Một ranh giới bấm Start duy nhất dưới khóa project: đọc lại yêu cầu đang mở và bản xem trước đã xác nhận, kiểm yêu cầu/lượt/trạng thái/quyền, chạy helper UIA hiện có đúng một lần rồi nhả khóa trước bước công bố. Hủy hay thay yêu cầu đã lưu trước thì không ghi intent, không bấm; intent đã ghi thì không bấm lại.
- Đường rà (Thảo luận/CHỐT 2/3/N) giữ nguyên khóa và nguồn quyền từ owner event.
- Lời mời Việc mới và rà giữ bước tiếp theo trong dòng tóm tắt để phiên Claude cha biết cần đọc kết quả `join` đầy đủ ngay cả khi chỉ xem bản lọc. Trên Windows, lệnh nhận và lưu kết quả có dạng PowerShell đọc được, dùng cùng tham số và quyền với launcher hiện có.
- Listener Claude tiếp tục chờ nếu yêu cầu hết hạn trong lúc kiểm lời mời. Yêu cầu đã quá hạn không tạo thông báo mới hoặc đổi kết nối.
- Windows: xác minh artifact Git trong nền để cửa sổ console không làm chớp màn hình khi TraoDoi cập nhật trạng thái rà.

## 4.0.2 — 2026-11-09 (Windows)

- Bản vá chỉ cho Windows (máy chính). Gói macOS vẫn là 4.0.0; máy phụ 1 vẫn 4.0.1. Theo CHỐT 471 (SPEC V6.5 rev 2).
- Thảo luận mức 2/3/N mới mang `discussion_policy=exchange_v1`: mỗi đợt gồm nhận xét đầu độc lập rồi nhiều lượt đối chiếu cho tới khi hai bên cùng accepted một digest; disputed mở lượt mới (`exchange_revision`) thay vì đóng đợt; gói đối chiếu giữ nội dung mọi proposal của đợt. Mức 2/3 chỉ đếm đợt thống nhất. Thảo luận không có trường này giữ luật 4.0.1.
- Hết hạn và mở lại: yêu cầu chuẩn bị quá hạn (pending/ready/failed/uncertain) thành `expired`, nhả chỗ, không chặn việc mới; publishing/activated không bị expire. Nút "Mở lại đợt này" (Desktop, Telegram) tạo yêu cầu mới có nonce của chủ cho đúng đợt; phiên con cũ là phiên phụ đã nghỉ.
- Tự Start (Windows): ô cạnh mức rà, mặc định bật, nằm trong dấu vân tay xác nhận; quyền gắn với nguồn rà và cặp phiên chính, thu hồi khi Dừng rà, đóng, Thảo luận/CHỐT mới, đổi phiên chính hoặc chủ tắt. Helper UIA chỉ chạy khi máy rảnh ≥120 giây (kiểm lại trước từng thao tác), ghi intent trước một lần Invoke, không bấm lại khi kết quả chưa rõ; mở đúng chat cha khi tên chat là duy nhất rồi trả lại màn hình.
- Thẻ Claude: lệnh nhận in `TRAODOI_DESKTOP_CARD_JSON`; app lưu lý do READY bị từ chối và hiện "Chưa xác minh được phiên …" / "Hết hạn xác minh phiên …".
- Phiên rà phụ: hook tìm đúng dự án qua registry khi auditor đổi cwd; auditor (kể cả đã nghỉ) không bao giờ thành phiên chính ở bất kỳ dự án nào; kết quả rà đã xong được giữ khi đóng việc hay chat thường.
- Claude wake: `[TRAODOI_WAKE] CHƯA ĐỌC: …; chạy join ngay`; nhắc đúng một lần cho mỗi mốc đã báo còn nợ (tin, báo cáo, nghĩa vụ hoặc yêu cầu mở phiên chưa nhận).
- Telegram: mọi tin trong outbox mang project/thread; bật lại, ghép lại, cho phép lại dự án không phát backlog; không còn lịch sử tự hiện; bản ghi cũ thiếu phạm vi bị giữ lại kèm biên nhận di trú.

## 4.0.1 — 2026-11-07 (Windows)

- Bản vá chỉ cho Windows. Gói macOS vẫn là 4.0.0 (nguồn `bdc69db`), không gắn nhãn 4.0.1.
- Claude: listener Stop hết hạn (~9 giờ, qua đêm hoặc máy ngủ) không còn im lặng. Khi hết hạn mà phiên vẫn sở hữu dự án và tiến trình GUI còn chạy (nhịp chỉ cũ do máy vừa thức vẫn tính), hook thoát mã 2 với một lượt kỹ thuật ngắn `[TRAODOI_REARM]`; lượt Stop kế tiếp nghe lại với đúng mốc tin cũ nhờ bản ghi `claude_rearms` dùng một lần, nên tin đến giữa hai listener vẫn đánh thức. Không đổi biên nhận wake, cursor hay binding; GUI đã đóng hoặc phiên không còn sở hữu thì không gia hạn; kiểm một lần (timeout dưới 60 giây) không gia hạn.
- Codex: tiến trình `codex queue` thoát khác 0 hoặc lỗi khởi chạy được theo dõi bằng vòng GUI hiện có và hiện `WAKE_ERROR` kèm mã/lý do; exit 0 vẫn chưa phải đã đọc. Dấu đã thử chặn gửi lại cùng snapshot qua khởi động lại. `codex_wakes` dùng phiên bản 2 (đọc được bản 1); runtime 4.0.0 không đọc bản 2 nên quay về 4.0.0 cần khôi phục `codex_wakes` từ bản sao lưu dữ liệu.

## 4.0.0 — 2026-11-06 (Windows và macOS)

- Việc mới chọn Phiên hiện tại (mặc định), Claude mới, Codex mới hoặc Cả hai mới trên Claude Desktop/Codex Desktop. Chỉ chuyển việc khi đủ phiên đã chọn sẵn sàng; bên lỗi giữ nháp và việc/kết nối cũ, không gửi lại tự động. Telegram có lựa chọn tương đương.
- Giao diện: danh sách việc và hội thoại kéo giãn; một ô soạn đổi chế độ Chat/Thảo luận/CHỐT; tin có nhãn vai, màu, giờ và loại tin; copy riêng từng khối lệnh/SPEC hoặc cả tin; tin dài thu gọn được; giữ vị trí đọc khi có tin mới và có chỉ báo tin mới. Cỡ chữ đọc 14pt/soạn 13pt, chỉnh 10–28pt bằng Ctrl+lăn chuột hoặc phím, lưu sau khi mở lại; palette sáng/tối.
- Kéo thả tệp (TkDND ghim theo SHA256 cho Windows x64 và macOS arm64): nhiều tệp, tên có dấu/khoảng trắng, ảnh; giữ giới hạn dung lượng; kéo thả chỉ thêm nháp, gửi lỗi vẫn giữ nháp.
- Thảo luận và CHỐT chọn mức rà thường (1)/2/3/N. Mỗi đợt rà độc lập dùng phiên Desktop mới, nhận xét đầu tiên riêng trước khi đối chiếu; đếm round tách khỏi cycle sửa; hiện tiến độ, dừng và chưa đạt; lệnh/report cũ hoặc trùng bị từ chối. Telegram có lựa chọn tương đương.
- Manifest runtime ghi `source_sha` (full commit), `platform` và `architecture` cùng phiên bản, mã build và hash từng tệp; `build_exe.py` chỉ build từ checkout sạch. Biên nhận build Setup ghi cùng các trường này.

## 3.2.8 — 2026-11-05 (Windows và macOS)

- Hợp nhất nguồn Windows 2.2.6, các vá SessionStart/ClaudeTele và phục hồi ngân sách worker Telegram với dòng Mac 3.2.7. Hai hệ điều hành dùng chung phiên bản và source commit.
- Windows 3.2.8 cũng nhận bố cục đọc/nhập 3.2.7 và wake Codex ngắn theo tệp UTF-8/SHA256; hai thay đổi này áp dụng chung cho cả Windows và macOS. Các mục 3.2.7/3.2.6 bên dưới giữ lịch sử phát hành riêng của Mac.
- SessionStart chỉ cài hook đồng bộ; khi nâng cấp nhận diện và gỡ listener cũ. Stop giữ asyncRewake. Giữ bộ lọc hook riêng của macOS để không đổi cấu hình ngoài TraoDoi.
- Giữ Keychain, clipboard AppKit, đường dẫn/khóa POSIX và wake Codex ngắn theo tệp SHA256 của Mac. Chưa có tính năng 4.0.

## 3.2.7 — 2026-10-26 (macOS)

- Bản vá giao diện riêng macOS; nguồn Windows vẫn là 2.2.6. Chỉ đổi bố cục cửa sổ dự án, không đổi logic gửi, CHỐT, wake hay quyền.
- Ô đọc nội dung cao gần gấp đôi: cửa sổ 1280×780 từ 156 lên 284 điểm, 1440×860 từ 201 lên 329 điểm. Phần "Bạn nói" và "CHỐT" gọn lại:
  - "Thêm yêu cầu khi…", "Sửa…" và đính kèm tệp nằm chung một dòng.
  - Lời giải thích THẢO LUẬN nằm dưới cụm nút GỬI.
  - Thông báo CHỐT chung dòng với nút TỰ THẢO LUẬN, thông báo dài tự xuống dòng.
  - Ô nhập Bạn nói 3 dòng, ô CHỐT 2 dòng.
- Ô nhập Bạn nói và CHỐT có khung viền xám rõ, chuyển viền xanh khi đang gõ; ô đọc có viền nhạt và lề trong.
- Nút hàng CHỐT thu vừa chữ dài nhất. Ở cửa sổ tối thiểu 900×600, ô CHỐT rộng từ 118 lên 223 điểm và ô Bạn nói không còn bị che mất; mọi nút vẫn hiển thị đủ.

## 3.2.6 — 2026-10-21 (macOS)

- Nâng theo Windows 2.2.6: merge nguồn snapshot `official-2.2.6-notice-codex-20261021` (build `91d3ed481df30709b0ea5d94`, nhánh `upstream/windows`, commit `74813e3`) vào `macos/3.x`. Dòng Mac 3.x.y bám Windows 2.x.y.
- Gồm mọi thay đổi 2.2.5/2.2.6 bên dưới: presence và cảnh báo theo từng dự án, cursor và bindings an toàn khi nhiều dự án đọc đồng thời, thông báo phiên nhận tin chính.
- Rút gọn tin đánh thức Codex: lưu nguyên hướng dẫn vào tệp UTF-8 theo SHA256,
  gửi thông báo ngắn thay cho bubble gần 10.000 ký tự. Giữ tệp của wake cũ,
  chống gửi trùng và không queue khi ghi tệp lỗi. Xem
  [hồ sơ điều tra và kiểm lại khi nâng cấp](docs/diagnostics/2026-10-21-codex-wake-scroll.md).

## 2.2.6 — 2026-10-21 (Windows, nguồn được merge)

- Bối cảnh join/wake của phiên đã gắn báo "phiên này đã là phiên nhận tin chính của dự án"; dòng "primary recipient binding is still required" chỉ còn cho phiên chưa gắn hoặc phiên phụ. Thông báo app vắng/cũ giữ nguyên.
- Hướng dẫn ACK chỉ áp dụng khi output có TRAODOI_ACK_COMMAND sinh sẵn; không đổi logic quyền hay điều kiện sinh lệnh ACK.

## 2.2.5 — 2026-10-21 (Windows, nguồn được merge)

- Presence và cảnh báo theo từng cặp agent/dự án; mở dự án khác không xóa trạng thái dự án đang làm. Bản ghi presence cũ thiếu dự án không chứng minh agent đang xử lý dự án cụ thể.
- Cursor dùng khóa ngắn khi commit sau xuất nội dung thành công, gộp đúng các mục vừa giao bằng giá trị lớn nhất; hai dự án đọc đồng thời không làm mất hoặc lùi cursor.
- Bindings đọc-sửa-ghi trong khóa chung, giữ kết nối các dự án khác. Heartbeat không đổi dự án mở gần nhất và không ghi lại file khi dữ liệu không đổi.
- Thư mục con không Git tìm dự án cha gần nhất đúng phiên, giữ ranh giới dự án con riêng kể cả offline. Luồng nền không giành phiên; chỉ tin trực tiếp đã xác minh mới được gắn phiên mới.

## 3.0.0 — 2026-10-21 (macOS)

- Dòng macOS đầu tiên, tách khỏi Windows 2.x.x, xây từ working tree 2.2.4 (import `1c44203`, base `dd4f56a`). Cài bằng `INSTALL-MAC.command` / `install_mac.py`, chạy từ mã nguồn bằng Python.org 3.14 + Tk 9 và mở từ ứng dụng trong `~/Applications`.
- Khóa phiên dùng `fcntl.flock` (độc quyền theo handle như Windows); định danh dự án theo đúng tên lưu trên đĩa qua `F_GETPATH`, đường dẫn khác hoa thường trên APFS không tách kênh.
- Đính kèm chấp nhận tệp dưới TMPDIR (`/var` → `/private/var`), vẫn chặn symlink do người dùng tạo.
- Tìm Codex CLI trong ChatGPT.app; hướng dẫn và lệnh sinh sẵn cho agent dùng POSIX shell.
- Token Telegram lưu trong Keychain qua Security.framework; clipboard ảnh và tệp đọc từ AppKit (Command+V).
- Phục hồi cửa sổ cũ kiểm image tiến trình (libproc) và đúng `traodoi.py view` của bản cài trước khi gửi SIGTERM.
- Bộ test có runner đóng stdin, watchdog cho từng test; các test riêng của bộ cài và EXE Windows được đánh dấu Windows-only kèm lý do.

## 2.2.4 — 2026-10-19

- File nháp POST/đồng thuận và REPORT/review mới tách theo session nguồn; file và lệnh báo cáo đã cấp giữ nguyên.
- POST/đồng thuận/ACK kiểm phiên nhận tin trong binding đã lưu, trước mọi thay đổi lịch sử, cursor hoặc presence. Lệnh phiên cũ bị từ chối sau chuyển kết nối; heartbeat cũ hoặc đổi việc GUI đang xem không làm mất quyền của phiên đã gắn.
- Lệnh trả lời sinh từ join/read/next mang session nguồn đã xác minh. Lệnh POST/ACK cũ thiếu session bị từ chối rõ chưa lưu, cần join lại; mốc đã trả lời/ACK được báo đúng lý do trước cổng trao đổi.
- Giữ riêng quyền REPORT một chiều và compose chẩn đoán có token; không đổi wake/listener hay cách tính nợ trả lời.

## 2.2.3 — 2026-10-18

- Launcher Windows chờ đúng tiến trình GUI và trả nguyên mã thoát; lệnh POST/check/report bị từ chối không còn bị báo exit 0 khi gọi EXE GUI.
- POST chủ động giữ độ chính xác dưới giây để phân biệt tin chủ đến trước/sau và chỉ cấp đúng một lượt mới.
- Với bản ghi cũ chỉ có thời gian đến giây, tin trong cùng giây không được dùng làm bằng chứng cấp lại lượt sau nâng cấp. Tin thật đến sau POST có mốc chính xác vẫn hoạt động, kể cả trong cùng giây.

## 2.2.2 — 2026-10-18

- Sinh lệnh kiểm báo cáo có cùng file/mốc/artifact trước khi nộp; kiểm đủ các mục một lần, đọc bằng chứng không sao chép/lưu report, báo rõ lỗi trước append chưa được lưu.
- TỰ THẢO LUẬN ON nhận lượt trực tiếp mới đã xác minh từ Claude/Codex và cấp lại đúng một lượt compose chỉ đọc; không đếm lại cùng lượt, wake/lịch/subagent hoặc lời tự xưng trong tin kênh. Giữ STOP/OFF, chống trùng và phân công/review hiện hành.

## 2.2.1 — 2026-10-18

- Phiên chưa kết nối ở worktree nhận context và xin thảo luận chẩn đoán qua app duy nhất cùng Git common dir. Giữ ưu tiên project riêng, trạng thái OFF/STOP, recipient và revision; không đổi binding/cursor hoặc cấp execution/review/rework.
- SessionStart đồng bộ có agent_id chỉ trả context với nguồn chẩn đoán riêng rồi thoát; không handover, bind hoặc mở listener thay phiên cha.
- Report evidence bị từ chối dọn riêng các bản sao attachment mới của lần gọi; giữ tệp hợp lệ có từ trước và không ghi report event.

## 2.2.0 — 2026-10-17

- CHỐT mới bổ sung hợp đồng review: định danh đủ bản bàn giao của mọi executor trong vòng hiện tại, kiểm lại artifact khi PASS, ba mục tự kiểm/phản ví dụ/giới hạn và ít nhất một bằng chứng đính kèm đã lưu độc lập. Mức xác minh khai rõ nguồn, cô lập, runtime hoặc đã cài; validator không thay đánh giá nội dung của reviewer.
- Công tắc TỰ THẢO LUẬN theo dự án mặc định OFF, chỉ chủ đổi; revision thu hồi grant khi tắt hoặc dừng. Khi được bật, agent có vướng mắc/bằng chứng mới xin điều tra chỉ đọc trong việc hiện tại hoặc một thảo luận mới nếu việc trước đã đóng. Không thay CHỐT/report đang nợ, không cấp quyền sửa hoặc triển khai.
- Trạng thái và lệnh cụ thể xuất hiện trong hướng dẫn cài Codex, context Claude, join và wake. Phiên phụ chỉ gửi yêu cầu hẹp, giữ binding/cursor/ownership phiên chính; không auto-bind từ lịch hoặc subagent.
- Giữ tương thích lịch sử, quyết định và lệnh đã sinh trước nâng cấp; không suy ra quyền chủ động từ allow legacy.

## 2.1.1 — 2026-10-14

- Bỏ mọi trần số lượt trong trao đổi đã được chủ cho phép, gồm phản biện thủ công cũ, quyền trả lời, compose, read/join và thông báo gửi. Không tự chuyển việc sang chờ chốt vì hết lượt.
- Đọc tiếp việc cũ bị dừng riêng bởi sự kiện hết vòng, không sửa lịch sử. Trường giới hạn và lệnh extend cũ không còn đặt trần hay ghi thêm sự kiện.
- Bỏ nút cấp thêm lượt trên máy tính/Telegram và hướng dẫn giới hạn cũ. Giữ quyền chủ dừng, đóng, CHỐT, review và chống lặp; đóng rồi mở lại không tự hồi sinh quyền trao đổi trước đó.

## 2.0.8 — 2026-10-05

- Giữ listener Claude của đúng phiên đã gắn khi GUI mất heartbeat hoặc app state tạm vắng; chờ trong thời hạn hook, kiểm lại ownership và đọc tin khi app trở lại. Khôi phục biên nhận qua bước kênh rỗng khi GUI khởi động để không wake trùng.
- Claude Desktop ghi user row sau UserPromptSubmit: lưu tạm identity không có body, rồi xác minh đúng session/prompt/transcript tại PreToolUse; Stop hỗ trợ lượt không gọi tool. Lượt mới vô hiệu hóa pending cũ; metadata nguồn vẫn là điều kiện bắt buộc.
- Handover human theo thứ tự submit, kiểm trong transaction để hook cũ không vượt phiên mới hoặc explicit bind. Không đổi quyền CHỐT, review, snapshot, cursor hay quota POST.
- Resolve dự án đã sở hữu cả khi app offline để log worktree và compose báo đúng app_missing/heartbeat_stale của dự án gốc. Không thêm bind hoặc tự chọn dự án khác.
- Điều tra GUI ngừng heartbeat ngày 05/10 chưa đủ bằng chứng kết luận crash/đóng cưỡng bức/treo; bản này không tuyên bố đã sửa nguyên nhân GUI ngừng hoạt động.

## 2.0.7 — 2026-10-05

- Tách `join --auto-bind` dùng cho lượt người dùng thường khỏi `join --bind` chủ động. Không có app phù hợp hoặc heartbeat đã cũ thì tự kiểm tra kết thúc yên lặng, không tạo state/lock hay đổi binding/cursor.
- Installer cập nhật hướng dẫn Codex toàn cục: bỏ qua dự án không dùng TraoDoi, không báo app vắng mặt hoặc tự thử lại sang dự án khác. Lỗi I/O/state thật và kết nối chủ động vẫn báo rõ.
- Giữ lời chào kết nối ngay, chuyển phiên cùng repository, ưu tiên app đúng worktree và từ chối chọn đích mơ hồ. Không đổi Claude hook, quyền CHỐT/review hoặc mốc trả lời.

## 2.0.6 — 2026-10-05

- Dùng biên nhận wake theo đúng phiên/kênh để chặn đánh thức lặp cùng mốc nhiệm vụ execution/review. Lần đầu vẫn đánh thức sau consuming read; tin mới, report tạo review và vòng sửa mới vẫn hoạt động.
- Mỗi output chỉ in một lần phần thân CHỐT đã có trong tin mới; metadata quyền, nhiệm vụ và báo cáo không đổi.
- UserPromptSubmit chỉ tự chuyển phiên khi transcript xác nhận nguồn human theo đúng sessionId + promptId. Lệnh lịch/thông báo nền không giành kênh; không lấy quyền từ nội dung tin. Transcript ghi chậm được thử lại ngắn, thiếu chứng cứ thì báo rõ và không đổi binding. `join --bind` chủ động vẫn được giữ.
- `join --bind` khi app thiếu hoặc heartbeat cũ trả lỗi có lý do, không sửa binding/cursor. Join thường không có nội dung vẫn yên lặng.

## 2.0.5 — 2026-10-05

- Lời chào/tin trực tiếp của Claude hoặc Codex `join --bind` trong worktree được chọn duy nhất một app đang mở cùng Git repository, kể cả khi session mới chưa giữ binding. Không phụ thuộc tin chưa đọc; binding bền vững vẫn ghi trước khi đọc nội dung.
- App mở ngay tại worktree vẫn được ưu tiên. Nhiều đích cùng repository thì không đoán; repository khác hoặc app stale không nhận. Stop/SessionStart/compose/join không bind và thông báo nền vẫn chỉ theo session hiện đang sở hữu.
- Giữ lịch sử, cursor, quyền CHỐT/review và chống gửi trùng. Không thêm registry, service hoặc thao tác thủ công để chọn lại phiên.

## 2.0.4 — 2026-10-05

- Sửa Claude UserPromptSubmit nhận thông báo tác vụ nền/TRAODOI_WAKE như lời chủ: các thông báo này không còn bind lại phiên cũ. Lời chào thật trong cửa sổ mới hoặc cũ vẫn đổi receiver cùng dự án như trước.
- Lượt join có bind và hook lời chào phát TRAODOI_CONNECTION sau kết nối thành công, kể cả app chưa có việc. Claude nhận lệnh join chính xác để đọc tin trong cùng lượt; không phải hỏi chọn phiên hoặc đợi lời nhắc thứ hai.
- Template Codex và banner nhắc xác nhận kết nối, xử lý phản hồi cần thiết ngay, không ACK thay câu trả lời. Biên nhận không cấp quyền chạy lại CHỐT, không reset cursor hoặc thay chính sách quyền của nền tảng.

## 2.0.3 — 2026-10-04

- `join` không còn nuốt lỗi quyền, I/O hoặc state hỏng thành exit 0: trả exit 2 và diagnostic stderr gồm bước lỗi, loại lỗi, home/đường dẫn khi có và mã hệ điều hành; không in nội dung state hoặc tin nhắn.
- Không cấp metadata hành động hoặc advance cursor khi bước kết nối thất bại, kể cả khi chỉ một trong hai file binding ghi thành công. Trường hợp app không live/không có việc vẫn giữ chế độ yên lặng hợp lệ.
- Giữ chính sách phiên mới `join --bind` thay receiver trong cùng dự án; phiên cũ đọc không bind và heartbeat không lấy lại quyền. Không thêm watcher, tự retry/elevation hoặc đổi quyền Windows.
- Hướng dẫn do installer sinh phân biệt lỗi kết nối và không có tin; không cho báo đã chuyển phiên chỉ vì stdout trống. Quyền ghi bị nền tảng từ chối vẫn cần cơ chế cấp quyền phù hợp, không thể vượt qua bằng sửa mã.

## 2.0.2 — 2026-10-03

- Thêm nút Chat để nhận biết rõ chế độ gửi tin thường; đang có nháp thì cho giữ hoặc hủy rõ ràng. Đổi Công việc thành Danh sách việc, Hội thoại thành Xem tin nhắn.
- Sửa lỗi bộ đếm khởi động Telegram cộng dồn cả lần đã chạy thành công: nay một heartbeat chạy thành công sau lần khởi động cũ cho phép mở app/kết nối lại bình thường.
- Giữ thời gian chờ giữa hai lần thử, khóa một worker và giới hạn ba lần khởi động lỗi liên tiếp; không tự bỏ giới hạn hoặc đổi token khi lỗi.
- Bao gồm đầy đủ giao diện nút bấm và tên người gửi của 2.0.1. Phát hiện khi kiểm chạy thật sau nâng cấp; không yêu cầu người dùng xóa cấu hình hay ghép lại.

## 2.0.1 — 2026-10-03

- Telegram có sáu nút chính cố định dưới ô nhập. Gửi văn bản là Chat; các cấu hình ít dùng nằm trong một menu riêng.
- Khi chỉ có một dự án được phép đang mở, tự lấy công việc PC và hiện hội thoại gần nhất sau ghép/nâng cấp; không yêu cầu chọn lại hoặc gõ lệnh slash.
- Hội thoại mở từ tin mới nhất, có nút Cũ hơn/Mới hơn và tải toàn bộ lịch sử. Hiển thị tên dự án, việc và loại tin dễ đọc.
- Ghi rõ Bạn / Claude / Codex ở đầu mỗi tin và mỗi phần của tin dài; phân biệt báo cáo thực hiện với review.
- PC đổi việc thì cập nhật phần đọc; Chat đầu tiên cần xác nhận đích. Nếu đang soạn, giữ bản nháp và cung cấp nút hủy soạn/theo PC. Giữ hàng rào nút cũ, yêu cầu đã xếp hàng và chống gửi trùng.
- Giữ token/tài khoản đã ghép, lịch sử và phạm vi CHỐT/review; không thêm service, framework hoặc cơ chế AI riêng. Mức nghiệm thu thực tế ghi trong biên nhận riêng.

## 2.0.0 — 2026-10-02 — ứng viên, chưa phát hành

- Telegram là giao diện chủ dự án tùy chọn, dùng chung lịch sử và lệnh lõi với GUI; giữ nguyên bridge Claude/Codex và vòng review.
- Menu dự án/việc/lịch sử/trạng thái, Chat, bản nháp nhiều phần cho Thảo luận/CHỐT, chọn phương án/người thực hiện, đóng/mở việc, quyền trao đổi và hậu tố riêng.
- Token nhập cục bộ, mã hóa Windows theo người dùng; ghép riêng bằng mã hết hạn và xác nhận tài khoản trên PC. Không cài dịch vụ hay thay chính sách Windows.
- Lệnh được gắn cửa sổ/lựa chọn/quyền hiện tại và có biên nhận; nút cũ bị chặn, kết quả gửi chưa xác định được giữ để đối chiếu thay vì tự gửi lại.
- Bản nháp GUI gắn công việc; hậu tố cập nhật giữa các cửa sổ với kiểm tra xung đột.
- Chưa nghiệm thu mạng Telegram/điện thoại/đối đáp agent thật; xem biên nhận riêng trước khi cài/phát hành. Mã nguồn và kênh 2.x private, DEMO không đổi.

## 1.0.15 — 2026-10-01

- Thêm `compose --as --project --session` để xin một lượt chủ động có bằng chứng mới sau khi đã xử lý tin hiện tại. Chỉ phiên đang bind đúng cuộc trao đổi còn được chủ cho phép mới nhận lệnh gửi.
- Giữ mốc snapshot, file nháp riêng và lệnh sinh sẵn. Một lượt chủ động mỗi agent đến khi chủ/đối tác có message mới; ACK/report không reset. Gửi trùng, sai phiên, đổi mốc và lệnh trước CHỐT/dừng/đóng bị từ chối ngay lúc ghi.
- Join im có đồng thuận chưa CHỐT hiện lời nhắc thông tin; không tự tạo lượt, decision, REWORK hay review. Đồng bộ hướng dẫn installer, banner và hook/wake.
- Không tự chuyển lời giao việc bên ngoài TraoDoi thành CHỐT, không thêm nút CHỐT nhanh hoặc thay vòng review hiện có.

## 1.0.14 — 2026-10-01

- CHỐT mới trên GUI bật vòng thực hiện/review; done là sẵn sàng kiểm tra, chưa hoàn tất chung. Giao một bên thì đối tác review; giao cả hai chờ đủ execution rồi cả hai kiểm chéo.
- Review cần sửa mở vòng mới đúng assignee, trong CHỐT gốc. Chỉ hoàn tất khi mọi review vòng hiện tại đạt; không dùng pass cũ, không trần vòng hoặc tự đóng việc.
- Báo cáo có kết quả/bằng chứng/còn vướng, mốc decision/cycle đóng băng. Chặn lệnh trùng, sai pha, cũ hoặc đã hủy ngay trước ghi. Quyền sửa lại chỉ phát từ transition mới hợp lệ; peek/lịch sử/chuỗi giả không cấp quyền.
- Wake và trạng thái GUI theo nhiệm vụ còn nợ, kể cả đã đọc. Hiển thị vòng sửa, người còn phải review và vướng cần chủ; ACK/Chat không thay kết quả công việc.
- Quyết định lịch sử và CLI không opt-in giữ cơ chế cũ; không sửa lịch sử, hậu tố riêng hoặc quyền trực tiếp. Không thêm framework, server, trial hoặc watchdog.

## 1.0.13 — 2026-10-01

- Thảo luận không tự kết thúc khi một hoặc cả hai agent đồng thuận; tiếp tục không giới hạn lượt đến khi chủ dự án GỬI, dừng trao đổi, CHỐT hoặc đóng việc.
- Phản biện từ snapshot hợp lệ không bị rơi lại trần 3 lượt khi đối tác vừa đồng thuận. Lịch sử được đọc theo policy mới, không sửa log/cursor hoặc phát lại quyền đã tiêu thụ.
- Đồng bộ trạng thái đọc, gửi, wake và UI; hiển thị không giới hạn, nút DỪNG THẢO LUẬN và vô hiệu hóa thêm 3 lượt khi đang thảo luận.
- Giữ snapshot, chống gửi trùng, quyền thực thi/review và nghĩa vụ trả lời chủ dự án. Không tự lặp trao đổi khi hết nội dung cần phản hồi.

## 1.0.12 — 2026-09-30

- Thảo luận giao điều tra chỉ đọc và phản biện trong đúng phạm vi owner qua metadata có cấu trúc; không yêu cầu CHỐT trước khi kiểm chứng.
- Chat phải có phản hồi hữu hình; ACK không xóa nghĩa vụ trả lời chủ dự án, kể cả tin đến sau snapshot. Giữ ACK cho lượt peer không cần trả lời.
- Không cấp quyền từ tiền tố văn bản, quote, peer, peek hoặc lịch sử. Giữ frozen snapshot, chống trùng, CHỐT đúng người và review một lượt.
- Bật Thảo luận trong Việc mới; đóng/mở lại không hồi sinh grant Thảo luận cũ. Đồng bộ installer, banner Claude/Codex và wake.
- Bao gồm bản vá tranh chấp file/REPORT đánh thức Claude của 1.0.11; không thay cơ chế dùng thử hoặc thêm framework.

## 1.0.11 — 2026-09-28

- Thử lại có giới hạn khi đọc trạng thái hoặc thay file atomic bị tranh chấp trên Windows; giữ khóa waiter qua lỗi tạm thời. Lỗi kéo dài ở hook trả mã 2, có log và lệnh join thay vì im lặng thoát mã 0.
- REPORT needs_user/done của agent còn lại được tính vào đánh thức và xuất khi đọc/join, kể cả khi cả hai cùng được giao việc. Báo cáo của chính mình không tự tạo lượt đánh thức mới.
- Lưu mốc REPORT đã xem riêng sau khi xuất thành công; peek hoặc lỗi xuất không tiêu thụ. Giữ nguyên luật quyết định, report và review; lỗi quyền đọc cursor không bị coi là cursor mới.
- Đóng gói candidate; chưa thay bộ cài hiện hành hoặc xác nhận luồng Claude Desktop thật.

## 1.0.10 — 2026-09-27

- Thảo luận và Chốt có ô bật/tắt yêu cầu riêng, cùng nút Sửa để tùy chỉnh hậu tố.
- Lưu lựa chọn và nội dung cho lần mở sau; Hủy giữ mẫu cũ, Mẫu mặc định khôi phục trong ô sửa.
- Giữ nội dung trao đổi và người được giao việc; không tự chèn lặp hậu tố, không thêm khi tắt.


## 1.0.9 — 2026-09-25

- Sửa hook/join mất kết nối khi cùng phiên Claude chuyển cwd từ dự án đã ghép sang linked worktree của cùng repository.
- Chỉ giữ liên kết đã có của đúng agent và session, với đúng một dự án đang mở và cùng Git common directory. Không tự ghép phiên mới hoặc repository khác; dự án mở riêng tại cwd được ưu tiên.
- Không gộp lịch sử, không đổi cách chuẩn hóa dự án chung, không chạy Git hay thêm thư viện lúc sử dụng. Giữ nhật ký chẩn đoán của 1.0.8.

## 1.0.8 — 2026-09-25 — chẩn đoán

- Ghi vòng đời hook trong `~/.traodoi/hook-diagnostics.jsonl`: bắt đầu trước khi đọc stdin, event/phiên, khóa bận/đã lấy, chờ, lý do thoát và loại/vị trí ngoại lệ.
- Ghi mất heartbeat hoặc đổi phiên; không lưu nội dung prompt/trao đổi, không thay cơ chế đánh thức. Log xoay ở khoảng 2 MiB và giữ một bản trước; lỗi ghi log không cản hook.
- Bản 1.0.7 vẫn có báo cáo mất listener trong Claude Desktop. Bản này phục vụ kiểm chứng bằng phiên thật, chưa tuyên bố đã sửa nguyên nhân.
- Bộ cài không giết hook; thông báo cài thành công hiện có đã yêu cầu mở lại các phiên Claude.

## 1.0.7 — 2026-09-25

- Claude nhận tin đến giữa lượt ngay khi kết thúc lượt do hook đánh thức; không cần đợi tin tiếp theo.
- Lưu mốc đánh thức theo dự án, phiên và công việc; không gọi lặp vì cùng tin chưa join/ACK.
- Giữ cách SessionStart bỏ qua lịch sử, đánh thức review, luồng Codex và khóa phiên. Không thay cấu hình Claude hay bảo mật Windows.

## 1.0.6 — 2026-09-25

- THẢO LUẬN gửi tiền tố riêng dòng, nguyên văn trao đổi và nguyên khối YÊU CẦU của chủ dự án.
- Khối yêu cầu xuất hiện đúng một lần, kể cả khi gửi lại mẫu đã có; giữ nội dung riêng có cùng nhãn và cách GỬI thường.
- Bao gồm bản vá chẩn đoán bộ cài: phân biệt thành phần bị chặn/không khởi chạy với ứng dụng còn mở; không thay bảo mật Windows.
- Bản chính thức không giới hạn giờ, giữ dữ liệu và cấu hình. Chỉ lưu và phân phối private.

## 1.0.5 — 2026-09-16

- Khi cửa sổ dự án đang mở, chào Claude/Codex trước hoặc gửi tin đầu tiên trong app trước đều kết nối được.
- Nhớ phiên khi chưa có công việc, hiển thị “ĐÃ NHỚ, CHỜ VIỆC”; Claude chờ tin đầu tiên và qua khoảng trống khi chuyển việc.
- Phiên cũ, khác dự án hoặc tự động không chiếm quyền nghe; kiểm lại quyền trước khi đánh thức.
- Bao gồm bản vá lịch sử/review của 1.0.4; bản chính thức không giới hạn giờ. [Bằng chứng](docs/releases/1.0.5.md).

## 1.0.4 — ứng viên, chưa công bố

- Nếu tạo hoặc mở lại việc thay thế thất bại, giữ nguyên lịch sử và quyền review trước thao tác.
- Khóa thao tác theo dự án và việc để không làm mất báo cáo gửi đến đồng thời, không tạo hai việc đang mở do chạy cùng lúc.
- Giữ bản nháp và hiện lỗi khi đầu ra bị lỗi mã hóa/đóng luồng. Không thay quy tắc hủy review khi người dùng đóng việc thật.
- Không có giới hạn thời gian dùng. Bộ cài và bằng chứng nghiệm thu tách khỏi bản 1.0.3 đã phát hành.

## 1.0.3 — 2026-09-16

- Tên hiển thị **ClaudeGPT - MÃI LÀ ANH EM**, thông tin NDT và liên hệ hỗ trợ.
- Hướng dẫn trong ứng dụng; Giới thiệu giữ số phiên bản, mã build và sao chép thông tin hỗ trợ.
- Tên file, đường dẫn dữ liệu và giao thức TraoDoi giữ nguyên. Shortcut cũ chỉ được thay sau khi xác minh đúng target/home và có backup.
- Kèm hướng dẫn cài/sử dụng và thông tin thư viện. Không mang cơ chế dùng thử, mã máy, khóa kích hoạt hay thư viện crypto từ nhánh thử nghiệm.
- Đã cài qua Setup, giữ nguyên bảy file lịch sử, liên kết phiên và cấu hình agent. Xem [bằng chứng và giới hạn nghiệm thu](docs/releases/1.0.3.md).

## 1.0.2 — 2026-09-13

- Sửa đường nhận ký tự Unicode ở ô chat Windows khi Tk đọc nhầm ký tự Latin-1 như byte CP1258.
- Giữ nguyên refresh, Enter/Shift+Enter, khóa chat và protocol; không sửa lịch sử hoặc chuẩn hóa văn bản.
- Chủ máy xác nhận gõ tiếng Việt đúng trên EXE; đã cài qua Setup và đưa 1.0.2 thành bộ cài hiện hành. Lịch sử và liên kết phiên giữ nguyên. Xem [bằng chứng và phạm vi nghiệm thu](docs/diagnostics/2026-09-13-vietnamese-input.md).

## 1.0.1 — 2026-09-11

- Số phiên bản lớn trên giao diện và trong tiêu đề cửa sổ; hộp thông tin phiên bản có nút sao chép thông tin hỗ trợ.
- Một nguồn số phiên bản dùng chung cho ứng dụng, manifest runtime, EXE và Setup.
- Xác nhận phiên bản trước khi cài; có thể hủy mà giữ nguyên bản đang dùng. Setup mới chặn hạ phiên bản và cho phép cài lại cùng phiên bản.
- Công cụ phát hành giữ nguyên từng bản trong kho, quản lý một bộ cài hiện hành và từ chối đổi nội dung dưới cùng số phiên bản.
- Chờ có giới hạn khi shortcut Desktop bị khóa tạm thời; giữ shortcut cũ và hướng dẫn xử lý nếu vẫn bị khóa.

## Các bản trước 1.0.1

Những bộ cài trước đây cùng mang số 1.0.0 nhưng có mã build khác nhau. Chúng được giữ riêng trong kho legacy để phục hồi, không được đổi nhãn thành 1.0.1. Cơ chế chặn hạ phiên bản chỉ có trong các bộ cài được tạo từ 1.0.1 trở đi.
