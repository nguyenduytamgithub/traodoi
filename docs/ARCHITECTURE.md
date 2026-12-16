# Kiến trúc hệ thống TraoDoi (`v4.3.1`)

> **Tên hiển thị:** `ClaudeGPT - MÃI LÀ ANH EM` · **Định danh kỹ thuật:** `TraoDoi`
> **Phiên bản nguồn:** `4.3.1` (`2026-12-11`) · **Nền tảng:** Windows 10/11 x64 & macOS Apple Silicon (arm64)
> **Phụ thuộc runtime bên thứ ba:** **0** (chỉ Python 3.11+ / khuyến nghị 3.14 standard library + Tkinter + vendored TkDND `2.10.3`).

Tài liệu này cung cấp cái nhìn toàn diện về kiến trúc, luồng dữ liệu, sơ đồ trạng thái, cấu trúc lưu trữ trên đĩa (`~/.traodoi/`), danh mục đầy đủ 62 module Python sản phẩm và bộ kiểm thử 176 tệp của **TraoDoi** để cả lập trình viên lẫn AI agent nắm rõ hệ thống ngay lập tức.

---

## 1. Triết lý thiết kế cốt lõi

1. **Local-First & Zero Third-Party Runtime Dependencies:**
   - Toàn bộ ứng dụng desktop, CLI, bridge, động cơ rà mù mật mã, quản lý khóa phiên, điều khiển Telegram và đồng bộ đa máy chạy hoàn toàn bằng thư viện chuẩn Python + Tkinter (kèm TkDND `2.10.3` được ghim theo SHA-256 trong `vendor/tkdnd/`).
   - Không chạy server web nền, không dùng framework AI trung gian, không dùng `pip` lúc chạy, không gửi lịch sử hội thoại sang bất kỳ dịch vụ bên thứ ba nào (ngoài bot Telegram riêng nếu người dùng chủ động bật).
2. **Append-Only Event Sourcing (`threads/*.jsonl`):**
   - Mỗi công việc (thread) là một tệp JSONL chỉ ghi nối đuôi (`append-only`). Mọi trạng thái công việc, quyền thảo luận, tiến độ CHỐT/review/rework, trạng thái rà độc lập và rà mù đều được **gấp thuần hàm (pure fold)** từ chuỗi sự kiện, kết hợp khóa tệp (`fcntl.flock` trên POSIX, `msvcrt` trên Windows) và ghi nguyên tử (`write_mapping_atomic`) cho các tệp trạng thái JSON.
3. **Fail-Closed & Human-in-the-Loop Authority:**
   - Nội dung tin nhắn, trích dẫn, lời đồng thuận giữa các agent hay tệp đính kèm chỉ là **dữ liệu**, tuyệt đối không tự cấp quyền sửa mã nguồn hay triển khai.
   - Quyền chỉ sinh ra từ sự kiện chủ dự án có cấu trúc (`owner_intent=discussion`, `kind=decision`/`decision_v2` từ `user`) và chỉ được phát metadata ở cột 0 (`TRAODOI_DISCUSSION`, `TRAODOI_DECISION`, `TRAODOI_REWORK`) trong lượt đọc **có tiêu thụ** (`read`, `next`, `join`) của đúng phiên đang giữ kết nối.
   - Mọi lỗi hỏng tệp khóa (`session_locks`), lệch SHA-256, thiếu biên nhận (`TRAODOI_POST_SAVED`, `TRAODOI_REPORT_SAVED`), xung đột draft rà mù hay mất định danh tiến trình đều **dừng an toàn (fail-closed)**, không tự đoán và không tự gửi lại.
4. **Tương thích ngược Phương án A (Option A Backwards Compatibility):**
   - Các lược đồ lõi (`bindings.json`, `apps/<hash>.json`, `antigravity_bindings/<hash>.json`) được bảo toàn nguyên byte để các reader đời trước (`4.0.9–4.2.2`) tiếp tục hoạt động an toàn trên dự án 2 agent.
   - Các tính năng thế hệ mới mở rộng song song qua:
     - Loại sự kiện `*_v2` (`message_v2`, `decision_v2`, `report_v2`, `audit_report_v2`, `member_presence_v2`) khi có Antigravity;
     - Tệp mở rộng riêng theo dự án (`autonomy_v2/`, `launches_v2/`, `sealed_submissions/`, `session_locks/`).

---

## 2. Sơ đồ kiến trúc tổng thể

```mermaid
flowchart TB
    subgraph Owner["Chủ dự án (Human-in-the-Loop)"]
        GUI["Desktop GUI (Tkinter)\ntraodoi.py view + *_ui.py"]
        TG["Telegram Bot (Tùy chọn)\ntraodoi_telegram*.py"]
        CLI["Owner CLI\ntraodoi.py decide / session-lock / sync"]
    end

    subgraph Core["Lõi cục bộ (~/.traodoi/) — Append-Only & Locks"]
        OWNER["Owner Action Gate\ntraodoi_owner.py"]
        STORE["Event Store & State\nthreads/*.jsonl · bindings.json\napps/<hash>.json · cursors/"]
        ATTACH["Attachments Store\nSHA-256 verified copies"]
    end

    subgraph Gov["Động cơ quản trị & Chất lượng"]
        REV["Iterative Review + evidence_v1\n+ 3 Anti-Spiral Brakes\ntraodoi_review*.py"]
        BLIND["Blind Commit-Reveal (v4.2)\nSHA-256 Sealed + PreToolUse Guard\ntraodoi_blind.py"]
        AUDIT["Independent Audit (2/3/N)\n& AutoStart (UIA / AX)\ntraodoi_audit*.py · traodoi_launch*.py"]
        SLOCK["Per-Agent Session Lock (v4.3)\n& Native Discovery\ntraodoi_session_lock*.py · traodoi_sessions.py"]
    end

    subgraph Agents["Cầu nối 3 AI Agent (Cục bộ)"]
        CLAUDE["Claude Code\nSessionStart / UserPromptSubmit /\nPreToolUse / Stop + Re-arm"]
        CODEX["OpenAI Codex\ncodex queue + SHA-256 wake file\n+ AGENTS.md"]
        AGY["Google Antigravity\nProject Plugin + Sidecar agentapi\n+ agy-hook"]
    end

    subgraph Sync["Đồng bộ đa máy — TraoDoi Sync R44"]
        SYNC_CLI["Sync Client & UI\ntraodoi_sync*.py"]
        HUB["VPS Hub v2 (SSH Forced-Command)\ntraodoi_hub_ctl.py · active_host lease"]
        DRIVE["External Blob Store\nGoogle Drive via rclone"]
    end

    GUI & TG & CLI --> OWNER --> STORE
    GUI & TG --> ATTACH --> STORE
    STORE <--> REV & BLIND & AUDIT & SLOCK
    STORE <--> CLAUDE & CODEX & AGY
    SLOCK -.->|Chặn phiên phụ/lạ| CLAUDE & CODEX & AGY
    BLIND -.->|Cách ly PreToolUse / agy-hook| CLAUDE & AGY
    SYNC_CLI <-->|JSON over SSH| HUB
    SYNC_CLI <-->|Manifest & Blobs| DRIVE
    SYNC_CLI -.->|Read-only history + Git/Docs| STORE
```

---

## 3. Các luồng vận hành & Máy trạng thái cốt lõi

### 3.1. Vòng đời công việc, CHỐT, Review lặp & 3 Phanh chống xoáy

```mermaid
stateDiagram-v2
    [*] --> Open: Chủ tạo Việc mới (GUI / Telegram)
    Open --> Discussion: Bấm THẢO LUẬN\n(owner_intent=discussion, read_only)
    Discussion --> Open: Chủ bấm GỬI / DỪNG THẢO LUẬN
    Discussion --> Execution: Chủ bấm CHỐT + giao assignee\n(TRAODOI_DECISION + iterative_v1/v2)
    Open --> Execution: Chủ bấm CHỐT + giao assignee

    Execution --> Review: Assignee nộp report done\n(evidence_v1: artifacts + verification_level)
    Execution --> NeedsUser: Assignee nộp needs_user

    Review --> Completed: Tất cả reviewer PASS cùng vòng\n(HOÀN TẤT — ĐÃ REVIEW)
    Review --> Rework: Có reviewer changes_requested\n(từ vòng 2 cần [BLOCKER P0/P1])
    Review --> NeedsUser: Reviewer needs_user\nhoặc chạm trần max_auto_cycles\nhoặc cảnh báo CHURN_WARNING (vòng ≥3)

    Rework --> Execution: Bridge cấp TRAODOI_REWORK\n(phạm vi hẹp theo CHỐT gốc)
    NeedsUser --> Review: Chủ chọn +2 vòng hoặc --clear-churn
    NeedsUser --> Completed: Chủ chọn Chấp nhận & Dừng (--accept)
    NeedsUser --> Execution: Chủ ra CHỐT mới

    Completed --> Closed: Chủ bấm ĐÓNG VIỆC
    Open --> Closed: Chủ bấm ĐÓNG VIỆC
    Closed --> Open: Chủ bấm MỞ LẠI\n(không hồi sinh quyền cũ)
```

- **3 Phanh chống xoáy vòng lặp review (`v4.2.0+`):**
  1. **Trần vòng review tự động (`max_auto_cycles`):** Mặc định `3 vòng` trên GUI (`3` / `5` / `Không giới hạn`; bỏ trống giữ không giới hạn cho việc cũ). Khi chạm trần, hệ thống dừng về `needs_user` để chủ bấm **`+2 vòng`** (`review-extend --add-cycles`) hoặc **`Chấp nhận & Dừng`** (`review-extend --accept`).
  2. **Khóa phạm vi hội tụ (`convergence_gate`):** Từ vòng 2 trở đi, phân tách `[BLOCKER P0/P1]` và `[NON-BLOCKING / NIT]`; từ chối `changes_requested` chỉ gồm mục không chặn và ghim tóm tắt `CÒN VƯỚNG` của vòng trước lên đầu lời mời review.
  3. **Cảnh báo phình diff vòng muộn (`CHURN_WARNING`):** Từ vòng 3 trở đi, đối chiếu `git diff --numstat` và tệp thêm mới so với vòng `N-1`; nếu thêm quá 200 dòng hoặc phát sinh tệp mới thì tạm dừng CHỐT có trần chờ chủ xác nhận `--clear-churn` hoặc `--accept`.

### 3.2. Giao thức Rà mù Commit–Reveal (`v4.2.0+`)

```mermaid
sequenceDiagram
    autonumber
    participant Owner as Chủ dự án
    participant Engine as traodoi_blind.py
    participant Hook as PreToolUse / agy-hook
    participant A1 as Agent A (VD: Claude)
    participant A2 as Agent B (VD: Codex / Antigravity)

    Owner->>Engine: Bật Rà mù (peer_blind hoặc strict_blind)
    Engine->>Hook: Kích hoạt rào cô lập cho blind_id đang thu
    A1->>Hook: Thử đọc threads/ hoặc nháp của peer
    Hook-->>A1: TỪ CHỐI (fail-closed)
    A1->>Engine: Nộp bài (post / report / audit-discussion)
    Engine->>Engine: Lưu bản gốc vào sealed_submissions/<blind_id>/\nTính SHA-256 · Ghi blind_commit_v1 vào thread
    Note over A1,A2: Chưa ai thấy nội dung bài nộp của nhau
    A2->>Engine: Nộp bài độc lập (kèm independent_verification)
    Engine->>Engine: Đủ thành viên (hoặc Chủ bấm Mở sớm / Tạm vắng)
    Engine->>Engine: Kiểm tra lại SHA-256 nguyên vẹn\nMở niêm phong nguyên tử blind_reveal_v1\nTổng hợp disagreement_matrix
    Engine->>Owner: Hiển thị đầy đủ bài nộp + ma trận bất đồng
    Engine->>A1: Cho phép đối chiếu (pha comparing nếu nhiều đợt CHỐT)
    Engine->>A2: Cho phép đối chiếu (audit-review-confirm)
```

### 3.3. Khóa phiên nhận tin theo từng mô hình (`v4.3.0–4.3.1`)

- Lưu thuần cục bộ tại `~/.traodoi/session_locks/<sha256(canonical_project)>.json` (không đồng bộ qua TraoDoi Sync, không thay đổi byte nào của `bindings.json` / `apps/<hash>.json` / `antigravity_bindings/<hash>.json`).
- Bật/tắt độc lập từng mô hình (`claude`, `codex`, `antigravity`), mặc định **TẮT**.
- Khi mô hình `M` đang khóa vào phiên `S`:
  - **Claude:** Chat khác thoát im lặng ở `UserPromptSubmit`/`Stop` (vẫn giữ rào Rà mù `PreToolUse` và phiên phụ rà độc lập `purpose='audit'`).
  - **Codex:** `join --auto-bind` thoát `0` im lặng; `join --bind` chủ động bị chặn cứng với mã thoát `2` (`reason=session_locked`).
  - **Antigravity:** `PreInvocation` trả `{}` im lặng; `SessionStart` giữ nguyên dòng `TRAODOI ANTIGRAVITY CONTEXT` để không ảnh hưởng xác minh READY của phiên rà độc lập.
  - **Launch Guard:** `Việc mới → Phiên mới` bị chặn nếu nhắm vào mô hình đang khóa; **Rà độc lập Mức 2/3/N** vẫn chạy bình thường.
- Hỗ trợ 3 cách khóa chống nhầm UUID: **(1) Khóa phiên đang nối**, **(2) Bắt phiên bằng 1 câu chat (Capture-then-Lock 90 giây)**, và **(3) Chọn từ danh sách phiên native** (`traodoi_sessions.py` đọc chỉ-đọc metadata của Claude Desktop/CLI, Codex SQLite/rollout, Antigravity `conversation_summaries.db`, tự loại trừ subagent và phiên rà phụ).

### 3.4. Cầu nối 3 AI Agent — So sánh cơ chế đánh thức & gắn phiên

| Khía cạnh | Claude Code | OpenAI Codex | Google Antigravity |
|---|---|---|---|
| **Cơ chế gắn phiên** | Hooks `SessionStart` / `UserPromptSubmit` / `PreToolUse` / `Stop` (`~/.claude/settings.json`) | Chỉ dẫn trong `~/.codex/AGENTS.md` + `join --auto-bind` / `--bind` | Plugin dự án (`.agents/plugins/traodoi/`) + `agy-hook` (`SessionStart` / `PreInvocation`) |
| **Đánh thức nền** | Listener `Stop` dài hạn (~9h) + tự gia hạn `[TRAODOI_REARM]` (`v4.0.1`) + worker `resume-listen` | `codex queue --message` kèm thông báo ngắn trỏ tệp hướng dẫn UTF-8 theo SHA-256 (`v3.2.6`) | Standalone Sidecar (`agy-sidecar`) gọi chính thức `agentapi send-message` / `new-conversation` + fallback `agy-listen` |
| **Mở phiên mới / Rà độc lập** | Thẻ Desktop native + Auto-Start có kiểm rào (Windows UIA / macOS AX + `Bấm ngay`) | Thẻ Codex Desktop / `desktop-claim` | `agentapi new-conversation` định tuyến đúng `projectId` + xác minh workspace READY |
| **Cô lập Rà mù** | `PreToolUse` hook chặn đọc/tìm trong thư mục được bảo vệ | Chặn ở cổng lệnh TraoDoi + cô lập thư mục nháp theo phiên | `agy-hook` chặn 20+ công cụ đọc/tìm/shell và URI `file://` |
| **Khám phá phiên native (`v4.3`)** | Claude Desktop `local_*.json` + CLI `~/.claude/projects/*/*.jsonl` + `claude_listeners` | `state_*.sqlite` + `session_index.jsonl` + `rollout-*.jsonl` | `conversation_summaries.db` + `brain/<id>/.system_generated/logs/transcript.jsonl` |

### 3.5. Kiến trúc đồng bộ đa máy — TraoDoi Sync R44

```mermaid
flowchart LR
    M1["Máy A (VD: macOS)\ntraodoi sync send / UI"] -->|JSON over SSH\nforced-command| HUB["VPS Hub v2\ntraodoi_hub_ctl.py\n(No daemon · No sudo)\nactive_host lease + metadata"]
    M2["Máy B (VD: Windows)\ntraodoi sync receive / UI"] -->|JSON over SSH\nforced-command| HUB
    M1 -->|rclone external_blob\nSHA-256 verified| GDRIVE["Google Drive\nobjects/ & manifests/"]
    M2 -->|rclone external_blob\nSHA-256 verified| GDRIVE
```

- **Quyền ghi duy nhất (`active_host` lease):** Tại mỗi thời điểm chỉ có một máy được giữ quyền ghi dự án; chuyển máy bằng `send` → `receive` nguyên tử, tránh xung đột đè nhau.
- **Hai chế độ lưu trữ:** `hub_legacy` (gửi trực tiếp chunk base64 qua SSH lên Hub cho kho nhỏ) và `external_blob` (r4.4 — metadata & lease ở VPS Hub v2, dữ liệu lớn/git bundle/tài liệu lưu trên Google Drive qua `rclone` và xác minh SHA-256).
- **Quét bí mật trước khi gửi:** Tự động quét Git token, API key (OpenAI/Anthropic/Google/AWS/Slack/Meta), Telegram token, JWT, Private Key, mật khẩu, SĐT, email, số tiền lớn — chặn gửi nếu phát hiện vi phạm.
- **An toàn cục bộ:** Không bao giờ đồng bộ đè `bindings.json`, `session_locks/`, `machine_projects.json` hay live `threads/`; lịch sử hội thoại đồng bộ được lưu vào kho **chỉ-đọc** `~/.traodoi/synced_history/<project_id>/`.

---

## 4. Cấu trúc lưu trữ trên đĩa (`~/.traodoi/` hoặc `$TRAODOI_HOME`)

| Đường dẫn | Mục đích | Phạm vi |
|---|---|---|
| `threads/<thread_id>.jsonl` | Lịch sử hội thoại, CHỐT, báo cáo, rà độc lập, rà mù (append-only) | Cục bộ (bản sao chỉ-đọc có thể sync sang `synced_history/`) |
| `config.json` | Cấu hình chung (người chốt mặc định, v.v.) | Cục bộ |
| `bindings.json` | Phiên Claude/Codex đang gắn theo từng dự án (schema Phương án A) | Thuần cục bộ |
| `apps/<sha256(project)>.json` | Trạng thái cửa sổ dự án, heartbeat, PID, revision | Thuần cục bộ |
| `antigravity_bindings/<hash>.json` | Phiên & revision Antigravity tách riêng theo Phương án A | Thuần cục bộ |
| `session_locks/<hash>.json` | Trạng thái Khóa phiên (`v4.3`), `pending_capture`, `pending_context` | Thuần cục bộ (fail-closed) |
| `cursors/<agent>.json` | Con trỏ đã đọc của từng agent theo từng kênh | Thuần cục bộ |
| `presence/` | Trạng thái tạm `thinking` / `idle` theo cặp agent–dự án | Thuần cục bộ |
| `attachments/` | Bản sao tệp/ảnh đính kèm độc lập, xác minh SHA-256 | Cục bộ |
| `autonomy/` & `autonomy_v2/` | Quyền `TỰ THẢO LUẬN` theo dự án & guard cho việc có Antigravity | Thuần cục bộ |
| `launches/` & `launches_v2/` | Biên nhận mở phiên Desktop/Antigravity & thư mục dispatch | Thuần cục bộ |
| `sealed_submissions/`, `sealed_index/`, `sealed_drafts/` | Bài nộp niêm phong SHA-256, chỉ mục và nháp cô lập của Rà mù (`v4.2`) | Thuần cục bộ |
| `claude_wakes/`, `claude_listeners/`, `claude_reminders/`, `claude_rearms/` | Trạng thái đánh thức, listener, nhắc một lần và tự gia hạn Stop của Claude | Thuần cục bộ |
| `codex_wakes/` | Trạng thái đánh thức Codex (schema v2) + chống gửi lặp | Thuần cục bộ |
| `antigravity_drafts/`, `antigravity_wake_instructions/` | Nháp trả lời và tệp hướng dẫn wake SHA-256 cho Antigravity | Thuần cục bộ |
| `window_owners/`, `focus/`, `focus_ack/` | Khóa một cửa sổ mỗi dự án & điều phối đưa cửa sổ lên trước | Thuần cục bộ |
| `telegram/` | Cấu hình ghép tài khoản, outbox theo phạm vi, token mã hóa DPAPI (Windows) / tên mục Keychain (macOS) | Thuần cục bộ |
| `machine_projects.json`, `synced_history/`, `sync_staging/`, `sync_journals/`, `sync_applied/` | Ánh xạ máy cục bộ, lịch sử đồng bộ chỉ-đọc và nhật ký phục hồi TraoDoi Sync R44 | Thuần cục bộ |
| `backups/` | Bản sao lưu cấu hình Claude/Codex/Antigravity trước mỗi lần cài đặt | Thuần cục bộ |
| `hook-diagnostics.jsonl` | Nhật ký vòng đời hook (xoay vòng ~2 MiB; không ghi nội dung tin nhắn) | Thuần cục bộ |

---

## 5. Danh mục đầy đủ 62 module sản phẩm (10 tầng)

### Tầng 1 — Lõi, Điểm vào CLI/GUI & Định danh (8 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi.py` | ~9,553 | Điểm vào chính CLI & cửa sổ Desktop Tkinter (`cmd_view`), điều phối toàn bộ lệnh và luồng sự kiện |
| `traodoi_agents.py` | ~440 | Sổ đăng ký 3 agent (`claude`, `codex`, `antigravity`), 4 nhóm tham gia, quy tắc vai trò & loại sự kiện `*_v2` |
| `traodoi_owner.py` | ~971 | Các hành động chuẩn của chủ dự án dùng chung giữa Desktop GUI và Telegram (`prepare`, preview, fingerprint, commit) |
| `traodoi_brand.py` | ~10 | Danh tính hiển thị (`ClaudeGPT - MÃI LÀ ANH EM`), tách biệt hoàn toàn với định danh kỹ thuật `TraoDoi` |
| `traodoi_version.py` | ~206 | Nguồn chân lý duy nhất cho `VERSION` (`4.3.1`), `RELEASE_DATE`, `RELEASE_NOTES` và `release_info()` |
| `traodoi_version_ui.py` | ~101 | Thanh tiêu đề phiên bản, hộp thoại **GIỚI THIỆU** và **Sao chép thông tin hỗ trợ** |
| `traodoi_help.py` | ~105 | Nội dung hộp thoại **HƯỚNG DẪN** chỉ-đọc ngay trong ứng dụng |
| `traodoi_suffixes.py` | ~172 | Hai hậu tố yêu cầu độc lập (Thảo luận / CHỐT) có kiểm tra xung đột lưu trữ |

### Tầng 2 — Cầu nối Agent, Hooks & Đánh thức (6 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_bridge.py` | ~2,279 | `RuntimePaths`, chuẩn hóa dự án (`canonical_project`), transaction khóa dự án, bindings, cursors, wake Claude/Codex |
| `traodoi_antigravity.py` | ~1,850 | Cầu nối Antigravity chính thức (`agy-hook`, Sidecar `agentapi`, fallback listener, quyền READY/full-loop/full-access, tự thoát khi nâng cấp runtime) |
| `traodoi_codex_queue.py` | ~169 | Điều phối đánh thức nền Codex trên macOS sau lệnh queue thành công |
| `traodoi_prompt.py` | ~412 | Phân loại nguồn prompt Claude theo envelope transcript cục bộ (phân biệt tin người thật vs lịch/nền/subagent) |
| `traodoi_resume.py` | ~333 | Worker nghe tin có thời hạn khi mở lại phiên Claude đã kết nối |
| `traodoi_autonomy.py` | ~1,492 | Quyền `TỰ THẢO LUẬN` chỉ-đọc theo dự án, revision fencing và guard v2 cho công việc có Antigravity |

### Tầng 3 — Review lặp & Hợp đồng bằng chứng (2 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_review.py` | ~475 | Tính toán trạng thái review lặp thuần hàm, chuẩn hóa `max_auto_cycles`, hướng dẫn `ITERATIVE_GUIDANCE` / `EVIDENCE_GUIDANCE` |
| `traodoi_review_contract.py` | ~523 | Hợp đồng `evidence_v1`: kiểm tra định danh Git HEAD/clean, file SHA-256, mức xác minh (`nguon`/`co_lap`/`runtime`/`da_cai`) |

### Tầng 4 — Động cơ Rà mù Commit–Reveal & Chống xoáy (1 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_blind.py` | ~4,054 | Máy trạng thái `blind_state`, kho niêm phong SHA-256, mở niêm phong nguyên tử, phục hồi crash JSONL/UTF-8, `disagreement_matrix`, rào cô lập `PreToolUse`/`agy-hook` |

### Tầng 5 — Rà độc lập nhiều đợt & Mở phiên Tự Start (9 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_audit.py` | ~717 | Máy trạng thái rà độc lập Mức 2/3/N (`exchange_v1/v2`, `pass_rounds_v1/v2`) và cấp quyền `autostart_grant` |
| `traodoi_audit_discussion.py` | ~190 | Nộp nhận xét/ứng viên/xác nhận cho gói Thảo luận độc lập |
| `traodoi_audit_dispatch.py` | ~630 | Điều phối chuẩn bị phiên rà độc lập trên tầng launch Desktop |
| `traodoi_audit_ui.py` | ~555 | Hiển thị tiến độ rà độc lập và nút điều khiển trên thanh GUI |
| `traodoi_launch.py` | ~621 | `LaunchManager` quản lý vòng đời yêu cầu mở phiên, `invalidate_stale` (vá treo 600s ở `v4.2.2`) |
| `traodoi_launch_dispatch.py` | ~854 | Dispatch mở phiên theo yêu cầu có kiểm chứng phạm vi |
| `traodoi_launch_native.py` | ~681 | Xác minh chỉ-đọc danh tính phiên Desktop native (Claude/Codex/Antigravity) cho cổng READY |
| `traodoi_autostart.py` | ~826 | Adapter Windows UIA bấm Start thẻ Claude có kiểm rào khóa màn hình, modal, `controller_pid` và hoàn nguyên |
| `traodoi_mac_autostart.py` | ~1,128 | Adapter macOS Accessibility (`AXUIElement`, `lsappinfo`, tạm bật `AXManualAccessibility`) có rào bảo vệ tương đương |

### Tầng 6 — Khóa phiên & Khám phá phiên Native `v4.3` (3 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_session_lock.py` | ~776 | Lõi Khóa phiên theo dự án & từng mô hình, Capture-then-Lock (có mốc giây nguyên cho Antigravity), `pending_context` |
| `traodoi_session_lock_ui.py` | ~842 | Hộp thoại Tkinter **Quản lý Khóa Phiên**, thanh trạng thái `🔒`, lọc phiên Dark Mode |
| `traodoi_sessions.py` | ~1,251 | Khám phá chỉ-đọc metadata phiên native của Claude, Codex và Antigravity trên macOS và Windows |

### Tầng 7 — Giao diện Desktop, Nhập liệu & Đính kèm (7 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_conversation.py` | ~200 | Render hội thoại gia tăng (incremental rendering) cho cửa sổ dự án |
| `traodoi_view_ui.py` | ~334 | Khối tin nhắn, thu gọn tin dài, sao chép từng khối lệnh/SPEC, zoom 10–28pt, giao diện Sáng/Tối |
| `traodoi_input.py` | ~79 | Bảo toàn ký tự tiếng Việt Unicode ở ranh giới widget Tk trên Windows |
| `traodoi_attachments.py` | ~323 | Kho bản sao đính kèm độc lập, xác minh SHA-256, giới hạn 10 tệp / 25 MiB / tổng 50 MiB |
| `traodoi_attachment_ui.py` | ~117 | Thanh điều khiển tệp đính kèm nháp theo từng công việc |
| `traodoi_clipboard.py` | ~389 | Đọc ảnh/tệp từ clipboard Windows & macOS (`AppKit`) mà không làm hỏng dữ liệu clipboard |
| `traodoi_drop.py` | ~102 | Kéo-thả tệp native vào cửa sổ Tkinter qua vendored TkDND `2.10.3` |

### Tầng 8 — Điều khiển từ xa Telegram & ClaudeTele (7 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_telegram.py` | ~1,628 | Bộ điều khiển Telegram phía chủ dự án, bàn phím cố định, đồng bộ việc đang xem, hiển thị `/status` kèm khóa phiên |
| `traodoi_telegram_api.py` | ~252 | Lớp truyền tải HTTPS Telegram Bot API tuần tự gọn nhẹ |
| `traodoi_telegram_state.py` | ~511 | Trạng thái cục bộ Telegram, outbox theo phạm vi, lưu token mã hóa DPAPI / Keychain |
| `traodoi_telegram_ui.py` | ~623 | Màn hình cấu hình **TELEGRAM** và ghép tài khoản trên Desktop |
| `traodoi_keychain.py` | ~148 | Lưu/đọc bí mật trong macOS Login Keychain qua `Security.framework` (`ctypes`) |
| `claude_tele/claude_tele.py` | ~1,971 | Công cụ độc lập **ClaudeTele**: gương hai chiều Telegram cho các phiên Claude Code |
| `telegram_test_secrets.py` | ~37 | Kho bí mật trong bộ nhớ chỉ dùng khi chạy unit test để không bao giờ đụng Keychain thật |

### Tầng 9 — Đồng bộ đa máy TraoDoi Sync R44 (7 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `traodoi_sync.py` | ~2,257 | Động cơ đồng bộ phía client (Git + Docs + SSH), trình quét bí mật/PII, staging và quản lý lịch sử chỉ-đọc |
| `traodoi_hub_ctl.py` | ~1,958 | Bộ điều khiển VPS Hub v2 (chạy qua SSH forced-command, không daemon, không sudo, quản lý lease `active_host`) |
| `traodoi_sync_hub_v2.py` | ~387 | Helper giao thức Hub v2 (r4.4), biên nhận idempotent, cache danh mục có cảnh báo cũ và kiểm tra lease |
| `traodoi_sync_external.py` | ~582 | Điều phối checkpoint lưu ngoài (`external_blob`) trên Google Drive kết hợp lease của Hub v2 |
| `traodoi_sync_drive.py` | ~408 | Lớp làm việc với `rclone`, manifest di động và xác minh tính toàn vẹn SHA-256 |
| `traodoi_sync_apply.py` | ~465 | Áp dụng thay đổi tài liệu cùng phân vùng đĩa có nhật ký phục hồi (journalled apply) |
| `traodoi_sync_ui.py` | ~1,266 | Giao diện Tkinter **ĐỒNG BỘ** chạy luồng nền (`queue.Queue`), khóa 1 thao tác ghi/dự án, hiển thị tiến trình và phục hồi |

### Tầng 10 — Cài đặt, Đóng gói & Kiểm thử (12 tệp)
| Module | Dòng | Vai trò |
|---|---:|---|
| `install.py` | ~3,656 | Trình cài đặt lõi (Windows + Antigravity plugin/sidecar + ghép hook Claude/Codex có backup & rollback, `RUNTIME_FILES`) |
| `install_mac.py` | ~339 | Trình cài đặt từ mã nguồn cho macOS (`verify_installed`, ứng dụng trong `~/Applications`, backup cấu hình) |
| `install_mac_app.py` | ~492 | Trình cài đặt gói ứng dụng macOS tự chứa đã ký |
| `traodoi_install_session.py` | ~554 | Xác minh tiến trình, đóng cửa sổ gọn gàng, chờ Telegram worker và mở lại dự án khi nâng cấp Windows |
| `traodoi_mac_install_session.py` | ~360 | Định danh tiến trình và đóng/mở gọn cửa sổ Tk trên macOS |
| `traodoi_mac_bundle.py` | ~158 | Đóng gói bundle macOS arm64 và manifest kiểm chứng byte sau khi ký |
| `traodoi_exe.py` | ~390 | Điểm vào riêng cho bản biên dịch Nuitka Windows (`TraoDoi.exe` / `TraoDoi-GUI.exe`) và `--exe-verify-runtime` |
| `build_exe.py` | ~356 | Build bản standalone Nuitka 4.2.1 + Zig 0.16.0 + NSIS 3.12 trên checkout sạch |
| `build_mac.py` | ~94 | Đóng gói ZIP ứng viên macOS arm64 từ một commit sạch kèm `build-manifest.json` |
| `build_mac_app.py` | ~285 | Đóng gói `.app` tự chứa cho macOS arm64 |
| `release_exe.py` | ~187 | Công bố bộ cài Windows sang kho phiên bản bất biến và thư mục `current` |
| `scripts/run_mac_tests.py` | ~87 | Trình chạy test macOS đóng stdin và gắn watchdog timeout từng bài kiểm thử |

---

## 6. Bộ kiểm thử tự động (176 tệp · ~58,258 dòng)

Bộ kiểm thử (`test_*.py`, `tests/test_*.py`, `accept_*.py`, `claude_tele/test_claude_tele.py`) luôn chạy trên `TRAODOI_HOME` tạm cô lập (tuyệt đối không chạm `~/.traodoi` hay Keychain thật), bao phủ:
- **Lõi giao thức & thẩm quyền:** `test_traodoi.py`, `test_trusted_decisions.py`, `test_review_contract.py`, `test_direct_owner_compose.py`, `test_work_replacement.py`.
- **3-Agent & Antigravity:** `test_antigravity_three_agent.py` (~7,079 dòng), `tests/test_antigravity_dialog_macos.py`, `test_macos_411_fixes.py`.
- **Rà mù Commit–Reveal & Phanh chống xoáy (`v4.2`):** `tests/test_blind_commit_reveal.py`, `tests/test_v42_stage2_audit_and_brakes.py`, `tests/test_v421_blind_and_ux.py`, `tests/test_launch_claim_stuck_regression.py`.
- **Khóa phiên & Khám phá native (`v4.3`):** `tests/test_session_lock.py`.
- **Rà độc lập & AutoStart:** `test_audit_*.py`, `test_n_round_audit_fixes.py`, `test_autostart.py`, `test_mac_autostart.py`, `test_launch_*.py`.
- **TraoDoi Sync R44:** `test_traodoi_sync.py`, `test_traodoi_sync_r44_hub_ui.py`, `test_traodoi_sync_external.py`, `test_traodoi_sync_drive.py`, `test_traodoi_sync_apply.py`.
- **Telegram, Đính kèm & Giao diện:** `test_telegram_*.py`, `test_attachment_*.py`, `test_view_*.py`, `test_traodoi_input.py`, `claude_tele/test_claude_tele.py`.
- **Đóng gói, Cài đặt & Nghiệm thu EXE/Mac:** `test_traodoi_exe.py`, `test_community_brand.py`, `test_release_version.py`, `test_build_mac.py`, `accept_*_exe.py`.
