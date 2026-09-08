# ClaudeGPT - MÃI LÀ ANH EM — Windows EXE

Gói riêng cho Windows 10/11 x64, cài theo người dùng và không yêu cầu Python ở
máy nhận. Runtime được biên dịch bằng CPython 3.14 x64 và Nuitka 4.2.1; Setup
dùng NSIS 3.12. Tên hiển thị lấy từ `traodoi_brand.DISPLAY_NAME`; metadata và
thông báo cài đặt ghi NDT cho phần do NDT phát triển.

Giữ nguyên tên kỹ thuật `TraoDoi.exe`, `TraoDoi-GUI.exe`, `TraoDoi-Setup.exe`,
product `TraoDoi` trong manifest, thư mục `TraoDoi/app`, `.traodoi` và giao thức
`TRAODOI_*`. Shortcut mới mang tên **ClaudeGPT - MÃI LÀ ANH EM** và trỏ tới GUI
launcher. Installer chỉ dọn shortcut `TraoDoi.lnk` cũ sau khi kiểm đúng target,
arguments và working directory; bản không xác định hoặc đã đổi được giữ lại.

## Build

Dùng môi trường build cô lập đã kiểm tra, hoặc tạo một virtual environment riêng
ngoài repository, rồi cài đúng dependency. `requirements-build.txt` pin
`Nuitka==4.2.1` và `cryptography==49.0.0`; không tự nâng phiên bản khi đóng gói.

```powershell
py -3.14 -m venv "$env:TEMP\traodoi-exe-toolchain\py314"
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" -m pip install --disable-pip-version-check -r .\requirements-build.txt
$env:NUITKA_CACHE_DIR = "$env:TEMP\traodoi-exe-toolchain\nuitka-cache"
$env:PIP_CACHE_DIR = "$env:TEMP\traodoi-exe-toolchain\pip-cache"
$env:PATH = "$env:TEMP\traodoi-exe-toolchain\py314\Lib\site-packages\ziglang;" + $env:PATH
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" .\build_exe.py --runtime-only
```

Build hoàn chỉnh truyền đường dẫn NSIS 3.12 nếu nó không có trong `PATH`:

```powershell
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" .\build_exe.py `
  --makensis "$env:TEMP\traodoi-exe-toolchain\nsis-3.12-portable\nsis-3.12\makensis.exe"
```

Lệnh Nuitka do `build_exe.py` sinh luôn dùng `--mode=standalone`, plugin
`tk-inter`, Zig, `no_docstrings`, báo cáo XML ngoài runtime và không dùng
onefile hay PyInstaller. Build tạo hai launcher dùng chung support tree:

- `TraoDoi.exe` dùng `--windows-console-mode=force` để shell chờ CLI thật sự
  kết thúc, nên `join/read` không mất output dưới PTY.
- `TraoDoi-GUI.exe` dùng `--windows-console-mode=disable`; shortcut desktop gọi
  thẳng launcher này nên Windows Terminal không tạo tab console đen.

Build chỉ ghép launcher GUI vào runtime chính khi tên và hash của mọi support
file ở hai bản trùng tuyệt đối. Sau đó build thêm hai tài liệu dành cho khách
trước khi tạo build ID và manifest; manifest cuối cùng bao phủ cả hai executable
và các tài liệu này.

Danh sách module dùng chung nằm ở `install.RUNTIME_FILES`, gồm runtime cũ và
`traodoi_access`, `traodoi_windows`, `traodoi_license`, `traodoi_lifetime`,
`traodoi_meter`, `traodoi_keys`, `traodoi_runtime`, `traodoi_public_key`,
`traodoi_brand`, `traodoi_help`, `traodoi_dialogs`, `traodoi_gui_license`.
Nuitka nhận danh sách include tường minh và module Ed25519 của cryptography.
`traodoi_public_key` chỉ chứa khóa công khai tin cậy đã được chủ phát hành chọn;
app không nhận khóa công khai thay thế từ nội dung key nhập vào.

Hai đầu vào bắt buộc được kiểm tra trước khi gọi Nuitka:

- [docs/CAI-DAT.md](docs/CAI-DAT.md), hướng dẫn khách đọc trước khi cài.
- [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt), giấy phép thư viện.

Cả hai được chép thành `CAI-DAT.md` và `THIRD-PARTY-NOTICES.txt` trong runtime,
được nhúng vào Setup và cài vào thư mục app; bản sao cũng nằm cạnh
`dist/exe/TraoDoi-Setup.exe`. Khi bàn giao, gửi đủ Setup, hai tài liệu và mã SHA-256.
Chỉ hai tài liệu trên thuộc allowlist; không sao chép cả thư mục `docs`.

Quy trình chủ phát hành nằm ở [docs/OWNER-LICENSES.md](docs/OWNER-LICENSES.md).
Tài liệu đó, `tools/issue_license.py`, mọi khóa bí mật và helper `test_*.py`
không thuộc bộ cài khách. Không tạo lại cặp khóa trong quy trình build hoặc cài.

Mỗi lần gọi Nuitka dùng hai cache Zig mới dưới `BUILD_ROOT/zig-cache-*`, kể cả
CLI và GUI của cùng một build. Đã tái hiện Zig 0.16 lấy nhầm object cũ cho C23
`#embed` khi dữ liệu nhúng đổi: manifest vẫn hợp lệ nhưng EXE crash lúc khởi động.
Cache riêng được giữ cùng hồ sơ build; cache dùng chung không bị xóa. Sau khi
ghi manifest, build chạy `--exe-verify-runtime` bằng cả hai launcher thật và chỉ
cho phép tạo Setup khi chúng đều trả `0`.

## Hồ sơ toolchain đã dùng

Các số dung lượng dưới đây là hồ sơ build trước khi bổ sung runtime offline;
không phải dung lượng của bản đóng gói mới.

- Python 3.14.5 x64 và Nuitka 4.2.1 trong virtual environment riêng. Sau bước
  Nuitka, `$toolRoot` chiếm 47.398.541 byte.
- Zig 0.16.0 lấy từ gói `ziglang` trên PyPI. Wheel Windows x64 có SHA-256
  `089A16A4EB5A2F45151993342F8FABAD24FF1A0723DC146642895C29208A3939`;
  sau bước Zig, `$toolRoot` chiếm 608.550.590 byte.
- Dependency Walker do Nuitka lấy từ `https://dependencywalker.com`; ZIP có
  SHA-256 `35DB68A613874A2E8C1422EB0EA7861F825FC71717D46DABF1F249CE9634B4F1`.
- NSIS 3.12 portable lấy từ trang phát hành chính thức SourceForge. ZIP có
  SHA-256 `56581F90DB321581C5381193D796FFFCF2D24B2F8FED2160A6C6A3BAA67F2C4F`;
  sau bước NSIS, `$toolRoot` chiếm 618.177.704 byte.
- Sau cache biên dịch và build chẩn đoán, kích thước cao nhất đã đo là
  1.123.314.117 byte. Không công cụ nào được thêm vào `PATH` hoặc cài system-wide.

Môi trường kiểm tra offline hiện dùng Python 3.14.5, Nuitka 4.2.1,
cryptography 49.0.0 và CFFI 2.1.1. SBOM của wheel cryptography ghi OpenSSL 4.0.1;
Tcl/Tk đi cùng Python là 8.6.15. Notice hiện giữ nguyên văn các license đã thu
thập và inventory Rust từ wheel. Trước phát hành phải đối chiếu cây runtime,
báo cáo Nuitka và các dependency thực sự được nhúng để bổ sung notice còn thiếu;
không coi inventory của môi trường build là bằng chứng đủ cho artifact cuối.

## Kiểm tra và chẩn đoán

`python -m unittest` kiểm tra hợp đồng source, cursor, build và installer nhưng
không tự tạo Windows ConPTY. Khi bàn giao lỗi mất output, phải báo riêng hai loại
bằng chứng: số test tự động và kết quả chạy EXE thật trực tiếp dưới PTY; không
được suy diễn loại thứ hai từ loại thứ nhất.

```powershell
& .\build\exe\TraoDoi.dist\TraoDoi.exe --help
& .\build\exe\TraoDoi.dist\TraoDoi.exe --exe-verify-runtime .\build\exe\TraoDoi.dist
& "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" -Scan -ScanType 3 `
  -File .\dist\exe\TraoDoi-Setup.exe -DisableRemediation
```

Sau mỗi lần cài hoặc cập nhật, phải đóng và mở lại các phiên Claude để hook mới
được nạp. Lịch sử vẫn nằm ở `%USERPROFILE%\.traodoi`; runtime nằm ở
`%LOCALAPPDATA%\TraoDoi\app`.

Sổ dùng thử nằm ngoài app tại `%ProgramData%\NDT\TraoDoi\usage-state.bin` và
`HKCU\Software\NDT\TraoDoi` (`UsageState`). Cài mới/nâng cấp/cài lại runtime không
xóa hai bản này; đổi `TRAODOI_HOME` không tạo sổ dùng thử mới.

Setup chưa được ký số nên Windows SmartScreen có thể hiện cảnh báo uy tín. Cảnh
báo unsigned không được báo cáo như một phát hiện malware; kết quả Defender phải
được ghi riêng.

## Hồ sơ acceptance của bản EXE trước runtime offline

Các kết quả sau được giữ để tham khảo hành vi launcher/installer đã kiểm trước
đây. Chúng chưa xác nhận binary mới có runtime offline, public trust và tên hiển
thị mới; bản mới cần hồ sơ build và acceptance riêng.

- Runtime tách khỏi source: `--help`, verify, tạo thread, bind, post đều trả `0`;
  hook wake trả đúng `2` và lệnh wake gọi thẳng `TraoDoi.exe`.
- CLI có PE subsystem `WINDOWS_CUI`, GUI có `WINDOWS_GUI`. Shortcut chỉ tạo cửa
  sổ Tk `Trao đổi - Claude / Codex`, không gọi PowerShell và không tạo tab
  console riêng.
- Hook đang chờ vẫn hoàn tất sau khi thư mục runtime bị đổi tên; không mất late
  import. Dòng wake giữ đường dẫn lúc tiến trình bắt đầu, phù hợp update thật khi
  runtime mới được promote lại vào đường dẫn `app` chuẩn.
- Setup trong layout người dùng cô lập: cài mới `0`, chạy lại cùng build `0`,
  nâng cấp lần lượt từ hook Python và build EXE trước, giữ đúng một nhóm hook cho
  mỗi event và một marker Codex. PATH của probe không có Python; runtime vẫn verify,
  mở help, tạo thread và lưu đủ phản hồi Claude/Codex. Config hỏng trả `1`, giữ
  nguyên byte và không tạo app; runtime bị sửa một byte cũng verify trả `1`.
- NSIS 3.12 xác nhận đọc `TraoDoi.nsi` ở chế độ `UTF8`; thông báo tiếng Việt không
  còn bị biên dịch từ ACP.
- Microsoft Defender CLI 4.18.26080.3-0 trả `0` và `found no threats` cho runtime
  lẫn Setup. Đây không thay thế SmartScreen/reputation của chữ ký số.

Toolchain tạm chỉ được đặt dưới `%TEMP%\traodoi-exe-toolchain`. Trước khi xóa,
phải kiểm tra đường dẫn tuyệt đối đúng thư mục này; không xóa rộng `%TEMP%`.

```powershell
$toolRoot = (Resolve-Path -LiteralPath "$env:TEMP\traodoi-exe-toolchain").Path
$expected = [System.IO.Path]::GetFullPath("$env:TEMP\traodoi-exe-toolchain")
if ($toolRoot -ne $expected) { throw "Từ chối xóa sai toolchain: $toolRoot" }
Remove-Item -LiteralPath $toolRoot -Recurse -Force
```
