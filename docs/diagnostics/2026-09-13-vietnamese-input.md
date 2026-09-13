# Điều tra lỗi gõ tiếng Việt — 13/09/2026

## Bằng chứng đã có

- Chủ máy xác nhận dùng UniKey Telex, thấy chữ sai ngay khi gõ trước khi gửi.
- GUI đang dùng là TraoDoi1.0.1, build `03ea38f68c87bff45cf60f67`, PID52768. Cả950 file khớp manifest. Process thực sự nạp Python3.14.5, Tk/Tcl8.6.15. Interpreter dùng cho thử nghiệm có cùng SHA-256 hai DLL Tk/Tcl.
- Tên thư mục bộ gõ ghi `unikey43RC5-200929-win64`; version resource của EXE thực tế ghi FileVersion4.3.4.0/ProductVersion4.3 RC4. Không suy ra phiên bản từ tên thư mục.
- Chủ máy gõ thật trong ô `tk.Text` tối giản, không có refresh TraoDoi hoặc bind Enter để gửi. Screenshot và nhật ký widget cho thấy `đă, gơ, th́, ḱ, rất ḱ lạ`. Ký tự U+0301 đã có trong widget; đây không phải chỉ lỗi vẽ font hoặc lưu UTF-8.
- Cặp chuyển đổi khớp chính xác CP1258: U+00E3(ã) → U+0103(ă), U+00F5(õ) → U+01A1(ơ), U+00EC(ì) → U+0301(dấu sắc rời). Khi bộ gõ xóa `i` để thay bằng `ì`, ký tự thay thế bị đọc thành dấu rời nên thấy mất `i`.

## Đường chuyển đổi cần kiểm

Trong Tk8.6.15, nhánh WM_CHAR độc lập với giá trị dưới256 đưa ký tự vào vùng byte; `TkpGetString` sau đó giải mã theo encoding bàn phím. Nhánh WM_UNICHAR đi qua đường Unicode. Tham chiếu nguồn: [tkWinX.c](https://raw.githubusercontent.com/tcltk/tk/core-8-6-15/win/tkWinX.c), [tkWinKey.c](https://raw.githubusercontent.com/tcltk/tk/core-8-6-15/win/tkWinKey.c).

Microsoft quy định WM_CHAR gửi cho cửa sổ Unicode chứa code unit UTF-16 trong wParam, không phải byte của code page: [WM_CHAR](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-char).

Candidate đang kiểm dùng subclass cục bộ của các HWND thuộc cửa sổ TraoDoi. Chỉ khi ô chat mục tiêu có focus, WM_CHAR trong128–255 được chuyển nguyên code point qua WM_UNICHAR. Không sửa chữ sau khi nhập, không NFC, không đổi refresh, Return, framework, runtime, bộ gõ hay protocol.

## Các phép thử và giới hạn hiện tại

| Phép thử | Kết quả |
| --- | --- |
| Gõ thật trên Tk tối giản, cùng DLL bản cài | Tái hiện lỗi, chủ máy xác nhận và gửi ảnh |
| Chỉ hook HWND của từng Text | Không cải thiện; nhật ký không nhận được WM_CHAR tại đó |
| Hook thêm HWND toplevel, chỉ xử lý khi ô B có focus | Đang chờ kết quả gõ thật và đối chiếu raw message |
| Native-message regression, Tk decoder CP1258 trong process thử | Trước candidate: 5 lỗi đúng triệu chứng, 1 ca qua; candidate: 9/9 qua |
| GUI mã nguồn: expected → ô chat → payload gửi → JSONL đọc lại | Qua; giữ cả Unicode decomposed và emoji, gửi đúng một lần |
| Regression toàn dự án | 291 ca đạt, exit 0; sau dọn timer của fixture layout cũ, 28 ca liên quan chạy lại đạt và không còn lỗi Tcl nền |
| Gõ thật trên EXE candidate, gửi/lưu và thao tác sửa câu | Chưa kiểm |

Kiểm thử native message không phải thao tác gõ vật lý. Computer Use ở máy này đọc được danh sách cửa sổ nhưng chụp/bấm vùng nhập thất bại (`SetIsBorderRequired 0x80004002`, `coordinate input geometry is unavailable`); các lượt gõ thật ở trên do chủ máy thực hiện.

Bằng chứng mẫu nằm trong `build/vi-input/` và không vào Git. Chưa thay app thật, chưa gửi vào kênh đang làm việc và chưa công bố bộ cài mới. Hướng vá refresh/Enter không được chọn vì lỗi đã tái hiện khi cả hai đều vắng mặt.

## Phạm vi bản sửa và nghiệm thu

`traodoi_input.preserve_unicode_wm_char` cài và tháo callback native theo vòng đời ô chat. `cmd_view` chỉ gọi nó cho `say`; ô lịch sử và ô CHỐT giữ hành vi cũ. Kiểm thử bao gồm focus qua ô khác, lỗi cài callback một phần, destroy/recreate, Backspace thay ký tự, Shift+Enter xuống dòng, Enter gửi một lần và khóa/giữ nháp khi đóng rồi mở.

Các fixture phiên bản được cập nhật theo nguồn 1.0.2; fixture GUI giả chỉ mock ranh giới native vì nó không có HWND. Không thay installer, listener hay cơ chế gửi/lưu. Một lỗi fixture chọn nhầm ô CHỐT đã được sửa bằng cách chọn Text trong nhóm “Bạn nói”; không quy lỗi này cho app.

Khi có candidate, thử trong home/project riêng trước: gõ “đã, gõ, thì, gì, kì, rất kì lạ”, sửa giữa câu/Backspace, gõ nhanh và chậm qua vài nhịp cập nhật, Shift+Enter rồi Enter, đóng/mở việc. So sánh trước và sau gửi. Gõ vật lý vẫn là điều kiện nghiệm thu; không suy ra đã hết lỗi chỉ từ kiểm thử thông điệp Windows.

Bản cài hiện hành 1.0.1 và dữ liệu thật được giữ nguyên. Quay lại sau khi thử portable chỉ cần đóng cửa sổ thử và dùng shortcut TraoDoi cũ. Không chạy Setup 1.0.1 để hạ bản đã nâng: installer có chặn downgrade.
