# Hồ sơ lỗi mất đánh thức Claude ở phiên nhiều thư mục / trôi cwd (2026-11-29)

## 1. Triệu chứng quan sát thực tế trên dự án Javis

Trong phiên thảo luận 3 bên sáng `2026-11-29` (`09:22:28`–`09:51:59` +07:00) tại thread `remote-331bdac596c981646a52f18b` (dự án `C:\Users\Admin\Desktop\CODE\JAVIS-OS-HANDOFF-20261127`), Codex, Antigravity và chủ dự án trao đổi hơn 20 lượt, nhưng **Claude (`session_id = 47b3f140-42a5-4fb1-aa86-bcb1e66652f5`) không hề nhận wake hay tham gia thảo luận** cho tới khi chủ phải nhắc thủ công ở lượt `#76` (`09:31:25`) và `#96` (`09:51:24`).

App TraoDoi hiển thị cảnh báo:
`CLAUDE CÒN TIN CẦN PHẢN BIỆN HOẶC ACK (2 tin, chờ 84s).` cùng trạng thái `KHÔNG PHẢN HỒI · LISTENER ĐÃ GHI KHÔNG CÒN`.

---

## 2. Bằng chứng đối chiếu trực tiếp (`~/.traodoi`)

1. **App & Binding sống đúng dự án**:
   - `apps/9a3112d2...json`: `project = c:\users\admin\desktop\code\javis-os-handoff-20261127`, `channel = remote-331bdac596c981646a52f18b`, `pid = 14508`, `heartbeat_at` cập nhật mỗi 8s, `claude_session = 47b3f140-42a5-4fb1-aa86-bcb1e66652f5`.
2. **Claude Desktop mở/resume phiên ở chế độ workspace nhiều thư mục**:
   - Command line của `claude.exe` (`PID 18756`) mang cả 2 cờ `--add-dir`:
     - `--add-dir=C:\Users\Admin\Desktop\CODE\JAVIS-OS`
     - `--add-dir=C:\Users\Admin\Desktop\CODE\JAVIS-OS-HANDOFF-20261127`
   - Dòng đầu transcript `C:\Users\Admin\.claude\projects\C--Users-Admin-Desktop-CODE-JAVIS-OS\47b3f140-42a5-4fb1-aa86-bcb1e66652f5.jsonl` ghi `cwd = C:\Users\Admin\Desktop\CODE\JAVIS-OS-HANDOFF-20261127`, nhưng toàn bộ payload hook ngày `2026-11-29` (sau `--resume` lúc `09:23:44`) lại gửi **`cwd = C:\Users\Admin\Desktop\CODE\JAVIS-OS`**.
   - Cả hai thư mục đều là thư mục **không có `.git`**.
3. **Nhật ký `hook-diagnostics.jsonl` sáng `2026-11-29` cho `47b3f140`**:
   - `02:23:47Z` (`09:23:47+07`): `SessionStart` (`source="resume"`) chạy trên `cwd = JAVIS-OS` -> trả `has_unread: false`.
   - `02:24:00Z` / `02:47:01Z` / `02:49:00Z`: `PreToolUse` / `UserPromptSubmit` -> thoát ngay với `reason="prompt_no_channel"`.
   - `02:32:19Z` / `02:33:24Z` / `02:51:59Z`: `Stop` hook chạy trên `cwd = JAVIS-OS` -> `unbound (reason="app_missing", app_pid=null)` trong `48–102ms`, **không vào vòng chờ `--listen`** (`claude_listeners/...json` còn nguyên `phase="exit"` từ `2026-11-28 19:23:29`).

---

## 3. Nguyên nhân gốc

`traodoi_bridge.session_project(...)` chỉ hỗ trợ mở rộng phạm vi `cwd` sang dự án đang mở trong 2 trường hợp:
- Thư mục có chung Git repository (`_git_common_dir`), hoặc
- Thư mục con lồng bên trong thư mục cha non-Git (`_non_git_session_project`).

Khi Claude Desktop mở nhiều thư mục ngang hàng (`--add-dir`) mà `cwd` của Claude nằm ở thư mục anh em (`JAVIS-OS` thay vì `JAVIS-OS-HANDOFF-20261127`), hoặc khi Claude dùng `Bash` `cd` sang thư mục ngoài mà không trả `cwd` về dự án cũ, mọi hook (`SessionStart`, `UserPromptSubmit`/deferred `PreToolUse`, `Stop`, `_launch_due_line`) chỉ nhìn thấy thư mục không có app (`JAVIS-OS`) nên kết luận `app_missing` và im lặng hoàn toàn.

---

## 4. Cách sửa (`traodoi_bridge.py`, `traodoi_prompt.py`, `traodoi.py`)

Bổ sung hàm `resolve_claude_hook_project(paths, payload, session, ...)` và mở rộng `session_project(..., extra_roots=())`:
1. **Fast-path không tốn chi phí I/O mới** nếu `session_project` thông thường đã tìm thấy dự án đích, hoặc `cwd` đang có app sống (`_app_live`), hoặc phiên đang không có khả năng thuộc về bất kỳ dự án đã kết nối/đang mở nào.
2. **Thu thập thêm gốc thư mục đã xác minh (`_claude_hook_extra_roots`)** theo 2 nguồn:
   - **Transcript head (`_claude_transcript_initial_cwd`)**: đọc giới hạn tối đa 256 KB / 40 dòng đầu của `payload["transcript_path"]` để lấy `cwd` gốc của đúng `sessionId` (khắc phục cả trường hợp `cd` bằng Bash không dùng `--add-dir`).
   - **Cây tiến trình cha (`_claude_parent_add_dirs`, `_read_process_argv_and_ppid`)**: đi ngược tối đa 2 bậc (`claude` trực tiếp hoặc qua 1 shell wrapper `cmd`/`bash`/`sh`/`pwsh`) bằng API hệ điều hành (`NtQueryInformationProcess` + `CommandLineToArgvW` trên Windows `0.2ms`, `MacBackend.raw_command`/`proc_pidinfo` trên macOS, `/proc/<pid>` trên Linux) — **không spawn subprocess** — để lấy các `--add-dir` của đúng phiên `--resume` (từ chối nếu `--resume` khác `session`).
3. **Giữ nguyên toàn bộ hàng rào cách ly (`_resolve_from_extra_roots`)**:
   - Chỉ nhận khi có **duy nhất 1** dự án đủ điều kiện (`len(candidates) == 1`); từ chối (fail-closed) nếu 0 hoặc $\ge 2$ dự án sống gây mơ hồ.
   - `cwd` đang mở app sống luôn thắng mọi thư mục trong `--add-dir`.
   - `cwd` đã là một dự án từng biết (`bindings` / `apps` / `autonomy`) nhưng đang offline **không** được mượn quyền bind (`for_bind=True`), trong khi `Stop` của session đang sở hữu một dự án sống khác trong `--add-dir` vẫn đánh thức đúng dự án sở hữu đó.
   - Gắn `resolve_claude_hook_project` vào đủ cả 4 đường: `prompt_handover` (`traodoi_prompt.py`), `SessionStart` (kèm kiểm tra `_is_scheduled_session` cho cả `resolved`), `PreToolUse` / `UserPromptSubmit` / `Stop` (`cmd_hook`), và `_launch_due_line` (`traodoi.py`).
