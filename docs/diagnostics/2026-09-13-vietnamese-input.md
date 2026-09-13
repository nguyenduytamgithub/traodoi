# Điều tra lỗi gõ tiếng Việt — 13/09/2026

## Kết quả cài đặt sau nghiệm thu, 16:32–16:35

Chủ máy đã xác nhận gõ trực tiếp trên EXE 1.0.2 hiển thị đúng tiếng Việt và yêu cầu cài vào app chính. Sau xác nhận cho đóng/mở lại, ba cửa sổ cũ/thử được đóng bằng UI; không dừng Claude, Codex hoặc tác vụ Salework.

- Chạy chính `TraoDoi-Setup.exe /S`, exit **0** lúc 16:32:16. Lần đầu khi GUI cũ còn mở trả exit 1, bản 1.0.1 vẫn nguyên vẹn. Đóng GUI rồi dùng lại cùng Setup thành công; không vá/sao chép thủ công runtime thay cho installer. Wrapper silent không ghi chi tiết lỗi lần đầu, nên đây là bằng chứng khác biệt theo trạng thái cửa sổ, không phải xác định chính xác WinError bên trong.
- Bản đã cài tại `%LOCALAPPDATA%\TraoDoi\app`: **1.0.2**, build `566ff2409702db114034bc56`; đủ **950/950** tệp đúng manifest.
- Cả **5/5** tệp lịch sử khớp SHA-256 trước cài; `bindings.json`, cấu hình Claude và AGENTS.md Codex giữ nguyên byte. Không POST/ACK/join thử vào kênh thật.
- Shortcut Desktop đọc lại trỏ bản đã cài và home thật `%USERPROFILE%\.traodoi`. GUI mới PID **54792**, tiêu đề **TraoDoi v1.0.2 — salework-auto**; trạng thái app giữ đúng cuộc trao đổi được chọn trước đó và tệp lịch sử tương ứng còn nguyên.
- Bộ cài hiện hành: `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe`; SHA-256 giữ đúng `30a171b93b4625bb6c3b14515d8d97726face16734366801df089f526a7070e3`. Kho `versions\1.0.1` được giữ để tra cứu/phục hồi; không sinh shortcut Desktop theo từng bản.
- Hồ sơ thao tác: `D:\Codex_Operations\Sessions\2026\2026-09\2026-09-13\20260913-161246398-install-accepted-traodoi-1-0-2-preserving-real-history-98f1f3`. Có runtime 1.0.1, dữ liệu/cấu hình trước cài, biên nhận hai lượt Setup và kết quả đối chiếu. File lock đang dùng không phải dữ liệu phục hồi và được loại khỏi sao lưu home.

Nghiệm thu người dùng xác nhận việc gõ hiển thị đúng; chưa có xác nhận riêng của người dùng cho mọi ca gõ nhanh/chậm, sửa/chọn giữa câu, paste và gửi. Các kiểm thử native/source ở dưới là bằng chứng riêng, không được trình bày như đã chạy toàn bộ các ca đó bằng tay. Các mục còn lại dưới đây ghi lại quá trình chuẩn bị candidate trước khi cài chính thức.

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
| Hook thêm HWND toplevel, chỉ xử lý khi ô B có focus | Chưa có lượt gõ thật; chuyển bước nghiệm thu sang EXE portable dưới đây |
| Native-message regression, Tk decoder CP1258 trong process thử | Trước candidate: 5 lỗi đúng triệu chứng, 1 ca qua; candidate: 9/9 qua |
| GUI mã nguồn: expected → ô chat → payload gửi → JSONL đọc lại | Qua; giữ cả Unicode decomposed và emoji, gửi đúng một lần |
| Regression toàn dự án | 291 ca đạt, exit 0; sau dọn timer của fixture layout cũ, 28 ca liên quan chạy lại đạt và không còn lỗi Tcl nền |
| Gõ thật trên EXE candidate | Chủ máy xác nhận hiển thị đúng tiếng Việt trước khi cho cài |
| Người dùng kiểm riêng gửi/lưu, paste và toàn bộ thao tác sửa câu trên EXE | Chưa có xác nhận từng ca; không suy ra từ lời xác nhận gõ đúng |

Kiểm thử native message không phải thao tác gõ vật lý. Computer Use ở máy này đọc được danh sách cửa sổ nhưng chụp/bấm vùng nhập thất bại (`SetIsBorderRequired 0x80004002`, `coordinate input geometry is unavailable`); các lượt gõ thật ở trên do chủ máy thực hiện.

Bằng chứng mẫu nằm trong `build/vi-input/` và không vào Git. Chưa thay app thật, chưa gửi vào kênh đang làm việc và chưa công bố bộ cài mới. Hướng vá refresh/Enter không được chọn vì lỗi đã tái hiện khi cả hai đều vắng mặt.

## Phạm vi bản sửa và nghiệm thu

`traodoi_input.preserve_unicode_wm_char` cài và tháo callback native theo vòng đời ô chat. `cmd_view` chỉ gọi nó cho `say`; ô lịch sử và ô CHỐT giữ hành vi cũ. Kiểm thử bao gồm focus qua ô khác, lỗi cài callback một phần, destroy/recreate, Backspace thay ký tự, Shift+Enter xuống dòng, Enter gửi một lần và khóa/giữ nháp khi đóng rồi mở.

Các fixture phiên bản được cập nhật theo nguồn 1.0.2; fixture GUI giả chỉ mock ranh giới native vì nó không có HWND. Không thay installer, listener hay cơ chế gửi/lưu. Một lỗi fixture chọn nhầm ô CHỐT đã được sửa bằng cách chọn Text trong nhóm “Bạn nói”; không quy lỗi này cho app.

Khi có candidate, thử trong home/project riêng trước: gõ “đã, gõ, thì, gì, kì, rất kì lạ”, sửa giữa câu/Backspace, gõ nhanh và chậm qua vài nhịp cập nhật, Shift+Enter rồi Enter, đóng/mở việc. So sánh trước và sau gửi. Gõ vật lý vẫn là điều kiện nghiệm thu; không suy ra đã hết lỗi chỉ từ kiểm thử thông điệp Windows.

Bản cài hiện hành 1.0.1 và dữ liệu thật được giữ nguyên. Quay lại sau khi thử portable chỉ cần đóng cửa sổ thử và dùng shortcut TraoDoi cũ. Không chạy Setup 1.0.1 để hạ bản đã nâng: installer có chặn downgrade.

## Gói thử đã dựng

- Phiên bản: **1.0.2 candidate**; mã nguồn build: `cfd9f90173d97725c0e7a5447305685064ed79d3`.
- Build: `566ff2409702db114034bc56`; Python 3.14.5, Tk/Tcl 8.6.15, Nuitka 4.2.1. Báo cáo cả CLI/GUI xác nhận có module `traodoi_input` đã biên dịch.
- Bộ cài: `D:\TraoDoi-PhatHanh\candidates\1.0.2\TraoDoi-Setup.exe`, 10,915,526 byte. SHA-256: `30a171b93b4625bb6c3b14515d8d97726face16734366801df089f526a7070e3`.
- **Lối mở để thử trước:** `D:\TraoDoi-PhatHanh\candidates\1.0.2\THU-GO-TIENG-VIET.lnk`. Shortcut đã đọc lại target/args, trỏ GUI trong `runtime` và home `test-data` của gói này. Không cần chạy Setup ở bước này.
- CLI/GUI runtime verification đều exit 0; bản portable sao chép khớp toàn bộ 950 tệp. Source SHA và hash các đầu vào giữ nguyên trong suốt build; xem `source-build.json` cùng bộ cài.
- GUI portable đã mở, PID 66920, tiêu đề `TraoDoi v1.0.2 — thu-tieng-viet-1.0.2`; UI có các nhóm điều khiển, không có `view_error.log` lúc kiểm. Home thử xác nhận cả hai session null. Đây là smoke khởi động, **chưa phải nghiệm thu gõ Telex trên EXE**.
- App thật PID 52768 vẫn chạy 1.0.1, thời điểm khởi động không đổi. `current` và kho 1.0.1 cùng SHA-256 `c22c8c63e16ad139e9b452d0c882528809c8f887f579d08c89c0d55d0046296d`; không promote/cài đè. Setup 1.0.2 đã build/kiểm artifact nhưng chưa chạy cài trên máy thật.

Giới hạn còn lại: chủ máy gõ trực tiếp trên cửa sổ portable, kiểm nhanh/chậm, sửa giữa câu, paste, xuống dòng/gửi và đóng/mở việc. Nếu còn sai, giữ nguyên mẫu trong cửa sổ và báo kết quả tại task này trước khi cài bản thật.
