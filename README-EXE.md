# TraoDoi Windows EXE

Gói riêng cho Windows 10/11 x64, cài theo người dùng và không yêu cầu Python ở
máy nhận. Runtime được biên dịch bằng CPython 3.14 x64 và Nuitka 4.2.1; Setup
dùng NSIS 3.12.

## Build

Tạo một virtual environment riêng ngoài repository, rồi cài đúng dependency:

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
file ở hai bản trùng tuyệt đối. Manifest cuối cùng bao phủ cả hai executable.

Mỗi lần gọi Nuitka dùng hai cache Zig mới dưới `BUILD_ROOT/zig-cache-*`, kể cả
CLI và GUI của cùng một build. Đã tái hiện Zig 0.16 lấy nhầm object cũ cho C23
`#embed` khi dữ liệu nhúng đổi: manifest vẫn hợp lệ nhưng EXE crash lúc khởi động.
Cache riêng được giữ cùng hồ sơ build; cache dùng chung không bị xóa. Sau khi
ghi manifest, build chạy `--exe-verify-runtime` bằng cả hai launcher thật và chỉ
cho phép tạo Setup khi chúng đều trả `0`.

## Hồ sơ toolchain đã dùng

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

Setup xác minh đúng cửa sổ, đóng bình thường, chờ worker Telegram nhả khóa
(tối đa 75 giây), rồi thay runtime và mở lại các dự án vừa đóng. Cài mới mở
hộp chọn dự án hiện có. Cài lại cùng build giữ cửa sổ đang hoạt động. Các phiên
Claude/Codex và listener đang chạy được giữ; phiên mới dùng cấu hình hook mới.
Lịch sử vẫn nằm ở `%USERPROFILE%\.traodoi`; runtime nằm ở
`%LOCALAPPDATA%\TraoDoi\app`.

Khi cài lỗi, Setup chỉ khôi phục các byte runtime/cấu hình của chính lần cài
nếu chúng chưa bị thay đổi. Có sửa đổi đồng thời thì giữ dữ liệu và backup,
báo rõ chưa hoàn tất. Nhật ký đóng/mở nằm trong thư mục backup của lần cài.
Không dùng tên EXE để phân biệt view với worker: bản cũ dùng cùng GUI executable.
Nếu cửa sổ cũ đang xem việc đã đóng, cửa sổ mở lại dùng bộ lọc Đang mở như khi
mở ứng dụng bình thường; nhật ký ghi việc thay đổi lựa chọn, không đổi kết nối.
Khi tài khoản Windows khác cũng đang chạy TraoDoi và hệ điều hành không cho
kiểm tra tiến trình đó, Setup dừng trước khi đóng hoặc thay runtime. Không tự
nâng quyền hoặc đóng ứng dụng của tài khoản khác.

Setup chưa được ký số nên Windows SmartScreen có thể hiện cảnh báo uy tín. Cảnh
báo unsigned không được báo cáo như một phát hiện malware; kết quả Defender phải
được ghi riêng.

## Kết quả acceptance trên máy build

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
