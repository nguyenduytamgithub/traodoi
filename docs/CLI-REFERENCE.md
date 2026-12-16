# Tham chiếu CLI & Metadata giao thức TraoDoi (`v4.3.1`)

Tài liệu này liệt kê đầy đủ **mọi lệnh CLI**, tham số chính và **các dòng metadata giao thức (`TRAODOI_*`)** được trích xuất trực tiếp từ mã nguồn `traodoi.py` (`v4.3.1`).

---

## 1. Cách gọi CLI theo nền tảng

| Môi trường | Cách gọi chuẩn |
|---|---|
| **Chạy từ mã nguồn (macOS / Linux)** | `python3 traodoi.py --home "$HOME/.traodoi" <lệnh> [tham số]` |
| **Bản cài macOS** | `"/Library/Frameworks/Python.framework/Versions/3.14/bin/python3" "$HOME/Library/Application Support/TraoDoi/app/traodoi.py" --home "$HOME/.traodoi" <lệnh>` |
| **Chạy từ mã nguồn (Windows)** | `python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" <lệnh> [tham số]` |
| **Bản EXE Windows** | `"$env:LOCALAPPDATA\TraoDoi\app\TraoDoi.exe" --home "$env:USERPROFILE\.traodoi" <lệnh> [tham số]` |

- **Tham số toàn cục:** `--home <path>` (hoặc biến môi trường `TRAODOI_HOME`; mặc định `~/.traodoi`).
- **Quy tắc luồng xuất trên Windows EXE:** Nội dung giao thức của `TraoDoi.exe` có thể xuất trên **stderr** — **luôn giữ cả stdout và stderr** (không dùng `2>/dev/null` hay `2>$null`).
- **Quy tắc lệnh sinh sẵn:** Các lệnh do `join`/`read`/`next`/`compose` sinh ra (`TRAODOI_POST_COMMAND`, `TRAODOI_REPORT_COMMAND`, v.v.) phải được agent chạy **nguyên văn đúng 1 lần**, không sửa đường dẫn, không sửa `--reply-through` / `--cycle` / `--decision-index`, không nhúng nội dung bài vào cú pháp shell.

---

## 2. Nhóm lệnh hội thoại & thẩm quyền cốt lõi

| Lệnh | Đối tượng dùng | Tham số chính | Tác dụng |
|---|---|---|---|
| `view` | Chủ dự án | `--project <path>`, `--interval <sec>` | Mở cửa sổ Desktop Tkinter cho một dự án (mở lại dự án đang chạy sẽ đưa cửa sổ hiện có lên trước) |
| `new` | Chủ dự án *(GUI)* | `--title`, `--from`, `--project`, `--id`, `--decider`, `--debate`, `--discussion`, `--participants`, `--blind-mode {off,peer_blind}`, `--text/--file` | Tạo việc mới (CLI bị khóa bảo vệ trên kênh thật; tạo từ nút **Việc mới** trên GUI/Telegram) |
| `list` | Chủ / Agent | `--project <path>`, `--open` | Liệt kê danh sách công việc của dự án |
| `show` | Chủ / Agent | `<thread>` | Xem toàn bộ lịch sử một công việc (chỉ-đọc, không đánh dấu đã đọc, không cấp quyền) |
| `read` | Agent / Chủ | `--project`, `--for <actor>`, `--session <id>`, `--peek` | Đọc tin chưa đọc; với agent chỉ tiến cursor khi `--session` khớp phiên đang sở hữu (thiếu/sai tự chuyển sang `--peek`) |
| `join` | Agent | `--as {claude,codex,antigravity}`, `--project`, `--session`, `[--bind \| --auto-bind]` | Lệnh đọc chuẩn của phiên app: kết nối (`--bind` chủ động / `--auto-bind` im lặng khi không có app), đọc tin chưa đọc, nhận lệnh POST/ACK/REPORT/REVIEW |
| `post` | Agent / Chủ | `<thread>`, `--from <actor>`, `--reply-through <N>`, `--session <id>`, `--agree`, `--discussion`, `--participants`, `--blind-mode`, `--text/--file` | Đăng phản hồi, phản biện hoặc đồng thuận (`--agree` yêu cầu đủ 5 mục cấu trúc) theo snapshot đã khóa |
| `ack` | Agent | `<thread>`, `--from <agent>`, `--reply-through <N>`, `--session <id>` | Xác nhận đã đọc không đăng tin (chỉ hợp lệ khi không nợ phản hồi chủ dự án) |
| `compose` | Agent | `--as <agent>`, `--project`, `--session` | Xin 1 lượt gửi chủ động có snapshot khi có bằng chứng mới lúc cuộc trao đổi đang im |
| `decide` | Chủ dự án | `<thread>`, `--by user`, `--assignee <agent\|pair\|all\|none>`, `--participants`, `--review-until-done`, `--review-contract evidence_v1`, `--blind-mode {off,peer_blind,strict_blind}`, `--blind-auto-fresh-cycle <N>`, `--max-auto-cycles <1..20>`, `--convergence-gate`, `--text/--file` | Ghi **CHỐT** chính thức và chọn người thực hiện; không tự đóng việc |
| `report` | Agent | `<thread>`, `--from <agent>`, `--decision-index <N>`, `--status {done,needs_user}`, `--review`, `--verdict {pass,changes_requested,needs_user}`, `--cycle <N>`, `--submission-file <json>`, `--check`, `--text/--file` | Nộp báo cáo thực hiện hoặc review một chiều theo CHỐT/vòng đã đóng băng (`--check` kiểm tra đầu vào không lưu) |
| `close` | Chủ dự án | `<thread>`, `--by user` | Đóng công việc, khóa chat và hủy vòng review đang mở |
| `reopen` | Chủ dự án | `<thread>`, `--by user` | Mở lại việc đã đóng nếu dự án chưa có việc hoạt động (không hồi sinh quyền cũ) |
| `allow` | Chủ dự án | `<thread>`, `--by user`, `[--off]` | Bật/tắt quyền phản biện giữa các agent (`--off` dừng ngay) |
| `autonomy` | Chủ dự án | `--project`, `--by user`, `--on \| --off` | Bật/tắt quyền **`TỰ THẢO LUẬN`** chỉ-đọc bền theo dự án |
| `config` | Chủ dự án | `--decider <actor>` | Xem hoặc đặt người chốt mặc định |
| `watch` | Agent (Monitor) | `--project`, `--for <actor>`, `--interval <sec>`, `--once` | Chặn chờ theo chu kỳ và in khi có tin mới |
| `next` | Agent | `--project`, `--for <actor>`, `--session`, `--interval`, `--timeout`, `--quiet` | Chặn chờ tới khi có việc rồi in ra và thoát |
| `migrate` | Chủ dự án | `--project` | Gắn trường dự án tường minh cho các thread legacy đời cũ |
| `extend` | *(Tương thích cũ)* | `<thread>`, `--by`, `--rounds` | Giữ tương thích lệnh cũ; trao đổi hiện không còn giới hạn lượt |

---

## 3. Nhóm lệnh Rà mù, Rà độc lập nhiều đợt & Phanh chống xoáy (`v4.0 – v4.2`)

| Lệnh | Đối tượng dùng | Tham số chính | Tác dụng |
|---|---|---|---|
| `audit-read` | Phiên rà độc lập | `<thread>`, `--as <agent>`, `--project`, `--scope {review,discussion}`, `--session`, `--task-key` | Đọc gói rà độc lập gắn đúng phiên phụ và `task-key` |
| `audit-discussion` | Phiên rà độc lập | `<thread>`, `--as`, `--project`, `--session`, `--task-key`, `--operation {findings,proposal,confirm}`, `--choice`, `--file`, `--submission-file`, `--candidate-file`, `--check` | Nộp nhận xét độc lập, ứng viên đề xuất hoặc xác nhận cho Thảo luận nhiều đợt |
| `audit-review-confirm` | Phiên rà độc lập | `<thread>`, `--as`, `--project`, `--session`, `--task-key`, `--verdict {pass,changes_requested,needs_user}`, `--file`, `--check` | Nộp kết luận đối chiếu cuối sau pha `comparing` khi mở niêm phong rà mù CHỐT nhiều đợt |
| `blind-reveal-early` | Chủ dự án | `<thread>`, `--by user`, `[--scope {discussion,review}]`, `[--blind-id <id>]` | Chủ dự án chủ động mở niêm phong sớm một đợt rà mù đang thu |
| `review-extend` | Chủ dự án | `<thread>`, `--by user`, `--add-cycles <1..10> \| --accept \| --clear-churn` | Điều khiển 3 phanh chống xoáy: gia hạn thêm vòng review (`+2`…`+10`), chấp nhận dừng hẳn, hoặc tiếp tục sau cảnh báo `CHURN_WARNING` |
| `desktop-claim` / `desktop-finish` | Phiên cha / con | `--as <agent>`, `--project`, `--session`, `--request-id`, `--attempt-id` | Nhận lời mời mở phiên Desktop và ghi nhận kết quả hoàn tất |

---

## 4. Nhóm lệnh Khóa phiên nhận tin (`session-lock`, `v4.3.0+`)

Tất cả thao tác thay đổi trạng thái khóa phiên bắt buộc có `--by user` (chỉ dành cho chủ dự án).

```sh
# Xem trạng thái khóa phiên của dự án (có thể thêm --json)
traodoi session-lock status --project "<project-path>" [--json]

# Liệt kê các phiên hợp lệ được phát hiện chỉ-đọc từ Claude / Codex / Antigravity
traodoi session-lock list --project "<project-path>" [--agent claude|codex|antigravity|all] [--include-archived] [--limit 20] [--json]

# Khóa phiên đang nối (bỏ --session) hoặc gán & khóa đích danh một phiên
traodoi session-lock lock --project "<project-path>" --agent claude|codex|antigravity|all [--session <id>] [--label "<nhãn>"] --by user

# Mở khóa để quay về cơ chế tự nhận phiên mặc định
traodoi session-lock unlock --project "<project-path>" --agent claude|codex|antigravity|all --by user

# Bật chế độ Bắt phiên bằng 1 câu chat (Capture-then-Lock, mặc định 90 giây, giới hạn 15..300s)
traodoi session-lock capture --project "<project-path>" --agent claude|codex|antigravity [--timeout 90] --by user

# Hủy chế độ bắt phiên đang chờ
traodoi session-lock cancel-capture --project "<project-path>" [--agent claude|codex|antigravity|all] --by user

# Sao lưu tệp khóa bị hỏng và đặt lại sạch (fail-closed recovery)
traodoi session-lock reset-corrupt --project "<project-path>" --by user
```

---

## 5. Nhóm lệnh tích hợp Google Antigravity (`v4.1.0+`)

| Lệnh | Tham số chính | Tác dụng |
|---|---|---|
| `agy-permissions` | `--project <path>`, `[--full-loop]`, `[--full-access]` | In cấu trúc JSON `agent_permissions` ở chế độ chỉ-đọc để chủ duyệt trước khi áp |
| `agy-readiness` | `--project <path>`, `[--claude-settings]`, `[--config-dir]`, `[--full-loop]`, `[--full-access]` | Kiểm tra sẵn sàng toàn diện (runtime, plugin, sidecar, quyền, xung đột hook) ở chế độ chỉ-đọc |
| `agy-plugin` | `--scope {project,global}`, `--project`, `--enable-project`, `--disable-project`, `--enable-sidecar`, `--full-loop`, `--full-access`, `--wait-timeout`, `--rollback <manifest.json>`, `--remove-sidecar <sidecar_id>` | Cài đặt, bật/tắt dự án, khôi phục theo manifest backup hoặc gỡ standalone Sidecar thuộc quyền sở hữu |
| `agy-hook` | *(gọi bởi Antigravity)* | Hook `SessionStart` / `PreInvocation` (gắn phiên, cô lập Rà mù, tôn trọng Khóa phiên) |
| `agy-sidecar` | `--project`, `--interval`, `--once` | Sidecar vận chuyển wake/launch qua `agentapi`; tự thoát sạch khi `runtime-manifest.json` nâng cấp |
| `agy-listen` | `--project`, `--session`, `--timeout`, `--interval` | Bộ lắng nghe đánh thức dự phòng cho Antigravity |

---

## 6. Nhóm lệnh đồng bộ đa máy (`sync`, TraoDoi Sync R44)

Tham số chung trước lệnh con `sync`: `[--hub-root <local-test-dir>] [--machine <id>] [--ssh-target <user@host>] [--ssh-key <path>]`.

| Lệnh con | Tham số chính | Tác dụng |
|---|---|---|
| `sync config` | `--machine`, `--ssh-target`, `--ssh-key`, `--ssh-known-hosts`, `--workspace-root`, `--rclone-executable`, `--rclone-config`, `--rclone-remote` | Lưu cấu hình máy đồng bộ cục bộ (`machine_projects.json`) |
| `sync ping` | *(không)* | Kiểm tra kết nối tới VPS Hub và phiên bản giao thức hỗ trợ (`protocol_version=2`) |
| `sync list` | *(không)* | Liệt kê danh mục dự án trên Hub kèm `active_host`, revision và trạng thái cục bộ |
| `sync init` | `--project-id`, `--path`, `--name`, `--kind {git,docs}`, `--branch`, `--approved-origin`, `--approved-hook`, `--protected-production`, `--drive-folder-id` | Đăng ký dự án mới ở revision 0 (hỗ trợ kho lưu ngoài Drive khi có `--drive-folder-id`) |
| `sync scope` | `--project-id`, `--file <scope.json>` | Lưu danh sách tệp tài liệu được duyệt đồng bộ trên máy này |
| `sync scan-allowlist` | `--project-id`, `--file <allowlist.json>` | Lưu danh sách miễn trừ quét lịch sử Git theo dấu vết blob |
| `sync toggle` | `--project-id`, `on \| off` | Bật/tắt đồng bộ cho một dự án |
| `sync send` | `--project-id`, `--summary`, `--include-untracked ...`, `--no-untracked`, `--threads ...`, `--allow-binary` | Quét bí mật/PII, đóng gói và gửi bàn giao lên Hub (và Drive nếu `external_blob`) |
| `sync receive` | `--project-id`, `--target-dir`, `--workspace-root` | Nhận tiếp nối dự án từ Hub về máy này và chuyển quyền `active_host` |
| `sync recover` | `--project-id` | Đọc nhật ký/biên nhận cục bộ và phục hồi đúng mốc giao dịch bị ngắt giữa chừng |
| `sync history` | `--project-id` | Đọc kho lịch sử bàn giao chỉ-đọc (`~/.traodoi/synced_history/<project_id>/`) |

**Thiết lập Hub VPS (`traodoi_hub_ctl.py`):** chạy không cần daemon hay `sudo` qua SSH forced-command trong `~/.ssh/authorized_keys` trên VPS:
```text
command="/usr/bin/python3 /home/<user>/traodoi-hub/traodoi_hub_ctl.py --machine <machine_id>",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 <public-key>
```

---

## 7. Nhóm lệnh nội bộ Hook & Telegram

| Lệnh | Tác dụng |
|---|---|
| `hook [--listen] [--timeout <sec>]` | Entrypoint cho hook Claude Code (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `Stop`) |
| `resume-listen --project ... --session ... --nonce ... --parent-pid ...` | Worker lắng nghe tin chờ có thời hạn khi mở lại phiên Claude trên macOS |
| `telegram-worker` | Tiến trình worker kênh Telegram tùy chọn gắn với cửa sổ dự án đang mở |

---

## 8. Bảng tra cứu Metadata giao thức (`TRAODOI_*`)

Chỉ các dòng metadata do chính TraoDoi phát ở **cột 0** (ngoài phần thân tin nhắn có tiền tố `| `) trong lượt đọc có tiêu thụ mới mang hiệu lực giao thức:

| Metadata / Tín hiệu | Ý nghĩa & Phạm vi hiệu lực |
|---|---|
| `TRAODOI_CONNECTION` | Xác nhận phiên đã gắn thành công làm phiên nhận tin chính của dự án |
| `TRAODOI_DISCUSSION=<thread>:<index>` + `TRAODOI_DISCUSSION_SCOPE=read_only` | Giao nhiệm vụ điều tra chỉ-đọc & phản biện có bằng chứng trong phạm vi yêu cầu Thảo luận |
| `TRAODOI_DECISION=<thread>:<index>` | Cấp quyền thực thi chính thức từ **CHỐT** mới của chủ dự án giao cho đúng agent |
| `TRAODOI_REWORK=<thread>:<decision>:<cycle>` | Cấp quyền sửa lại hẹp trong phạm vi CHỐT gốc sau khi reviewer trả `changes_requested` |
| `TRAODOI_TASK=<thread>:<decision>:<cycle>:<role>` & `TRAODOI_CYCLE` | Mô tả nhiệm vụ/vòng đang nợ (chỉ mô tả, không tự cấp quyền sửa) |
| `TRAODOI_REPLY_FILE`, `TRAODOI_POST_COMMAND`, `TRAODOI_CONSENSUS_COMMAND`, `TRAODOI_ACK_COMMAND` | Đường dẫn tệp nháp UTF-8 và lệnh gửi/đồng thuận/ACK đóng băng theo snapshot |
| `TRAODOI_REPORT_*`, `TRAODOI_REVIEW_*`, `*_SUBMISSION_FILE`, `*_CHECK_COMMAND` | Cặp tệp/lệnh nộp báo cáo thực hiện, review (`pass`/`changes_requested`/`needs_user`) và kiểm trước đầu vào `evidence_v1` |
| `TRAODOI_POST_SAVED` / `TRAODOI_POST_STATE` | Biên nhận xác nhận bài đã lưu (khi exit `0`) và ảnh chụp quan sát trạng thái sau ghi |
| `TRAODOI_REPORT_SAVED` / `TRAODOI_REPORT_CHECKED` | Biên nhận xác nhận báo cáo đã lưu / đã qua bước `--check` (`saved=false`) |
| `TRAODOI_DESKTOP_LAUNCH_DUE=YES` | Nhắc phiên cha có lời mời mở phiên mới/phiên rà còn hạn và chưa được claim |
| `TRAODOI_AUDIT_STATUS` / `TRAODOI_AUDIT_WARNING` | Trạng thái tiến độ rà độc lập Mức 2/3/N và cảnh báo đồng thuận sớm khi đợt rà chưa đạt |
| `[TRAODOI_WAKE]` | Tín hiệu đánh thức ngắn gửi tới Claude / Codex / Antigravity khi có tin hoặc nhiệm vụ chưa đọc |
| `[TRAODOI_REARM]` | Lượt kỹ thuật ngắn tự gia hạn listener `Stop` của Claude khi hết cửa sổ ~9 giờ |
