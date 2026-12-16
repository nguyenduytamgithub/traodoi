# Quy trình đóng gói & phát hành TraoDoi (`v4.3.1`)

Tài liệu này mô tả quy trình cập nhật danh tính phiên bản, đóng gói bộ cài **Windows x64** và **macOS arm64**, kiểm thử nghiệm thu và công bố **GitHub Releases** trên kho công khai <https://github.com/nguyenduytamgithub/traodoi>.

---

## 1. Chính sách công khai hiện hành

- **Kho chính công khai:** `nguyenduytamgithub/traodoi` là kho **public** chứa đầy đủ mã nguồn thống nhất cho Windows & macOS, bộ kiểm thử tự động, tài liệu người dùng/kỹ thuật và GitHub Releases theo tag `vX.Y.Z`.
- **Ghi chú lịch sử (trước thời điểm mở public):** Trong các mốc `0.x` – `4.0.x`, dự án từng duy trì mô hình phân tách kho tải riêng (`traodoi-download`, `traodoi-demo-download`, `claudegpt-demo-exe`). Các biên nhận và tài liệu lưu trữ trong `docs/receipts/` và `docs/releases/` vẫn giữ nguyên ghi chép gốc tại thời điểm đó để bảo toàn lịch sử kiểm toán, không cần chỉnh sửa ngược.
- **Bảo mật khi phát hành:** Tuyệt đối không đưa token Telegram, khóa SSH, bí mật API, nhật ký cá nhân, hay thư mục `build/`, `dist/`, `.local-test/` vào Git hoặc gói phát hành.

---

## 2. Danh tính phiên bản (một nguồn duy nhất)

1. Chỉ chỉnh sửa `VERSION`, `RELEASE_DATE` và `RELEASE_NOTES` tại **`traodoi_version.py`** (không hardcode số phiên bản độc lập ở giao diện, `TraoDoi.nsi` hay script build).
2. Cập nhật **`CHANGELOG.md`** và các tài liệu liên quan (`README.md`, `README-MAC.md`, `README-EXE.md`, `AGENTS.md`, `llms.txt`).
3. Xác minh bằng unit test:
   ```sh
   python3 -B -m unittest test_release_version.py test_community_brand.py
   ```
4. **Quy tắc bất biến:** Một bản phát hành đã công bố phải giữ nguyên byte gói cài và `SHA256SUMS`; nếu biên dịch lại sinh byte khác, bắt buộc tăng số phiên bản trước khi công bố.

---

## 3. Đóng gói & Kiểm tra bản Windows x64 (`TraoDoi-Setup.exe`)

- **Toolchain chuẩn:** Python `3.14` x64, Nuitka `4.2.1`, Zig `0.16.0`, NSIS `3.12` (xem chi tiết tại [`README-EXE.md`](../README-EXE.md)).
- **Điều kiện tiên quyết:** Build **chỉ chạy trên checkout sạch**; `build_exe.py` tự ghi đầy đủ `source_sha`, `platform`, `architecture`, `build_id` và hash từng tệp vào `runtime-manifest.json` và dừng ngay nếu working tree bẩn.

```powershell
# 1. Chạy toàn bộ bộ kiểm thử tự động trên Windows
python -B -m unittest discover -p "test_*.py"

# 2. Biên dịch runtime standalone (TraoDoi.exe + TraoDoi-GUI.exe) & đóng gói Setup
python -B build_exe.py --makensis "C:\Tools\NSIS\Bin\makensis.exe"

# 3. Xác minh runtime & quét Microsoft Defender
& .\build\exe\TraoDoi.dist\TraoDoi.exe --exe-verify-runtime .\build\exe\TraoDoi.dist
& "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" -Scan -ScanType 3 `
  -File .\dist\exe\TraoDoi-Setup.exe -DisableRemediation
```

- **Kiểm tra nghiệm thu trước phát hành (trong hồ sơ cô lập `USERPROFILE` / `LOCALAPPDATA` / `TRAODOI_HOME` tạm):**
  - Cài mới, cài lại cùng build, nâng cấp từ bản cũ, chặn hạ bản thấp hơn, xác nhận/hủy cài, rollback sạch khi lỗi.
  - Xác minh chạy thật `TraoDoi.exe` dưới Windows ConPTY (giữ cả stdout và stderr) và đối chiếu đường dẫn dữ liệu Claude (`%LOCALAPPDATA%\Claude-Data`) cho tính năng Khóa phiên `v4.3+`.
- **Công bố cục bộ vào kho phát hành bất biến (tùy chọn):**
  ```powershell
  python -B release_exe.py --setup "dist\exe\TraoDoi-Setup.exe" --runtime "build\exe\TraoDoi.dist" --report "build\exe\compilation-report.xml" --root "<release-root>"
  ```

---

## 4. Đóng gói & Kiểm tra bản macOS Apple Silicon (arm64)

- **Yêu cầu:** Python `3.14` bản chính thức từ python.org (`/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`) có Tk 9.

```sh
# 1. Chạy toàn bộ bộ kiểm thử macOS (watchdog + đóng stdin)
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py

# 2. Đóng gói ZIP ứng viên từ checkout sạch kèm build-manifest.json
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B build_mac.py \
  --repo "<clean-checkout>" --commit "$(git rev-parse HEAD)" --version "<X.Y.Z>" --output "<output-dir>"
```

- Kiểm tra cài đặt sạch bằng `./INSTALL-MAC.command`, đối chiếu `install-manifest.json` (`version`, `source_sha`, `build_id`) và xác minh 7 bản vá macOS (`docs/diagnostics/2026-11-28-mac-audit-7-fixes.md`).

---

## 5. Công bố GitHub Release công khai

1. Đảm bảo `main` đã đẩy commit sạch (`git push origin main`, không force-push) và gắn tag `v<X.Y.Z>` trỏ đúng commit trên `main`.
2. Đính kèm đầy đủ các tệp đã kiểm chứng vào Release `v<X.Y.Z>`:
   - `TraoDoi-Setup.exe` + `TraoDoi-Setup.build.json` + `runtime-manifest.json` (Windows x64);
   - `TraoDoi-<X.Y.Z>-macOS-arm64-<sha7>.zip` + `build-manifest.json` (macOS arm64);
   - `SHA256SUMS` bao phủ tất cả gói phát hành.
3. Tải lại asset từ Release công khai và kiểm tra khớp `SHA-256` với bản đã nghiệm thu.
4. Danh sách tài liệu đi kèm bộ cài Windows (`build_exe.py`) luôn giữ đúng 3 tệp: `docs/CAI-DAT.md`, `docs/HUONG-DAN.md`, `THIRD-PARTY-NOTICES.txt` (được khóa bởi `test_community_brand.py`).
