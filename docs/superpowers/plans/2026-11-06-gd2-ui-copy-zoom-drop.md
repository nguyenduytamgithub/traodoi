# GĐ2 — Giao diện, copy, zoom, kéo thả (CHỐT 20261105-2045-chao-nhe:29)

Người làm: Claude. Codex review và kiểm Mac. Nhánh `claude/gd2-ui` tách từ `main` `c677ca1` (bản 3.2.8). Nguồn yêu cầu: SPEC V5, CÁCH LÀM 4–5; NGHIỆM THU UI/Drop/Hiệu suất.

## Cổng khả thi đã kiểm (2026-11-06)

- DPI. Mọi tiến trình `TraoDoi-GUI.exe` 3.2.8 đang chạy đều DPI-unaware: `GetProcessDpiAwareness` = 0. EXE không khai báo `dpiAware`, `python.exe` của toolchain cũng không. Windows phóng ảnh cả cửa sổ ở 125/150%; Tk luôn thấy 96 DPI.
  - Quyết định: không đổi chế độ DPI, để không gây scale hai lần.
  - Kiểm bố cục ở kích thước logic tương đương 1366x768 tại 100/125/150%: 1366x768, 1093x614, 911x512.
- TkDND. `tkinterdnd2` 0.7.0 trên PyPI (wheel sha256 `f93d4f5a…a717`) chứa tkdnd 2.10.3:
  - `win-x64`: Tk 8.6, khớp toolchain Windows Python 3.14.5 / Tk 8.6.15 AMD64;
  - `osx-arm64-tcl9`: Tk 9, khớp Mac Python 3.14.6 / Tk 9.0.3 arm64.
  - Đã nạp `package require tkdnd` → 2.10.3 và `tkdnd::drop_target register … DND_Files` trên Tk 8.6.15.
  - Quyết định: vendor đúng hai thư mục này vào `vendor/tkdnd/`, ghim SHA256; tự viết wrapper mỏng, không phụ thuộc gói Python ngoài.

## Thiết kế

1. Bố cục kéo giãn.
   - `PanedWindow` ngang: danh sách việc | hội thoại. Danh sách thu gọn được bằng nút, kéo rộng được.
   - `PanedWindow` dọc: hội thoại | composer.
   - Hội thoại là vùng chính.
2. Một composer, chọn chế độ Chat / Thảo luận / CHỐT.
   - Giữ hai ô nhập bên dưới (`say`, `entry`), nên `DraftBook`, đính kèm và hậu tố của từng loại không đổi. Composer chỉ hiện ô của chế độ đang chọn.
   - Nút chính đổi nhãn theo chế độ: GỬI / THẢO LUẬN / CHỐT.
   - Enter gửi ở Chat/Thảo luận. Ở CHỐT, Enter xuống dòng; chỉ bấm nút mới chốt.
   - Thanh công cụ cố định: Việc mới, ĐÓNG VIỆC, MỞ LẠI, CHO HAI ĐỨA TRAO ĐỔI, QUAY VỀ VIỆC ĐANG MỞ, TỰ THẢO LUẬN.
   - Chừa sẵn chỗ cho lựa chọn mở phiên của GĐ1 và mức rà của GĐ3, để không sửa trùng.
3. Tin nhắn.
   - Đầu tin có nhãn vai bằng chữ và màu (CLAUDE / CODEX / BẠN), giờ địa phương, loại tin (vòng, ĐỒNG Ý, CHỐT, BÁO CÁO/REVIEW).
   - Mỗi tin có liên kết "Sao chép" (toàn văn). Mỗi khối ``` có "Sao chép khối".
   - Tin dài (> 30 dòng) thu gọn còn 12 dòng, có "Xem thêm / Thu gọn".
   - Copy đúng chuỗi gốc, không thêm nhãn hay dấu trang trí; xuống dòng theo clipboard của OS.
   - Liên kết là tag văn bản có `tag_bind`, không nhúng widget, nên nhẹ và zoom theo font.
4. Cuộn.
   - Vẽ tăng dần: cùng việc và chỉ thêm tin mới thì chỉ chèn tin mới trước vùng chân; vùng chân trạng thái vẽ lại.
   - Đang đọc ở trên thì giữ vị trí và hiện nút "↓ Tin mới"; đang ở cuối thì tự cuộn.
5. Chữ và màu.
   - Named fonts theo OS. Windows: Segoe UI / Consolas. Mac: font hệ thống / Menlo.
   - Đọc 14pt, soạn 13pt, chỉnh 10–28, bước 1.
   - Phím tắt: Ctrl+lăn chuột, Ctrl+= / Ctrl+- / Ctrl+0. Trên Mac thêm Command, theo ghi chú khi đồng thuận.
   - Palette sáng/tối, mặc định theo OS, đổi được.
   - Lưu vào `preferences/view.json` (ghi atomic).
   - Giữ IME (`preserve_unicode_wm_char`) và phím copy/paste của OS.
6. Kéo thả.
   - `traodoi_drop.enable_file_drop(widget, handler)`: nạp `vendor/tkdnd/<platform>`, đăng ký `DND_Files`.
   - Tách danh sách tệp bằng `tk.splitlist` (đúng với tên có dấu, khoảng trắng, nhiều tệp), đưa vào `AttachmentControls.add_files` của chế độ đang chọn.
   - Chỉ thêm vào nháp, không tự gửi. Giữ giới hạn và lỗi hiện có.
   - Nạp TkDND lỗi thì hiện thông báo rõ, không âm thầm bỏ.
7. Đóng gói.
   - `build_exe.py`: thêm data dir `vendor/tkdnd/win-x64`, chỉ lấy `.dll` và `.tcl`.
   - `install_mac.py`: chép `vendor/tkdnd/osx-arm64-tcl9`.
   - THIRD-PARTY-NOTICES: tkdnd (BSD) và tkinterdnd2 (MIT).

## Kiểm

- Unit test cho:
  - tách khối ```, kế hoạch thu gọn, nhãn đầu tin;
  - kẹp cỡ chữ, lưu/đọc cài đặt, chọn palette;
  - tách danh sách drop;
  - vẽ tăng dần: không vẽ lại toàn bộ, giữ vị trí.
- Cập nhật các test khóa bố cục cũ thành hợp đồng mới: mọi nút chính truy cập được trong 900x600 ở từng chế độ; chữ hiển thị có dấu.
- Full suite Windows.
- Đo hiệu suất trước/sau trên cùng dữ liệu: thời gian vẽ hội thoại dài, chi phí một nhịp idle.
- Ảnh trước/sau ở 1366x768, 1093x614, 911x512.
- Copy giữ Unicode/xuống dòng (đọc lại clipboard).
- Zoom còn sau khi mở lại.
- Drop trên bản EXE đóng gói: nhiều tệp có dấu/khoảng trắng, ảnh, tệp quá giới hạn; gửi lỗi giữ nháp.
- Mac do Codex kiểm trên máy thật.
