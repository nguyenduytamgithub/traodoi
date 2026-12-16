# Quá trình hình thành & Lịch sử tiến hóa TraoDoi (`2026-09-04` → `2026-12-11`)

> **489 commit** trên nhánh `main` · **62 module sản phẩm** (~53,211 dòng) · **176 tệp kiểm thử** (~58,258 dòng) · Từ một script bus 1 tệp cho 2 agent đến hệ thống điều phối 3 AI agent đa nền tảng có rà mù mật mã, khóa phiên và đồng bộ đa máy.

Tài liệu này ghi lại trọn vẹn **quá trình phát triển** của TraoDoi theo 8 giai đoạn lớn — mỗi tính năng đều ra đời từ một bài toán có thật trong quá trình vận hành dự án thực tế cùng các AI agent. Chi tiết từng bản phát hành nằm trong [`CHANGELOG.md`](../CHANGELOG.md).

---

## Tổng quan 8 giai đoạn phát triển

| Giai đoạn | Thời gian | Phiên bản | Bước nhảy vọt chính |
|---|---|---|---|
| **1. Khởi nguyên & Bus cục bộ** | 09/2026 | `v0.x – v1.0.15` | Kênh JSONL append-only, GUI Tkinter, tách bạch Chat / Thảo luận / CHỐT, Review lặp, `compose` |
| **2. Điều khiển từ xa & Hợp đồng bằng chứng** | 10/2026 | `v2.0.0 – v2.2.6` | Telegram v2, Đính kèm & Clipboard, bỏ trần vòng, `evidence_v1`, `TỰ THẢO LUẬN`, đa dự án thực sự |
| **3. Cổng macOS & Hợp nhất đa nền tảng** | 10–11/2026 | `v3.0.0 – v3.2.8` | Port sang macOS Apple Silicon (Keychain, AppKit, `fcntl.flock`), rút gọn wake Codex sửa lỗi cuộn, hợp nhất Windows + macOS |
| **4. Rà độc lập nhiều đợt & Tự Start** | 11/2026 | `v4.0.0 – v4.0.10` | Mở phiên Desktop mới, TkDND kéo-thả, Dark Mode, Rà mức 2/3/N, Tự Start (UIA/AX) + `Bấm ngay`, `[TRAODOI_REARM]`, ngân sách ngữ cảnh 60K |
| **5. Kỷ nguyên 3 Agent với Antigravity** | 11/2026 | `v4.1.0 – v4.1.1` | 4 nhóm phối hợp (Claude / Codex / Antigravity), Phương án A `*_v2`, Sidecar `agentapi`, `Tạm vắng`, 7 bản vá macOS |
| **6. Đồng bộ đa máy TraoDoi Sync** | 11–12/2026 | `r4.3 – r4.4` | Hub VPS không daemon (SSH forced-command), lease `active_host`, lưu blob Google Drive (`rclone`), quét bí mật/PII, UI đồng bộ nền |
| **7. Rà mù mật mã & 3 Phanh chống xoáy** | 12/2026 | `v4.2.0 – v4.2.2` | Commit–Reveal SHA-256 (`peer_blind` / `strict_blind`), cô lập `PreToolUse`/`agy-hook`, `disagreement_matrix`, 3 phanh chống xoáy vòng review, vá treo launch 600s |
| **8. Khóa phiên & Khám phá native** | 12/2026 | `v4.3.0 – v4.3.1` | Khóa phiên nhận tin độc lập từng mô hình, Capture-then-Lock 90s, khám phá phiên native chỉ-đọc, vá toàn giây Antigravity |

---

## Chi tiết từng giai đoạn

### Giai đoạn 1 — Khởi nguyên & Bus cục bộ (`v0.x – v1.0.15`, Tháng 09/2026)
- **Bài toán ban đầu:** Chủ dự án phải copy-paste thủ công qua lại giữa Claude Code và Codex; agent tự lao vào tranh luận khi chưa được phép, hoặc tự sửa mã chỉ vì hai bên vừa "đồng thuận".
- **Giải pháp đã xây dựng:**
  - `2026-09-04` (`7c434cd`): Nền tảng lưu trữ append-only JSONL, cửa sổ Tkinter cục bộ, bộ cài Windows EXE (`Nuitka` + `NSIS`) không cần Python trên máy đích.
  - `v1.0.1 – v1.0.3`: Quản lý phiên bản một nguồn (`traodoi_version.py`), chống hạ bản cài đặt, sửa lỗi gõ tiếng Việt CP1258 trên Tk Windows (`traodoi_input.py`), định danh cộng đồng **ClaudeGPT - MÃI LÀ ANH EM**.
  - `v1.0.5 – v1.0.11`: Ghi nhớ phiên chờ việc đầu tiên, nhận tin đến giữa lượt Claude, nhật ký chẩn đoán `hook-diagnostics.jsonl`, tự giữ kết nối khi Claude đổi sang Git worktree cùng repository, tùy chỉnh hậu tố Thảo luận/CHỐT.
  - `v1.0.12 – v1.0.15`: Tách bạch hoàn toàn thẩm quyền bằng sự kiện có cấu trúc — **THẢO LUẬN** chỉ-đọc không giới hạn lượt (`owner_intent=discussion`), **CHỐT** bật vòng thực hiện → review chéo → sửa lại (`iterative_v1`), và lệnh **`compose`** xin 1 lượt chủ động khi có bằng chứng mới.

### Giai đoạn 2 — Điều khiển từ xa, Đính kèm & Chuẩn hóa bằng chứng (`v2.0.0 – v2.2.6`, Tháng 10/2026)
- **Bài toán phát sinh:** Cần theo dõi/duyệt CHỐT khi rời khỏi máy tính; cần gửi ảnh chụp màn hình/log vào trao đổi; cần chấm dứt tình trạng reviewer báo PASS qua loa không tự chạy kiểm chứng; và chạy song song nhiều dự án không dẫm đạp cursor.
- **Giải pháp đã xây dựng:**
  - `v2.0.0 – v2.0.2`: Ra mắt giao diện thứ hai qua **Telegram** (bàn phím cố định không cần gõ lệnh slash, token mã hóa DPAPI theo tài khoản Windows, ghép tài khoản bằng mã hết hạn 5 phút và xác nhận trên máy).
  - `v2.0.3 – v2.0.8`: Cứng hóa `join`/`bind` (fail-closed, không nuốt lỗi), phân biệt `join --auto-bind` và `--bind`, xác minh lượt người dùng thật qua metadata transcript (`traodoi_prompt.py`) để tác vụ nền/lịch không giành phiên.
  - `v2.1.0 – v2.1.1`: Đính kèm tệp/ảnh (bản sao SHA-256 độc lập, dán ảnh clipboard, gửi ảnh/album qua Telegram); gỡ bỏ hoàn toàn mọi trần số lượt trong trao đổi đã được chủ cho phép.
  - `v2.2.0 – v2.2.6`:
    - Hợp đồng **`evidence_v1`** (`traodoi_review_contract.py`): buộc định danh artifact thật (Git commit + clean hoặc danh sách file + SHA-256), khai mức xác minh và đủ 3 mục `TỰ KIỂM / PHẢN VÍ DỤ / CHƯA CHỨNG MINH`.
    - Công tắc **`TỰ THẢO LUẬN`** (`traodoi_autonomy.py`) cho phép điều tra chỉ-đọc chủ động theo dự án.
    - Tách nháp theo phiên nguồn (`v2.2.4`) và cô lập hoàn toàn presence, cursor, bindings cho đa dự án chạy đồng thời (`v2.2.5 – v2.2.6`).

### Giai đoạn 3 — Cổng macOS & Hợp nhất nguồn Windows/macOS (`v3.0.0 – v3.2.8`, Tháng 10–11/2026)
- **Bài toán phát sinh:** Mở rộng làm việc sang MacBook Apple Silicon; đồng thời phát hiện bubble đánh thức Codex quá dài (~10,000 ký tự) gây lỗi giật cuộn trong ứng dụng Codex Desktop.
- **Giải pháp đã xây dựng:**
  - `v3.0.0`: Cổng macOS chính thức dùng Python.org 3.14 + Tk 9, khóa `fcntl.flock`, chuẩn hóa đường dẫn APFS qua `F_GETPATH`, lưu token Telegram vào macOS **Keychain** (`Security.framework`), đọc clipboard `AppKit` (`Cmd+V`), tìm Codex CLI trong `ChatGPT.app`.
  - `v3.2.6`: Rút gọn tin `[TRAODOI_WAKE]` gửi cho Codex — lưu hướng dẫn đầy đủ vào tệp UTF-8 định danh theo SHA-256 để giải quyết dứt điểm lỗi giật cuộn (`docs/diagnostics/2026-10-21-codex-wake-scroll.md`).
  - `v3.2.7 – v3.2.8`: Thiết kế lại bố cục cửa sổ (tăng gần gấp đôi chiều cao khung đọc) và **hợp nhất hoàn toàn một mã nguồn duy nhất** cho cả Windows x64 và macOS arm64.

### Giai đoạn 4 — Mở phiên Desktop, Rà độc lập nhiều đợt & Tự Start (`v4.0.0 – v4.0.10`, Tháng 11/2026)
- **Bài toán phát sinh:** Phiên chat kéo dài sinh thiên kiến ngữ cảnh (context bias); listener Claude hết hạn sau ~9 giờ im lặng/ngủ máy; mở phiên rà độc lập đòi hỏi người dùng ngồi canh bấm Start thủ công.
- **Giải pháp đã xây dựng:**
  - `v4.0.0`: Chọn mở phiên Desktop mới ngay khi tạo **Việc mới**; kéo-thả tệp qua **TkDND 2.10.3**; giao diện Sáng/Tối, zoom 10–28pt, copy từng khối code/SPEC; và cơ chế **Rà độc lập Mức 2 / 3 / N** mở phiên mới sạch cho từng đợt.
  - `v4.0.1`: Cơ chế **`[TRAODOI_REARM]`** tự gia hạn listener Stop của Claude qua đêm mà không làm mất tin hay lệch mốc; hiển thị rõ `WAKE_ERROR` khi `codex queue` lỗi.
  - `v4.0.2 – v4.0.6`: Chính sách `exchange_v1` (Thảo luận nhiều đợt) và `pass_rounds_v1` (CHỐT nhiều đợt đếm theo đợt PASS); **Tự Start** có rào bảo vệ nghiêm ngặt trên cả Windows UIA (`traodoi_autostart.py`) và macOS Accessibility (`traodoi_mac_autostart.py`).
  - `v4.0.7 – v4.0.10`: Thêm tùy chọn **`Bấm ngay`** cho lời mời rà độc lập, cơ chế hoàn nguyên màn hình có điều kiện, hàng rào `controller_pid` chống orphan click, **ngân sách ngữ cảnh 60,000 ký tự** khi kết nối phiên mới (giảm từ >1.6 MB lịch sử xuống chỉ tin gần nhất + toàn bộ tin chưa đọc), và trình cài Windows giao dịch đóng/mở gọn cửa sổ.

### Giai đoạn 5 — Kỷ nguyên 3 Agent với Google Antigravity (`v4.1.0 – v4.1.1`, Cuối Tháng 11/2026)
- **Bài toán phát sinh:** Đưa **Google Antigravity** vào cùng bàn làm việc với Claude Code và Codex thành bộ ba phối hợp mà không phá vỡ bất kỳ dự án 2-agent cũ nào.
- **Giải pháp đã xây dựng:**
  - `v4.1.0`: Hỗ trợ 4 nhóm tham gia do chủ chọn (`Claude + Codex`, `Claude + Antigravity`, `Codex + Antigravity`, `Cả ba`), áp dụng Phương án A bảo toàn schema cũ và mở rộng `*_v2`; tích hợp hoàn toàn qua giao diện chính thức của Antigravity (`hooks.json`, `sidecar.json`, `agentapi` CLI).
  - `v4.1.1`: Thêm nút 1-chạm **Bật Antigravity (toàn quyền)** / **Gỡ khỏi dự án** trên Desktop, công tắc **Tạm vắng** cho công việc 3 thành viên (giữ tối thiểu 2 bên hoạt động), lọc lựa chọn theo nhóm, và **7 bản vá thực địa trên macOS + tối ưu idle loop** (`docs/diagnostics/2026-11-28-mac-audit-7-fixes.md`).

### Giai đoạn 6 — Đồng bộ đa máy TraoDoi Sync (`r4.3 – r4.4`, Cuối Tháng 11 – Đầu Tháng 12/2026)
- **Bài toán phát sinh:** Chủ dự án chuyển đổi làm việc liên tục giữa máy chính Windows và MacBook mà không muốn ghi đè xung đột, không làm phình ổ VPS và tuyệt đối không để lọt khóa bí mật/PII khi đồng bộ.
- **Giải pháp đã xây dựng:**
  - Xây dựng **VPS Hub v2** (`traodoi_hub_ctl.py`) chạy bằng SSH forced-command (không daemon, không sudo) quản lý quyền ghi duy nhất (`active_host` lease).
  - Tách lưu trữ kho blob lớn sang **Google Drive qua `rclone`** (`traodoi_sync_external.py`, `traodoi_sync_drive.py`) kèm xác minh SHA-256 và áp dụng tài liệu có nhật ký phục hồi (`traodoi_sync_apply.py`).
  - Tích hợp trình quét bí mật/PII tự động (`traodoi_sync.py`), lịch sử bàn giao chỉ-đọc (`synced_history/`), và hộp thoại **ĐỒNG BỘ** chạy luồng nền không đơ giao diện (`traodoi_sync_ui.py`).

### Giai đoạn 7 — Rà mù Commit–Reveal & 3 Phanh chống xoáy (`v4.2.0 – v4.2.2`, Đầu Tháng 12/2026)
- **Bài toán phát sinh:** Khi nhiều AI cùng đọc nhận xét của nhau trước lúc trả lời, chúng dễ bị hiệu ứng "hùa theo" (sycophancy / anchoring bias); mặt khác các vòng review tự động có thể sa lầy vào các góp ý vụn vặt (nitpick) hoặc làm phình diff ở vòng muộn.
- **Giải pháp đã xây dựng:**
  - `v4.2.0`: Động cơ **Rà mù Commit–Reveal** (`traodoi_blind.py` — ~4,054 dòng) với 2 cấp độ (`peer_blind` / `strict_blind`), niêm phong SHA-256, rào cô lập cứng ở `PreToolUse`/`agy-hook` chặn đọc nháp/lịch sử của đồng đội, mở niêm phong nguyên tử kèm **`disagreement_matrix`**, tích hợp vào Rà độc lập nhiều đợt (`comparing` + `audit-review-confirm`), và **3 phanh chống xoáy** (`max_auto_cycles`, `convergence_gate`, `CHURN_WARNING`).
  - `v4.2.1 – v4.2.2`: Vá 5 điểm rà mù/phanh sau kiểm toán 3/3; tự dọn `projectId` mồ côi; mặc định chọn nhóm `Cả ba` khi Antigravity sẵn sàng; và triệt tận gốc lỗi treo mở phiên 600s (`invalidate_stale`) cùng cơ chế `agy-sidecar` tự thoát sạch khi `runtime-manifest.json` nâng cấp.

### Giai đoạn 8 — Khóa phiên nhận tin & Khám phá phiên Native (`v4.3.0 – v4.3.1`, Tháng 12/2026)
- **Bài toán phát sinh:** Khi người dùng mở thêm một cửa sổ chat phụ (ví dụ hỏi nhanh ngoài lề trong cùng thư mục dự án), cơ chế tự nối mặc định có thể vô tình chuyển kênh nhận tin từ phiên chính sang cửa sổ phụ đó.
- **Giải pháp đã xây dựng:**
  - `v4.3.0`: Ra mắt **Khóa phiên nhận tin theo từng mô hình** (`traodoi_session_lock.py`, `traodoi_session_lock_ui.py`, `traodoi_sessions.py`) — lưu thuần cục bộ theo Phương án A, fail-closed khi tệp hỏng, hỗ trợ 3 cách khóa trực quan trên Desktop (**Khóa phiên đang nối**, **Capture-then-Lock 90s**, **Chọn từ danh sách phiên native** có tiêu đề & trích đoạn câu đầu/cuối) cùng bộ lệnh CLI `traodoi session-lock` và nhãn `🔒` trên Telegram `/status`.
  - `v4.3.1` *(bản hiện hành)*: Vá sau kiểm toán sâu — đối chiếu mốc giây nguyên (`floor(started_ns)`) cho Capture-then-Lock Antigravity, tự điền lại tên hiển thị phiên (`update_lock_label_if_empty`), tối ưu quét SQLite cho máy có hàng nghìn phiên lịch sử lớn, gom lượt đọc khóa GUI xuống 1 lần/tick và hoàn thiện giao diện Dark Mode.

---

## Kho hồ sơ kỹ thuật lịch sử trong `docs/`

Khi rà soát sâu dự án, bạn sẽ thấy các thư mục lưu trữ hồ sơ kỹ thuật gốc được giữ nguyên như bằng chứng tiến hóa (engineering provenance):

| Thư mục | Vai trò |
|---|---|
| `docs/superpowers/specs/` & `docs/superpowers/plans/` | Đặc tả thiết kế (specs) và kế hoạch triển khai từng tính năng từ v1.0 đến v4.0.10 |
| `docs/plans/` | Sổ theo dõi thiết kế macOS queued wake và ledger tích hợp 3-agent v4.1.0 |
| `docs/diagnostics/` | Hồ sơ điều tra các lỗi nền tảng quan trọng (empty join, tiếng Việt Tk Windows, lỗi cuộn Codex wake, 7 bản vá macOS, idle loop, đa thư mục Claude) |
| `docs/receipts/` | Biên nhận cài đặt và nghiệm thu thực tế qua các mốc v2.x – v3.2.8 |
| `docs/releases/` | Hồ sơ phát hành lịch sử của các bản `0.0.x` và `1.0.x` |
| `docs/maintenance/` | Bản ghi đối chiếu dọn dẹp môi trường build lịch sử |
