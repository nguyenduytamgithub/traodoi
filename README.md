# TraoDoi (`ClaudeGPT - MÃI LÀ ANH EM`) — v4.3.1

> **Local-first, zero-third-party-dependency multi-agent orchestration platform** giúp chủ dự án điều phối đồng thời **Claude Code**, **OpenAI Codex** và **Google Antigravity** trong cùng một thư mục dự án — với ranh giới thẩm quyền chặt chẽ (Human-in-the-Loop), **Rà mù mật mã Commit–Reveal**, **Review lặp kèm 3 phanh chống xoáy**, **Khóa phiên theo từng mô hình**, **điều khiển từ xa qua Telegram** và **Đồng bộ đa máy TraoDoi Sync R44**.

- **Phiên bản hiện hành:** **`4.3.1`** (`2026-12-11`) — một mã nguồn dùng chung cho **Windows 10/11 x64** và **macOS Apple Silicon (arm64)**.
- **Phụ thuộc runtime bên thứ ba:** **0** — thuần thư viện chuẩn Python (`3.11+`, khuyến nghị `3.14`) + Tkinter + TkDND `2.10.3` ghim sẵn theo SHA-256.
- **Quy mô dự án:** **62 module Python sản phẩm** (~53,211 dòng) · **176 tệp kiểm thử tự động & nghiệm thu** (~58,258 dòng) · **489+ commit** phát triển thực chiến từ `2026-09-04`.
- **Trạng thái kho:** **Public** tại <https://github.com/nguyenduytamgithub/traodoi> — phát triển và phát hành bởi **NDT**, không tích hợp bộ đếm dùng thử, mã máy hay cơ chế kích hoạt.

---

## Tại sao xây dựng TraoDoi?

Khi làm việc thực tế với nhiều AI coding agent mạnh nhất hiện nay (Claude Code, OpenAI Codex, Google Antigravity), chủ dự án thường gặp 5 vấn đề lặp đi lặp lại:

1. **Copy-paste thủ công tốn sức** qua lại giữa các cửa sổ để các agent phản biện và kiểm chéo nhau.
2. **Mập mờ thẩm quyền:** agent tự lao vào tranh luận khi chưa được hỏi, hoặc tự sửa mã nguồn sản phẩm chỉ vì vừa "đồng thuận" với nhau mà chưa có quyết định của chủ.
3. **Hiệu ứng hùa theo (sycophancy / anchoring) & review hình thức:** agent sau đọc bài agent trước rồi gật đầu cho xong thay vì tự kiểm chứng độc lập trên code/log thật.
4. **Xoáy vòng lặp review vô hạn & cướp phiên:** các vòng góp ý vụn vặt (nitpick) kéo dài bất tận, hoặc một cửa sổ chat phụ mở thêm vô tình chiếm kênh nhận tin chính của dự án.
5. **Khó làm việc xuyên thiết bị:** rời máy tính là đứt mạch theo dõi; đổi giữa máy Windows và MacBook dễ lệch code/lịch sử bàn giao.

**TraoDoi** giải quyết trọn bộ 5 bài toán đó ngay trên máy cục bộ — không dựng server cloud trung gian, không dùng framework AI cồng kềnh, và giữ toàn bộ lịch sử công việc dưới dạng nhật ký JSONL chỉ-ghi-nối-đuôi (`append-only`) tại `~/.traodoi/`.

---

## Kiến trúc tổng quan

```mermaid
flowchart LR
    Owner["Chủ dự án\nDesktop GUI (Tkinter)\nTelegram Bot · CLI"] --> Core["Lõi TraoDoi (~/.traodoi)\nAppend-Only JSONL Threads\nOption A v1/v2 · File Locks"]
    Core --> Gov["Quản trị & Kiểm định\n• Blind Commit-Reveal (SHA-256)\n• Rà độc lập Mức 2/3/N & Tự Start\n• Review lặp + evidence_v1 + 3 Phanh\n• Khóa phiên (Session Lock v4.3)"]
    Core <--> Claude["Claude Code\nHooks · Stop Re-arm\nResume Worker"]
    Core <--> Codex["OpenAI Codex\ncodex queue\nSHA-256 Wake · AGENTS.md"]
    Core <--> Agy["Google Antigravity\nProject Plugin\nSidecar agentapi"]
    Core -.-> Sync["TraoDoi Sync R44\nVPS Hub v2 (SSH Forced-Command)\n+ Google Drive (rclone)"]
```

Xem phân tích kiến trúc chi tiết, sơ đồ trạng thái và danh mục đủ 62 module tại **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## 7 trụ cột tính năng (cập nhật đầy đủ tới `v4.3.1`)

### 1. Phối hợp 3 AI Agent (`v4.1.0 – v4.1.1`)
- Hỗ trợ 4 nhóm do chủ dự án chọn tường minh cho từng công việc: **`Claude + Codex`**, **`Claude + Antigravity`**, **`Codex + Antigravity`**, và **`Cả ba`**.
- **Phương án A tương thích ngược:** giữ nguyên byte `bindings.json` và `apps/<hash>.json`; công việc có Antigravity dùng loại sự kiện `*_v2` và phần mở rộng tách riêng.
- **Công tắc `Tạm vắng`:** tạm cho 1 thành viên nghỉ trong việc 3 bên (giữ tối thiểu 2 bên hoạt động, bảo toàn lịch sử và review đã nộp).
- **Bật/gỡ Antigravity 1 chạm** trên Desktop (cài plugin theo dự án + standalone Sidecar qua `agentapi` chính thức, có backup để rollback sạch).

### 2. Phân tách thẩm quyền chặt chẽ (`Chat · THẢO LUẬN · CHỐT · TỰ THẢO LUẬN`)
- **`GỬI` (Chat):** yêu cầu trả lời hữu hình trực tiếp trong TraoDoi; dừng chế độ Thảo luận đang chạy.
- **`THẢO LUẬN` (`owner_intent=discussion`, `read_only`):** mở phiên điều tra chỉ-đọc và phản biện có bằng chứng **không giới hạn lượt**; đồng thuận giữa các agent dùng khối 5 mục chuẩn (`CHỐT`, `BẰNG CHỨNG`, `ĐÃ LOẠI`, `CHƯA CHẮC`, `CHỦ DỰ ÁN CẦN LÀM`) nhưng **không tự kết thúc thảo luận và không cấp quyền sửa code**.
- **`CHỐT` (`TRAODOI_DECISION` ở cột 0):** chỉ quyết định mới do chủ dự án bấm, giao rõ `assignee` (`claude`, `codex`, `antigravity`, cặp, `all`, hoặc `none`) mới cấp quyền thực thi. Tự bật vòng **Thực hiện → Review chéo → Sửa lại (`TRAODOI_REWORK`)** cho tới khi mọi reviewer cùng vòng đều `PASS`.
- **Hợp đồng bằng chứng `evidence_v1`:** buộc định danh artifact thật (`git HEAD` sạch hoặc danh sách tệp kèm `SHA-256`), khai mức xác minh (`nguon` / `co_lap` / `runtime` / `da_cai`) và đủ 3 mục `TỰ KIỂM / PHẢN VÍ DỤ / CHƯA CHỨNG MINH`.
- **`TỰ THẢO LUẬN` & `compose`:** quyền bền theo dự án do chủ bật/tắt để agent xin 1 lượt báo bằng chứng chỉ-đọc khi cuộc trao đổi đang im.

### 3. Rà mù Commit–Reveal, Rà độc lập nhiều đợt & 3 Phanh chống xoáy (`v4.0.0 – v4.2.2`)
- **Rà độc lập Mức 2 / 3 / N:** tự khởi tạo phiên Desktop/Antigravity mới sạch cho từng đợt rà (`exchange_v1/v2` cho Thảo luận, `pass_rounds_v1/v2` cho CHỐT), hỗ trợ **Tự Start** có rào an toàn trên Windows UIA & macOS Accessibility cùng tùy chọn **`Bấm ngay`**.
- **Rà mù Commit–Reveal (`Tắt` / `Ẩn nhau — peer_blind` / `Mù toàn phần — strict_blind`):**
  - Bài nộp được niêm phong riêng trong `sealed_submissions/<blind_id>/` kèm chữ ký `SHA-256`; kênh chỉ ghi `blind_commit_v1` cho tới khi đủ thành viên nộp (hoặc chủ bấm **`Mở sớm`**).
  - Rào `PreToolUse` / `agy-hook` chặn cứng việc đọc lịch sử hay bản nháp của đồng đội khi đang khóa kín; khi đủ bài thì mở niêm phong nguyên tử `blind_reveal_v1` kèm **`disagreement_matrix`** và pha đối chiếu `comparing` (`audit-review-confirm`).
- **3 phanh tối giản chống xoáy vòng lặp review:**
  1. **Trần vòng tự động (`max_auto_cycles`):** mặc định `3 vòng` trên GUI (`3` / `5` / `Không giới hạn`); chạm trần dừng về `needs_user` để chủ chọn **`+2 vòng`** hoặc **`Chấp nhận & Dừng`**.
  2. **Khóa phạm vi hội tụ (`convergence_gate`):** từ vòng 2 bắt buộc tối thiểu 1 mục `[BLOCKER P0/P1]` cho `changes_requested` (chặn trả về chỉ gồm `[NON-BLOCKING/NIT]`) và ghim tóm tắt `CÒN VƯỚNG` lên đầu lời mời review.
  3. **Cảnh báo phình diff vòng muộn (`CHURN_WARNING`):** từ vòng 3 đo `git diff --numstat`; nếu thêm >200 dòng hoặc thêm tệp mới sẽ tạm dừng chờ chủ xác nhận `--clear-churn` hoặc `--accept`.

### 4. Khóa phiên nhận tin theo từng mô hình & Khám phá phiên Native (`v4.3.0 – v4.3.1`)
- Bật/tắt khóa độc lập từng mô hình (`Claude`, `Codex`, `Antigravity`) cho từng dự án (mặc định **TẮT**).
- Lưu thuần cục bộ tại `~/.traodoi/session_locks/<sha256(project)>.json`, fail-closed khi tệp hỏng, không đồng bộ qua TraoDoi Sync.
- Nút **`KHÓA PHIÊN`** trên Desktop cung cấp 3 cách khóa chống gán nhầm UUID:
  1. **Khóa phiên đang nối** (1 chạm);
  2. **Bắt phiên bằng 1 câu chat** (*Capture-then-Lock* 90 giây, đối chiếu toàn giây cho Antigravity ở `v4.3.1`);
  3. **Chọn từ danh sách phiên native** đọc chỉ-đọc metadata của Claude Desktop/CLI, Codex SQLite/rollout và Antigravity `conversation_summaries.db` kèm tiêu đề, trích đoạn câu đầu/cuối và nút **Mở đúng chat Claude**.
- Có đủ lệnh CLI `traodoi session-lock ...` và hiển thị nhãn `🔒[Tên phiên]` trên thanh trạng thái GUI lẫn `/status` Telegram.

### 5. Giao diện Desktop đa dự án & Đính kèm (`v2.1 – v4.3.1`)
- Mỗi dự án một cửa sổ riêng (**MỞ DỰ ÁN KHÁC…**), hỗ trợ giao diện **Sáng / Tối**, zoom chữ `10–28pt` (`Ctrl`/Cmd + cuộn chuột), thu gọn tin dài, sao chép riêng từng khối lệnh/SPEC.
- **Kéo-thả tệp native** qua TkDND `2.10.3`, dán ảnh/tệp trực tiếp từ clipboard (`Ctrl+V` trên Windows, `Cmd+V` trên macOS), lưu bản sao độc lập kiểm `SHA-256` (tối đa 10 tệp, 25 MiB/tệp, tổng 50 MiB/tin).
- Hậu tố yêu cầu tùy chỉnh riêng cho Thảo luận và CHỐT; giữ nguyên vị trí đọc khi có tin mới; ngân sách ngữ cảnh 60.000 ký tự khi phiên mới kết nối.

### 6. Điều khiển từ xa qua Telegram & `ClaudeTele` (`v2.0+`)
- Giao diện thứ hai tùy chọn trên điện thoại (bàn phím cố định: **Chat, Thảo luận, CHỐT, Việc mới, Danh sách việc, Xem tin nhắn, Cấu hình**), dùng chung lịch sử/CHỐT/review với Desktop, hỗ trợ gửi ảnh/tệp (tối đa 20 MiB/tệp).
- Token lưu cục bộ được mã hóa bằng **Windows DPAPI** hoặc **macOS Keychain** (`Security.framework`); ghép tài khoản bằng mã hết hạn 5 phút và xác nhận trên máy.
- Đi kèm công cụ độc lập [`claude_tele/`](claude_tele/README.md) để gương hai chiều cuộc trò chuyện Claude Code sang một bot Telegram riêng nếu cần.

### 7. Đồng bộ đa máy — TraoDoi Sync R44 (`traodoi sync`)
- Đồng bộ dự án Git/tài liệu và lịch sử bàn giao chỉ-đọc giữa nhiều máy (macOS ↔ Windows) với cơ chế **quyền ghi duy nhất (`active_host` lease)**.
- **VPS Hub v2 (`traodoi_hub_ctl.py`):** chạy bằng SSH forced-command, không daemon, không `sudo`; hỗ trợ lưu blob/checkpoint lớn ngoài VPS trên **Google Drive qua `rclone`** (`external_blob`) có kiểm tra `SHA-256` và nhật ký phục hồi (`sync recover`).
- **Trình quét bí mật/PII tích hợp:** chặn gửi nếu phát hiện token, API key, private key, mật khẩu hoặc dữ liệu nhạy cảm.
- Nút **`ĐỒNG BỘ`** trên Desktop chạy hoàn toàn ở luồng nền, không làm đơ cửa sổ Tkinter.

---

## Cài đặt & Bắt đầu nhanh

### Yêu cầu chung
- Đã cài đặt và đăng nhập ít nhất 2 trong 3 công cụ AI trên máy: **Claude Code** (`Claude.app` / CLI), **OpenAI Codex** (`ChatGPT.app` / Codex Desktop & CLI), hoặc **Google Antigravity**.
- **macOS (Apple Silicon arm64):** Python `3.14` bản chính thức từ **python.org** (có sẵn Tk 9 tại `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`; Python hệ thống 3.9 và Homebrew thiếu `_tkinter` không dùng được).
- **Windows 10/11 x64:** Python `3.11+` (khuyến nghị `3.14` từ python.org có Tkinter) khi chạy/cài từ mã nguồn; bản cài `TraoDoi-Setup.exe` không cần Python trên máy nhận.

### Cách 1: Cài trực tiếp từ mã nguồn (`v4.3.1` mới nhất trên `main`)

```sh
git clone https://github.com/nguyenduytamgithub/traodoi.git
cd traodoi
```

- **Trên macOS (Apple Silicon):**
  ```sh
  ./INSTALL-MAC.command
  ```
  Trình cài sao lưu cấu hình vào `~/.traodoi/backups/`, cài runtime vào `~/Library/Application Support/TraoDoi/app`, ghép hook Claude + khối Codex, và tạo ứng dụng tại `~/Applications/ClaudeGPT - MÃI LÀ ANH EM.app`. Chi tiết xem **[README-MAC.md](README-MAC.md)**.

- **Trên Windows (từ mã nguồn):**
  Chạy `INSTALL.cmd` (hoặc build gói cài độc lập không cần Python bằng Nuitka + NSIS theo **[README-EXE.md](README-EXE.md)**).

- **Chạy thử cửa sổ Desktop trực tiếp không cần cài đặt:**
  ```sh
  # macOS
  /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 traodoi.py view --project "<project-path>"

  # Windows (PowerShell)
  python -X utf8 traodoi.py view --project "<project-path>"
  ```

### Cách 2: Tải gói dựng sẵn trên GitHub Releases
- Trang Releases công khai: <https://github.com/nguyenduytamgithub/traodoi/releases>
- **Lưu ý trạng thái bản dựng:** Các bản dựng nhị phân lịch sử đến **`v4.0.3`** đã có sẵn trong mục Releases (kèm `SHA256SUMS`). Các tính năng từ **`v4.1.0` đến `v4.3.1`** (3-Agent Antigravity, Sync R44, Blind Commit–Reveal, Anti-Spiral Brakes, Session Lock) hiện nằm đầy đủ trên nhánh `main` dưới dạng mã nguồn (macOS cài trực tiếp qua `./INSTALL-MAC.command`; Windows build EXE độc lập qua `build_exe.py`).
- **Luôn kiểm SHA-256 trước khi cài gói tải về** và nhớ rằng `git pull` chỉ cập nhật checkout nguồn, không tự thay runtime đã cài (`%LOCALAPPDATA%\TraoDoi\app` trên Windows; `~/Library/Application Support/TraoDoi/app` trên macOS).
- Nếu `TraoDoi.exe` (`join`/`read`) trả output rỗng trên Windows, luôn giữ cả **stdout và stderr** (không bỏ `2>/dev/null` hay `2>$null`). Xem [docs/diagnostics/2026-09-12-empty-join.md](docs/diagnostics/2026-09-12-empty-join.md).

---

## Tích hợp Google Antigravity (nhóm 3 bên & bộ quyền Sidecar)

TraoDoi kết nối với **Google Antigravity** 100% qua các giao diện chính thức: plugin theo dự án (`.agents/plugins/traodoi/`), standalone Sidecar theo cặp `(TRAODOI_HOME, dự án)`, và lệnh `agentapi`.

- **Trên Desktop GUI:** bấm nút **Bật Antigravity (toàn quyền)** trong cửa sổ dự án (tự cài plugin, Sidecar, ghi backup cố định và hỗ trợ **Gỡ khỏi dự án** sạch).
- **Xem trước quyền và kiểm tra sẵn sàng chỉ-đọc qua CLI:**

```sh
# Xem trước bộ quyền READY tối thiểu (chỉ-đọc, không ghi file)
python3 traodoi.py --home "$HOME/.traodoi" agy-permissions --project "<project-path>"

# Xem trước bộ quyền cả vòng (--full-loop) hoặc toàn quyền (--full-access)
python3 traodoi.py --home "$HOME/.traodoi" agy-permissions --project "<project-path>" --full-loop

# Kiểm tra sẵn sàng toàn diện (runtime, plugin, sidecar, quyền, xung đột hook)
python3 traodoi.py --home "$HOME/.traodoi" agy-readiness --project "<project-path>" [--full-loop]
```

*(Trên Windows dùng `python -X utf8 traodoi.py` hoặc `TraoDoi.exe` với `--home "$env:USERPROFILE\.traodoi"`.)*

### Nâng cấp khi có trạng thái Antigravity

Nếu máy đã chạy TraoDoi từ mã nguồn có trạng thái Antigravity (việc Antigravity đang mở, guard chính sách v2, plugin project/global hoặc standalone Sidecar) trong khi bản cài đặt Windows sẵn có tại `%LOCALAPPDATA%\TraoDoi\app` vẫn là bản `< 4.1.0` (ví dụ `4.0.9`), trình cài đặt sẽ **chặn an toàn theo quy tắc R5** để tránh rollback về bản cũ không hiểu trạng thái v4.1+. Khi chạy cài đặt im lặng (`/S`), chi tiết blocker R5 được ghi tại `%LOCALAPPDATA%\TraoDoi\setup-last-error.json`.

Quy trình dọn trạng thái Antigravity trước khi nâng cấp từ bản `< 4.1.0`:

1. **Đóng mọi việc Antigravity đang mở** trong TraoDoi để hoàn trả guard chính sách v2.
2. **Rollback plugin Antigravity bằng manifest backup** (nếu còn manifest khi cài):
   ```powershell
   python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-plugin --rollback "<đường dẫn antigravity-plugin-backup.json>"
   ```
3. **Gỡ standalone Sidecar còn lại** (lệnh kiểm tra quyền sở hữu fail-closed theo `--home`, tạo backup manifest trước khi xóa `~/.gemini/config/sidecars/<id>` và khóa `sidecars.<id>` trong `config.json`, có thể khôi phục bằng `agy-plugin --rollback <backup_manifest>`):
   ```powershell
   python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-plugin --remove-sidecar "<sidecar_id>"
   ```
4. **Chạy bộ cài mới** để nâng cấp runtime, sau đó bật lại plugin/Sidecar và kiểm tra bằng `agy-readiness`.

> **Lưu ý về managed project:** Các tệp project managed trong `~/.gemini/config/projects/` do nền tảng Antigravity tự tạo khi nạp Sidecar; **TraoDoi không bao giờ tự xóa các tệp này**. Nếu sau khi gỡ Sidecar cũ vẫn còn một project managed mồ côi trong `~/.gemini/config/projects/`, tệp đó là vô hại và không chặn quá trình nâng cấp.

---

## Dành cho AI Agent đọc kho mã nguồn này

Nếu bạn đưa đường dẫn kho này cho **Claude Code**, **Codex**, **Antigravity**, **Cursor** hoặc bất kỳ AI assistant nào để tìm hiểu hay đóng góp, hãy bắt đầu theo thứ tự sau:

1. **[`llms.txt`](llms.txt)** — Bản tóm tắt chuẩn hóa tối ưu token cho mọi LLM/AI agent.
2. **[`AGENTS.md`](AGENTS.md)** — Sổ tay kỹ thuật cho AI agent: sơ đồ 62 module, các bất biến Phương án A, ranh giới bảo mật, hướng dẫn chống hồi quy và lệnh test chuẩn.
3. **[`CLAUDE.md`](CLAUDE.md)** — Tóm lược nhanh tự nạp cho Claude Code.
4. **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** — Kiến trúc chi tiết, sơ đồ Mermaid, cấu trúc `~/.traodoi/` và danh mục đầy đủ 62 module + 176 tệp test.
5. **[`docs/CLI-REFERENCE.md`](docs/CLI-REFERENCE.md)** — Tham chiếu đầy đủ tất cả lệnh CLI và metadata `TRAODOI_*`.
6. **[`docs/TIMELINE.md`](docs/TIMELINE.md)** — Toàn bộ quá trình tiến hóa qua 8 giai đoạn (489 commit).

---

## Bản đồ tài liệu dự án

| Tài liệu | Nội dung chính | Đối tượng |
|---|---|---|
| [`README.md`](README.md) | Tổng quan, tính năng `v4.3.1`, bắt đầu nhanh, tích hợp Antigravity | Tất cả |
| [`docs/HUONG-DAN.md`](docs/HUONG-DAN.md) | Hướng dẫn sử dụng đầy đủ từ A–Z (Desktop, Telegram, Rà mù, Khóa phiên, Sync) | Người dùng cuối |
| [`docs/CAI-DAT.md`](docs/CAI-DAT.md) | Hướng dẫn cài đặt & nâng cấp nhanh (Windows & macOS) | Người dùng cuối |
| [`README-MAC.md`](README-MAC.md) | Hướng dẫn chuyên sâu cho macOS Apple Silicon (`v4.3.1`) | Người dùng / Dev macOS |
| [`README-EXE.md`](README-EXE.md) | Build & xác minh gói Windows standalone EXE (Nuitka + NSIS) | Người phát hành Windows |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Kiến trúc chi tiết, sơ đồ Mermaid, cấu trúc đĩa và 62 module | Lập trình viên & AI Agent |
| [`docs/TRAODOI.md`](docs/TRAODOI.md) | Đặc tả giao thức trao đổi, thẩm quyền, Rà mù, Khóa phiên | Lập trình viên & AI Agent |
| [`docs/CLI-REFERENCE.md`](docs/CLI-REFERENCE.md) | Danh mục đầy đủ lệnh CLI & bảng metadata `TRAODOI_*` | Lập trình viên & AI Agent |
| [`docs/TIMELINE.md`](docs/TIMELINE.md) | Lịch sử tiến hóa qua 8 giai đoạn & giải thích các thư mục hồ sơ `docs/` | Tất cả |
| [`CHANGELOG.md`](CHANGELOG.md) | Nhật ký thay đổi chi tiết từng phiên bản (`v1.0.1` → `v4.3.1`) | Tất cả |
| [`AGENTS.md`](AGENTS.md) / [`CLAUDE.md`](CLAUDE.md) / [`llms.txt`](llms.txt) | Bộ tài liệu nạp ngữ cảnh chuẩn cho AI Agent | AI Agent |
| [`docs/RELEASING.md`](docs/RELEASING.md) | Quy trình đóng gói & phát hành Windows/macOS công khai | Maintainer |
| [`claude_tele/README.md`](claude_tele/README.md) | Công cụ gương Telegram độc lập cho Claude Code | Người dùng ClaudeTele |

---

## Tóm tắt quá trình tiến hóa (`v1.0` → `v4.3.1`)

| Mốc | Thời gian | Điểm nhấn |
|---|---|---|
| **`v1.0.x`** | 09/2026 | Kênh JSONL cục bộ, GUI Tkinter, Windows EXE, Thảo luận chỉ-đọc, CHỐT review lặp, `compose` |
| **`v2.0 – v2.2`** | 10/2026 | Telegram v2, Đính kèm/Clipboard, bỏ trần vòng, `evidence_v1`, `TỰ THẢO LUẬN`, đa dự án thực sự |
| **`v3.0 – v3.2.8`** | 10–11/2026 | Port macOS Apple Silicon (Keychain/AppKit/`fcntl`), sửa lỗi cuộn wake Codex, hợp nhất Windows + macOS |
| **`v4.0.0 – v4.0.10`** | 11/2026 | Mở phiên Desktop mới, TkDND kéo-thả, Dark Mode, Rà độc lập 2/3/N, Tự Start (UIA/AX) + `Bấm ngay`, `[TRAODOI_REARM]`, ngữ cảnh 60K |
| **`v4.1.0 – v4.1.1`** | 11/2026 | 3-Agent với Google Antigravity, 4 nhóm, Phương án A `*_v2`, `Tạm vắng`, 7 bản vá macOS |
| **`Sync r4.3 – r4.4`** | 11–12/2026 | TraoDoi Sync đa máy: VPS Hub v2 (SSH forced-command), `active_host` lease, Google Drive `rclone`, quét bí mật/PII |
| **`v4.2.0 – v4.2.2`** | 12/2026 | Rà mù Commit–Reveal (SHA-256 + `PreToolUse`/`agy-hook`), `disagreement_matrix`, 3 phanh chống xoáy review, vá treo launch 600s |
| **`v4.3.0 – v4.3.1`** | 12/2026 | Khóa phiên nhận tin từng mô hình, Capture-then-Lock 90s, khám phá phiên native chỉ-đọc, tối ưu SQLite & Dark Mode |

Chi tiết toàn bộ quá trình xem tại **[docs/TIMELINE.md](docs/TIMELINE.md)** và **[CHANGELOG.md](CHANGELOG.md)**.

---

## Kiểm thử

> **Quy tắc bắt buộc:** Tuyệt đối không chạy kiểm thử trên `~/.traodoi` thật; mọi test dùng thư mục tạm cô lập và kho bí mật trong bộ nhớ (`telegram_test_secrets.py`).

- **macOS (khuyến nghị, có watchdog timeout từng test):**
  ```sh
  /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py
  ```
- **Windows:**
  ```powershell
  python -B -m unittest discover -p "test_*.py"
  ```
- **Kiểm tra runtime Windows EXE sau khi cài:**
  ```powershell
  $app = Join-Path $env:LOCALAPPDATA 'TraoDoi\app'
  & (Join-Path $app 'TraoDoi.exe') --exe-verify-runtime $app
  ```

---

## Bảo mật, Quyền riêng tư & Bản quyền

- **Lưu trữ thuần cục bộ:** Lịch sử hội thoại (`~/.traodoi/threads/`), khóa phiên (`session_locks/`), và cấu hình kết nối nằm trên máy của bạn. Không gửi dữ liệu lên máy chủ ngoài trừ khi bạn chủ động bật Telegram bot riêng hoặc TraoDoi Sync với VPS/Google Drive của chính bạn.
- **Không lưu bí mật dạng bản rõ:** Token Telegram được mã hóa bằng DPAPI (Windows) hoặc Login Keychain (macOS); TraoDoi Sync tự động quét chặn token/API key/private key trước khi bàn giao.
- **Bản quyền & thư viện bên thứ ba:**
  - `© 2026 NDT — cho các phần do NDT phát triển.`
  - Thông tin giấy phép các thành phần bên thứ ba đi kèm (như TkDND và runtime đóng gói) nằm đầy đủ trong [`THIRD-PARTY-NOTICES.txt`](THIRD-PARTY-NOTICES.txt).
  - Liên hệ tác giả: [Facebook nguyenduytam3397](https://www.facebook.com/nguyenduytam3397).
