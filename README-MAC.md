# TraoDoi (`ClaudeGPT - MÃI LÀ ANH EM`) cho macOS — v4.3.1

Bản **`4.3.1`** (`2026-12-11`) dùng chung một mã nguồn thống nhất giữa **macOS Apple Silicon (arm64)** và **Windows 10/11 x64** trên kho công khai <https://github.com/nguyenduytamgithub/traodoi>.

---

## Điểm nổi bật trên macOS (`v4.1.0 → v4.3.1`)

- **Phối hợp 3 AI Agent (`v4.1.0 – v4.1.1`):** Hỗ trợ đầy đủ **Claude Code**, **OpenAI Codex** và **Google Antigravity** (4 nhóm lựa chọn, công tắc **Tạm vắng**, nút **Bật Antigravity (toàn quyền)** / **Gỡ khỏi dự án** trực tiếp trên cửa sổ Desktop).
- **Rà mù Commit–Reveal & 3 Phanh chống xoáy (`v4.2.0 – v4.2.2`):** Chế độ `Ẩn nhau (peer_blind)` / `Mù toàn phần (strict_blind)` với niêm phong `SHA-256`, rào cô lập `PreToolUse` / `agy-hook`, `disagreement_matrix`, nút **Mở sớm**, trần vòng review tự động (`+2 vòng` / `Chấp nhận & Dừng`), cổng hội tụ `[BLOCKER P0/P1]` và cảnh báo phình diff `CHURN_WARNING`, kèm vá treo mở phiên 600s và tự thoát `agy-sidecar` khi nâng cấp runtime.
- **Khóa phiên nhận tin theo từng mô hình (`v4.3.0 – v4.3.1`, nghiệm thu macOS trước):** Nút **`KHÓA PHIÊN`** trên Desktop + CLI `traodoi session-lock`, hỗ trợ 3 cách khóa (**Khóa phiên đang nối**, **Capture-then-Lock 90s** đã chuẩn hóa mốc giây nguyên cho Antigravity, **Chọn từ danh sách phiên native** đọc chỉ-đọc Claude Desktop/CLI, Codex SQLite/rollout và Antigravity `conversation_summaries.db`), tự điền lại tên hiển thị phiên và tối ưu Dark Mode.
- **Đồng bộ đa máy TraoDoi Sync R44:** Nút **`ĐỒNG BỘ`** và CLI `traodoi sync` đồng bộ dự án/tài liệu/lịch sử chỉ-đọc giữa MacBook và Windows qua VPS Hub v2 (SSH forced-command) + Google Drive (`rclone`), khóa quyền ghi `active_host` và quét bí mật/PII tự động.
- **Tự Start & Rà độc lập Mức 2/3/N (`v4.0.5 – v4.0.9`):** Xác định app đang ở trước bằng LaunchServices (`lsappinfo`) + Accessibility (`AXUIElement`), tạm bật `AXManualAccessibility` cho đúng một lần bấm rồi hoàn nguyên, hỗ trợ **`Bấm ngay`** có rào an toàn, giữ nguyên 7 bản vá thực địa cho macOS hiện đại + Python `3.14` ([`docs/diagnostics/2026-11-28-mac-audit-7-fixes.md`](docs/diagnostics/2026-11-28-mac-audit-7-fixes.md)).
- **Ngân sách ngữ cảnh 60.000 ký tự (`v4.0.9`)** khi kết nối phiên mới và **tin đánh thức Codex ngắn theo SHA-256** chống lỗi giật cuộn ([`docs/diagnostics/2026-10-21-codex-wake-scroll.md`](docs/diagnostics/2026-10-21-codex-wake-scroll.md)).

---

## Yêu cầu hệ thống

- **Mac Apple Silicon** (arm64).
- **Python `3.14` bản chính thức từ python.org** có Tk 9 tại:
  `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`
  *(Python 3.9 mặc định của hệ thống và Python cài qua Homebrew thiếu `_tkinter` không dùng được.)*
- Đã cài và đăng nhập các công cụ AI bạn muốn phối hợp:
  - **Claude.app / Claude Code** (phiên Claude chính nên ở đúng thư mục dự án gốc, `This computer`, tắt Worktree khi dùng Rà độc lập nhiều đợt).
  - **ChatGPT.app / Codex Desktop** (Codex CLI nằm trong `ChatGPT.app/Contents/Resources/codex-cli/bin/codex`; nếu chat Codex chưa nạp, mở đúng chat để nhận tin).
  - **Google Antigravity** (tùy chọn cho nhóm 3 bên).

---

## Cài đặt & Cập nhật

### Cách 1 — Cài trực tiếp từ mã nguồn (`v4.3.1` mới nhất)

```sh
git clone https://github.com/nguyenduytamgithub/traodoi.git
cd traodoi
./INSTALL-MAC.command
```

### Cách 2 — Cài từ gói Release ZIP (nếu tải từ GitHub Releases)

Tải gói `TraoDoi-<version>-macOS-arm64-<sha>.zip` và `SHA256SUMS` từ <https://github.com/nguyenduytamgithub/traodoi/releases>, kiểm tra `SHA-256` trước khi giải nén:

```sh
grep 'macOS.*\.zip$' SHA256SUMS | shasum -a 256 -c -   # phải in OK
ditto -x -k TraoDoi-<version>-macOS-arm64-<sha>.zip ~/Downloads/TraoDoi-install
~/Downloads/TraoDoi-install/TraoDoi-<version>-macOS-arm64/INSTALL-MAC.command
```

> **Lưu ý:** `git pull` chỉ cập nhật thư mục mã nguồn, không tự cập nhật runtime đang chạy. Muốn áp dụng mã mới, chạy lại `./INSTALL-MAC.command` rồi đóng và mở lại các cửa sổ TraoDoi đang chạy.

### Trình cài đặt thực hiện những gì?
1. Kiểm tra Python.org 3.14 + Tk 9, Codex CLI và tính toàn vẹn gói (nếu có `build-manifest.json`).
2. Sao lưu `~/.claude/settings.json` và `~/.codex/AGENTS.md` vào `~/.traodoi/backups/`.
3. Cài đặt runtime vào `~/Library/Application Support/TraoDoi/app` (kèm `install-manifest.json` và kiểm chứng `verify_installed`).
4. Ghép hook Claude và khối chỉ dẫn Codex (idempotent — chạy lại nhiều lần không tạo hook trùng, giữ nguyên cấu hình khác của bạn).
5. Tạo ứng dụng mở tại `~/Applications/ClaudeGPT - MÃI LÀ ANH EM.app` và liên kết trên Desktop.

### Thiết lập một lần sau khi cài
- Mở ứng dụng **ClaudeGPT - MÃI LÀ ANH EM**, chọn thư mục dự án.
- Mở phiên Claude chính đúng thư mục gốc của dự án và gửi 1 câu chào để gắn kết nối.
- Nếu muốn dùng **Tự Start** cho Rà độc lập / Việc mới mở phiên mới: cấp quyền **Trợ năng (Accessibility)** cho trình Python đang chạy TraoDoi trong *System Settings → Privacy & Security → Accessibility* (quyền của Claude.app không thay thế quyền này).

### Lỗi điều kiện thường gặp khi cài
- `Python ... thiếu Tk hoặc thấp hơn 3.11`: cài Python `3.14` từ [python.org](https://www.python.org/downloads/macos/).
- `Không tìm thấy Codex CLI (ChatGPT.app)`: cài hoặc mở ChatGPT/Codex ít nhất một lần.
- `Đã có ứng dụng khác tại ...`: đổi tên ứng dụng trùng tên trong `~/Applications`.
- Gói sai hash hoặc thiếu tệp: tải lại gói và kiểm tra `SHA-256`.

### Đóng gói ứng viên macOS (cho người phát hành)
```sh
# Gói ZIP ứng viên từ checkout sạch
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 build_mac.py \
  --repo <clean-checkout> --commit <full-sha> --version 4.3.1 --output <output-dir>

# Hoặc đóng gói .app tự chứa arm64
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 build_mac_app.py --help
```

---

## Mở nhiều dự án & Khác biệt trên macOS

- **Đa dự án:** Bấm **MỞ DỰ ÁN KHÁC…** để mở cửa sổ riêng cho từng dự án. Bấm lại biểu tượng ứng dụng trên Dock/Desktop chỉ đưa cửa sổ hiện có lên trước; mỗi dự án giữ lịch sử, kết nối, khóa phiên và cảnh báo riêng.
- **Định danh đường dẫn APFS:** Chuẩn hóa theo tên thật lưu trên đĩa (`F_GETPATH`), nên đường dẫn khác chữ hoa/thường trên APFS vẫn cùng một kênh.
- **Clipboard & Kéo-thả:** Dán ảnh/tệp bằng **`Cmd+V`** (qua `AppKit`); kéo-thả tệp native bằng vendored TkDND `2.10.3` (launcher chạy arm64 trên Apple Silicon).
- **Bảo mật Telegram:** Token lưu trong **macOS Login Keychain** (`Security.framework`); tệp cấu hình chỉ giữ tên mục Keychain.
- **Lệnh sinh sẵn cho agent:** Là lệnh **POSIX shell** đã quote sẵn; agent chạy nguyên văn 1 lần, không chỉnh sửa.
- **Thư mục dữ liệu:** Lịch sử nằm tại `~/.traodoi` (hoặc `$TRAODOI_HOME`), độc lập giữa các máy (dùng **TraoDoi Sync** khi muốn bàn giao dự án giữa MacBook và Windows).

---

## Gỡ tích hợp

```sh
./INSTALL-MAC.command --uninstall
```

Gỡ sạch hook Claude, khối chỉ dẫn Codex, ứng dụng mở trong `~/Applications` và thư mục runtime. **Dữ liệu lịch sử trong `~/.traodoi` được giữ nguyên.**

---

## Kiểm thử trên macOS

```sh
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py
```

Runner đóng stdin và gắn watchdog cho từng bài kiểm thử (`TRAODOI_TEST_TIMEOUT`, mặc định `120` giây; quá giờ in stack trace và thoát mã `3`). Unit test không bao giờ đụng `~/.traodoi` thật hay Login Keychain thật. Hai bài kiểm tra môi trường thật cần bật riêng:
- `TRAODOI_TEST_CASE_SENSITIVE_VOLUME=1`: tạo và gắn tạm ảnh đĩa APFS phân biệt hoa thường rồi tháo ra.
- `TRAODOI_TEST_KEYCHAIN=1`: ghi/đọc/xóa mục `TraoDoi Telegram Test` (phải chạy trong phiên GUI đăng nhập; phiên SSH bị macOS chặn mã `-25308`).
