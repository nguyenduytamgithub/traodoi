# Thiết kế hiển thị lỗi cài đặt TraoDoi

Ngày: 2026-09-06
Trạng thái: chủ dự án đã duyệt hướng kỹ thuật trong TraoDoi lúc 11:08; chờ rà lại bản đặc tả trước khi lập kế hoạch triển khai
Phạm vi: bộ cài Windows EXE, không đổi giao thức hội thoại TraoDoi

## Vấn đề đã tái hiện

`TraoDoi.nsi` đang gọi helper bằng `ExecWait`. Helper in `InstallError` ra
`stderr`, nhưng `ExecWait` không đưa output của tiến trình con vào cửa sổ chi
tiết NSIS. Trong hồ sơ cô lập có `PATH` chỉ gồm Windows system tools, không có
Python và Codex, Setup trả mã `1`, không cài app, nhưng stdout và stderr của
Setup đều dài `0`. Người dùng chỉ nhận hộp thoại chung có mã lỗi.

Đổi thẳng sang `nsExec::ExecToLog` hoặc `ExecToStack` cũng chưa đủ. Helper phát
105 byte UTF-8 hợp lệ cho lỗi thiếu Codex, nhưng probe NSIS 3.12 giải mã thành
mojibake (`[Lá»–I] KhÃ´ng...`). Vì vậy không được truyền câu tiếng Việt qua
pipe NSIS.

Installer có khoảng 44 nhánh `_fail`; 29 nhánh mang dữ liệu động như đường
dẫn, tên event, lỗi JSON, `PermissionError` hoặc chi tiết PowerShell. Ánh xạ
từng nhánh sang mã số và sao chép câu chữ vào NSIS sẽ tạo hai catalog dễ trôi
lệch. Gom lỗi về một mã chung lại làm mất chi tiết mà đặc tả EXE bắt buộc.

`dist/exe` hiện chỉ phát hành một `TraoDoi-Setup.exe`, nên prerequisite không
thể phụ thuộc vào README build nằm trong repository.

## Mục tiêu

- Giữ đúng một file Setup cho người nhận.
- Lỗi tương tác phải hiển thị nguyên văn `InstallError` tiếng Việt, gồm cả dữ
  liệu động và cách xử lý.
- Không đưa chuỗi lỗi qua stdout/stderr giữa helper và NSIS.
- Cài `/S` tuyệt đối không hiện UI và không thể treo chờ người bấm.
- Một lỗi chỉ tạo một hộp thoại giải thích.
- Hộp lỗi không chìm sau cửa sổ Setup.
- Không mở console đen khi NSIS chạy `TraoDoi.exe` bản console.
- Setup tự nêu prerequisite Windows 10/11 x64, Claude và Codex.

## Các phương án đã loại

### `nsExec::ExecToLog` với UTF-8 hiện tại

Loại vì probe thật đã chứng minh mojibake. Nó chỉ đổi lỗi mất chữ thành lỗi chữ
hỏng.

### Output UTF-16LE có BOM qua pipe

Có thể làm được nhưng tạo thêm một luật encoding riêng cho cùng sản phẩm. Hai
ngày gần nhất đã có nhiều lỗi BOM/code page; tăng số giao thức encoding không
cần thiết là rủi ro bảo trì.

### Catalog mã lỗi trong `TraoDoi.nsi`

Loại vì phải nhân đôi hàng chục thông báo và dữ liệu động, hoặc làm mất chi
tiết chẩn đoán. NSIS không nên biết taxonomy nội bộ của `install.py`.

### Tệp hướng dẫn rời

Loại làm giải pháp chính vì phá trải nghiệm một-file và không sửa lỗi mất thông
báo. Prerequisite sẽ được đặt trong chính Setup.

## Thiết kế được chọn

### Ranh giới tiến trình

NSIS gọi helper bằng `nsExec::Exec`, không dùng `ExecWait`, `ExecToLog` hay
`ExecToStack`. `nsExec::Exec` chạy command-line helper mà không mở console và
chỉ đặt kết quả thực thi lên NSIS stack. Chỉ mã thoát đi qua ranh giới; output
text của helper bị bỏ qua có chủ ý.

### Hai chế độ helper

`traodoi_exe.py` giữ `--exe-install <payload>` cho cài silent/kiểm thử và thêm
một internal command dành cho Setup tương tác:

```text
--exe-install-ui <payload> <parent_hwnd>
```

Cả hai gọi cùng một luồng `install.install_exe`; không tách logic transaction.
Khác biệt duy nhất là cách báo `InstallError`:

- `--exe-install`: in lỗi như hiện tại và trả `1`, không gọi bất kỳ UI nào.
- `--exe-install-ui`: đưa chính chuỗi `InstallError` trong Python Unicode vào
  Win32 `MessageBoxW`; trả `1` nếu hộp đã hiển thị, hoặc `2` nếu không thể hiển
  thị để NSIS chạy fallback.

Hàm bao Win32 nhận dependency injectable để test không bật hộp thoại thật.
Nó dùng tiêu đề cố định `Cài đặt TraoDoi`, biểu tượng lỗi và owner là HWND của
NSIS. Cờ foreground/topmost được dùng như lưới dự phòng để hộp không chìm sau
Setup. Wrapper trả `True` chỉ khi `MessageBoxW` thực sự được tạo và đóng bình
thường; HWND không hợp lệ, API lỗi hoặc kết quả `0` đều là `False`.

Giao thức mã thoát nội bộ chỉ mô tả việc hiển thị, không phân loại lỗi cài đặt:

- `0`: cài thành công;
- `1`: cài thất bại và helper đã hiển thị nguyên nhân;
- `2`: cài thất bại nhưng helper không hiển thị được nguyên nhân.

### Điều phối trong NSIS

Trước khi gọi helper, NSIS `DetailPrint` một dòng prerequisite:

```text
Yêu cầu: Windows 10/11 64-bit; đã cài Claude và Codex cho tài khoản hiện tại.
```

Luồng tương tác:

1. Truyền `$HWNDPARENT` vào `--exe-install-ui`.
2. Gọi bằng `nsExec::Exec`, rồi `Pop` mã thoát.
3. Mã `0`: NSIS hiện hộp thành công hiện tại.
4. Mã `1`: helper đã hiện lý do; NSIS đặt error level `1` và thoát, không hiện
   hộp thứ hai.
5. Mã `2`, kết quả plugin `error` hoặc `timeout`: nguyên nhân chưa được hiển
   thị; NSIS hiện một hộp fallback duy nhất và trả `1`.

Luồng `/S`:

1. Gọi `--exe-install`, không truyền HWND và không bật UI helper.
2. Không chạy bất kỳ `MessageBox` nào của helper hoặc NSIS.
3. Truyền lại mã thoát; `error`/`timeout` thành mã `1`.

### Phạm vi lỗi

Chuỗi lỗi tiếp tục có một nguồn duy nhất là `InstallError` trong `install.py`.
Không thêm catalog lỗi vào NSIS và không đổi ý nghĩa mã lỗi nghiệp vụ. Lỗi tầng
NSIS chỉ gồm không khởi chạy được helper hoặc timeout plugin.

## Kiểm thử

### Tự động trước code và sau code

Các test mới phải được chạy đỏ trước khi sửa production:

1. `--exe-install-ui` chuyển nguyên văn lỗi động Unicode và HWND vào wrapper
   `MessageBoxW`, rồi trả mã `1`.
2. `--exe-install` cùng lỗi không gọi wrapper UI.
3. Wrapper gọi API wide-char với owner và cờ icon/foreground/topmost đã chốt;
   kết quả `0` hoặc exception tạo mã `2` để NSIS fallback.
4. Source contract NSIS dùng `nsExec::Exec`, `Pop` mã, phân biệt
   `error`/`timeout`, và không còn `ExecWait`.
5. Nhánh helper-error không chứa `MessageBox` thứ hai.
6. Nhánh `/S` không gọi internal command UI.
7. Prerequisite tiếng Việt nằm trong source NSIS UTF-8 và vẫn build bằng
   `/INPUTCHARSET UTF8`.

Sau từng thay đổi chạy test hẹp; cuối cùng chạy toàn bộ
`python -m unittest discover -p "test_*.py"`, `py_compile` và `git diff --check`.

### Nghiệm thu EXE thật

Sau khi rebuild từ tracked tree sạch:

- Xác minh manifest runtime, `--help`, PE subsystem CLI/GUI và SHA-256 Setup.
- Chạy Setup tương tác trong hồ sơ cô lập với `PATH` không Python/Codex; dùng
  Win32 enumeration để chứng minh đúng một hộp `Cài đặt TraoDoi`, owner/focus
  đúng và nội dung có dấu nguyên vẹn. Đóng đúng hộp probe rồi xác minh Setup trả
  `1`, không hiện hộp thứ hai và không cài app.
- Chạy Setup `/S` trong hồ sơ cô lập tương tự; nó phải tự kết thúc với mã `1`,
  không có cửa sổ/hộp thoại và không cài app.
- Chạy ca cài thành công trong layout cô lập có Codex nhưng `PATH` không Python;
  runtime cài xong phải verify và shortcut phải trỏ thẳng `TraoDoi-GUI.exe`.
- Kiểm không phát sinh Windows Terminal/console mới khi helper chạy dưới
  `nsExec`.

Các probe local mô phỏng đúng absence của Python/Codex bằng environment và
layout tách biệt, nhưng không được mô tả thành bằng chứng trên một máy vật lý
khác. Trước khi phát hành rộng vẫn ưu tiên một lượt smoke test trên máy Windows
khác đã cài Claude và Codex.

## Ngoài phạm vi

- Không đổi nội dung hội thoại, wake/join/post hoặc cursor TraoDoi.
- Không đổi mô hình runtime CLI/GUI kép.
- Không thêm installer elevation, network download hoặc auto-install Claude/Codex.
- Không ký số hay giải quyết SmartScreen trong thay đổi này.
- Không biến mã thoát thành taxonomy cho toàn bộ lỗi installer.
