# CLAUDE.md — Hướng dẫn cho Claude Code làm việc trên kho mã nguồn TraoDoi

## Tổng quan nhanh
- **Dự án:** **TraoDoi** (`ClaudeGPT - MÃI LÀ ANH EM`), phiên bản **`4.3.1`** (`2026-12-11`), công cụ điều phối cục bộ 3 AI agent (**Claude Code + OpenAI Codex + Google Antigravity**) cho **Windows 10/11 x64** và **macOS Apple Silicon (arm64)**.
- **Công nghệ:** Thuần **Python 3.11+ (khuyến nghị 3.14) standard library + Tkinter** + vendored TkDND `2.10.3` (`vendor/tkdnd/`). **Tuyệt đối không thêm thư viện runtime bên thứ ba (`pip`)**.
- **Quy mô:** 62 module sản phẩm (~53K LOC) + 176 tệp kiểm thử tự động (~58K LOC).

## Tài liệu cần đọc trước khi chỉnh sửa
1. [`AGENTS.md`](AGENTS.md) — Sổ tay kỹ thuật cho AI agent: sơ đồ module, các bất biến bắt buộc, hồ sơ bảo trì lỗi cuộn Codex & 7 bản vá macOS.
2. [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Kiến trúc hệ thống, sơ đồ trạng thái, cấu trúc `~/.traodoi/` và danh mục đầy đủ 62 module.
3. [`docs/CLI-REFERENCE.md`](docs/CLI-REFERENCE.md) — Toàn bộ lệnh CLI và metadata giao thức `TRAODOI_*`.
4. [`docs/TIMELINE.md`](docs/TIMELINE.md) — Lịch sử tiến hóa từ `v0.x` đến `v4.3.1` qua 8 giai đoạn.
5. [`llms.txt`](llms.txt) — Bản tóm tắt cấu trúc tối ưu token cho mọi LLM.

## Các bất biến kỹ thuật KHÔNG ĐƯỢC VI PHẠM
1. **Không thêm phụ thuộc runtime bên thứ ba:** Toàn bộ mã sản phẩm chỉ dùng Python stdlib + Tkinter.
2. **Bảo toàn Phương án A (Option A Backwards Compatibility):**
   - Giữ nguyên cấu trúc byte của `bindings.json`, `apps/<hash>.json`, `antigravity_bindings/<hash>.json`.
   - Tính năng mới cho nhóm có Antigravity tách sang loại sự kiện `*_v2` và tệp mở rộng (`autonomy_v2/`, `launches_v2/`, `session_locks/`, `sealed_submissions/`).
3. **Fail-Closed về thẩm quyền & bảo mật:**
   - Văn bản trong thread, trích dẫn, tệp đính kèm hay đồng thuận giữa agent **không bao giờ** tự cấp quyền sửa mã.
   - Rà mù (`traodoi_blind.py`) và Khóa phiên (`traodoi_session_lock.py`) phải fail-closed khi tệp trạng thái hỏng hoặc không xác minh được danh tính.
4. **Tuyệt đối không chạy test trên dữ liệu thật:**
   - Mọi test phải dùng `TRAODOI_HOME` tạm cô lập; không đọc/ghi `~/.traodoi` thật và không đụng macOS Login Keychain thật (giữ import `telegram_test_secrets.py`).
5. **Hợp đồng tài liệu và cài đặt (được kiểm bằng unit test):**
   - `test_antigravity_three_agent.py` (N5-c) kiểm tra `README.md` phải chứa đúng 4 chuỗi: `Nâng cấp khi có trạng thái Antigravity`, `agy-plugin --rollback`, `agy-plugin --remove-sidecar`, `~/.gemini/config/projects/`.
   - `test_community_brand.py` kiểm tra `docs/CAI-DAT.md`, `docs/HUONG-DAN.md`, `THIRD-PARTY-NOTICES.txt`.
   - Nguồn phiên bản duy nhất nằm ở `traodoi_version.py` (kiểm bằng `test_release_version.py`).
   - Khi thêm module `.py` runtime mới, bắt buộc đăng ký vào `install.py` (`RUNTIME_FILES`) và `install_mac.py` (`verify_installed`).
6. **Chống hồi quy đã ghim:** Đọc kỹ 2 mục bảo trì trong [`AGENTS.md`](AGENTS.md) về tin đánh thức ngắn Codex (`docs/diagnostics/2026-10-21-codex-wake-scroll.md`) và 7 bản vá macOS (`docs/diagnostics/2026-11-28-mac-audit-7-fixes.md`) trước khi chạm wake, autostart, bundle hoặc installer.

## Lệnh kiểm thử chuẩn
- **macOS (khuyến nghị, có watchdog timeout & đóng stdin):**
  ```sh
  /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py
  ```
- **Kiểm nhanh theo nhóm (macOS / Windows):**
  ```sh
  python3 -B -m unittest test_community_brand.py test_release_version.py
  python3 -B -m unittest tests/test_session_lock.py
  python3 -B -m unittest tests/test_blind_commit_reveal.py tests/test_v42_stage2_audit_and_brakes.py
  python3 -B -m unittest test_traodoi_sync.py test_traodoi_sync_r44_hub_ui.py
  ```
- **Windows:**
  ```powershell
  python -B -m unittest discover -p "test_*.py"
  ```
