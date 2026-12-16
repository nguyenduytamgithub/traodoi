# TraoDoi Windows EXE (`v4.3.1`)

Gói cài đặt độc lập cho **Windows 10/11 x64**, cài theo tài khoản người dùng hiện tại và **không yêu cầu cài Python** trên máy nhận. Mã nguồn trên nhánh `main` (`v4.3.1`, bao gồm đầy đủ 3-Agent Antigravity, Rà mù Commit–Reveal, 3 Phanh chống xoáy, TraoDoi Sync R44 và Khóa phiên `traodoi_session_lock*.py` / `traodoi_sessions.py`) sẵn sàng biên dịch bằng **CPython 3.14 x64 + Nuitka 4.2.1 + Zig 0.16.0** và đóng gói bộ cài bằng **NSIS 3.12**.

> **Trạng thái kho:** Kho <https://github.com/nguyenduytamgithub/traodoi> đã mở **public**. Các gói Windows dựng sẵn đến `v4.0.3` nằm tại mục Releases; từ `v4.1.0` đến `v4.3.1` người dùng có thể cài từ nguồn (`INSTALL.cmd`) hoặc tự biên dịch `TraoDoi-Setup.exe` theo đúng quy trình bên dưới (Nuitka tự kéo các module mới qua import tĩnh trong `traodoi.py` và `traodoi_bridge.py`).

---

## Build từ mã nguồn sạch

Tạo một virtual environment riêng ngoài repository, rồi cài đúng công cụ biên dịch:

```powershell
py -3.14 -m venv "$env:TEMP\traodoi-exe-toolchain\py314"
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" -m pip install --disable-pip-version-check -r .\requirements-build.txt
$env:NUITKA_CACHE_DIR = "$env:TEMP\traodoi-exe-toolchain\nuitka-cache"
$env:PIP_CACHE_DIR = "$env:TEMP\traodoi-exe-toolchain\pip-cache"
$env:PATH = "$env:TEMP\traodoi-exe-toolchain\py314\Lib\site-packages\ziglang;" + $env:PATH
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" .\build_exe.py --runtime-only
```

Build hoàn chỉnh tạo `TraoDoi-Setup.exe` (truyền đường dẫn NSIS 3.12 nếu không có trong `PATH`):

```powershell
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" .\build_exe.py `
  --makensis "$env:TEMP\traodoi-exe-toolchain\nsis-3.12-portable\nsis-3.12\makensis.exe"
```

### Kiến trúc hai launcher & kiểm chứng nguyên vẹn

Lệnh Nuitka do `build_exe.py` sinh luôn dùng `--mode=standalone`, plugin `tk-inter`, Zig, `no_docstrings`, báo cáo XML ngoài runtime và **không dùng onefile hay PyInstaller**. Quá trình build tạo 2 launcher dùng chung support tree:

- **`TraoDoi.exe`** (`--windows-console-mode=force`): shell chờ CLI kết thúc thật sự, nên `join`/`read` không mất output dưới Windows ConPTY.
- **`TraoDoi-GUI.exe`** (`--windows-console-mode=disable`): shortcut Desktop gọi thẳng launcher này nên Windows Terminal không bật cửa sổ console đen.

Build chỉ ghép launcher GUI vào runtime chính khi tên và hash mọi support file của hai bản trùng tuyệt đối. Mỗi lần gọi Nuitka dùng hai cache Zig riêng dưới `BUILD_ROOT/zig-cache-*` (tránh lỗi Zig 0.16 tái sử dụng nhầm object C23 `#embed`). Sau khi ghi `runtime-manifest.json`, build chạy `--exe-verify-runtime` trên cả hai launcher và chỉ tạo Setup khi cả hai trả mã `0`.

---

## Hồ sơ toolchain đã kiểm chứng

- **Python 3.14.5 x64 + Nuitka 4.2.1** trong virtual environment riêng (`$toolRoot` ~47.4 MB).
- **Zig 0.16.0** từ gói `ziglang` trên PyPI — wheel Windows x64 SHA-256:
  `089A16A4EB5A2F45151993342F8FABAD24FF1A0723DC146642895C29208A3939`.
- **Dependency Walker** do Nuitka lấy từ `https://dependencywalker.com` — ZIP SHA-256:
  `35DB68A613874A2E8C1422EB0EA7861F825FC71717D46DABF1F249CE9634B4F1`.
- **NSIS 3.12 portable** từ trang phát hành chính thức SourceForge — ZIP SHA-256:
  `56581F90DB321581C5381193D796FFFCF2D24B2F8FED2160A6C6A3BAA67F2C4F`.
- Kích thước đỉnh đo được sau cache biên dịch là ~1.12 GB; không công cụ nào được cài system-wide hay thêm vào `PATH` toàn máy.

---

## Kiểm tra, Chẩn đoán & Hành vi của Setup

`python -B -m unittest` kiểm tra hợp đồng nguồn, cursor, build và installer nhưng không tự tạo Windows ConPTY. Khi kiểm chứng lỗi output dưới PTY cần chạy trực tiếp `TraoDoi.exe` thật:

```powershell
& .\build\exe\TraoDoi.dist\TraoDoi.exe --help
& .\build\exe\TraoDoi.dist\TraoDoi.exe --exe-verify-runtime .\build\exe\TraoDoi.dist
& "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" -Scan -ScanType 3 `
  -File .\dist\exe\TraoDoi-Setup.exe -DisableRemediation
```

- **Nâng cấp giao dịch an toàn (`v4.0.10+`):** Setup xác minh đúng cửa sổ đang chạy của cùng bản cài, gửi `WM_CLOSE` đóng bình thường, chờ worker Telegram nhả khóa (tối đa 75 giây), thay runtime qua staging rồi mở lại các dự án vừa đóng. Cài cùng build giữ nguyên cửa sổ đang hoạt động; các phiên Claude/Codex và listener đang chạy được giữ nguyên.
- **Đường dẫn mặc định:** Runtime tại `%LOCALAPPDATA%\TraoDoi\app`; lịch sử và cấu hình tại `%USERPROFILE%\.traodoi`.
- **Khôi phục khi lỗi:** Chỉ hoàn tác các byte runtime/cấu hình do chính lần cài đó ghi nếu chưa bị sửa đổi đồng thời; nếu phát hiện sửa đổi song song thì giữ dữ liệu + backup và báo rõ chưa hoàn tất.
- **Lưu ý chữ ký số:** Bộ cài chưa có chứng chỉ ký số thương mại nên Windows SmartScreen có thể hiển thị cảnh báo uy tín; cảnh báo unsigned khác với phát hiện malware (kết quả quét Defender được ghi tách riêng).
- **Lưu ý khi nâng cấp từ `v4.0.x` lên `v4.3.1` trên Windows:** Khi build và nghiệm thu `v4.3.1` trên Windows, nhớ kiểm tra thêm đường dẫn `%LOCALAPPDATA%\Claude-Data` và nút **Mở đúng chat Claude** của tính năng Khóa phiên (`traodoi_sessions.py`).

---

## Kết quả nghiệm thu nền tảng đã xác minh

- Runtime tách khỏi mã nguồn: `--help`, `--exe-verify-runtime`, tạo thread, bind, post trả `0`; hook wake trả đúng `2` và gọi thẳng `TraoDoi.exe`.
- CLI có PE subsystem `WINDOWS_CUI`, GUI có `WINDOWS_GUI`; shortcut chỉ mở cửa sổ Tk mà không tạo tab console đen.
- Setup trong hồ sơ cô lập (không có Python trên `PATH`): cài mới `0`, cài lại cùng build `0`, nâng cấp từ hook Python/EXE cũ giữ đúng một nhóm hook cho mỗi event và một khối Codex; config hỏng hoặc sửa 1 byte runtime bị chặn với mã `1`.
- NSIS 3.12 đọc `TraoDoi.nsi` ở chế độ `UTF8` hiển thị tiếng Việt có dấu chuẩn.
- Microsoft Defender CLI báo `0` (`found no threats`) cho runtime và Setup.

---

## Dọn thư mục toolchain tạm (an toàn)

Toolchain tạm chỉ đặt tại `%TEMP%\traodoi-exe-toolchain`. Luôn kiểm tra đường dẫn tuyệt đối trước khi xóa:

```powershell
$toolRoot = (Resolve-Path -LiteralPath "$env:TEMP\traodoi-exe-toolchain").Path
$expected = [System.IO.Path]::GetFullPath("$env:TEMP\traodoi-exe-toolchain")
if ($toolRoot -ne $expected) { throw "Từ chối xóa sai toolchain: $toolRoot" }
Remove-Item -LiteralPath $toolRoot -Recurse -Force
```
