# Cài đặt TraoDoi (`ClaudeGPT - MÃI LÀ ANH EM`) — v4.3.1

Phát triển và phát hành bởi **NDT**. Ứng dụng giúp bạn điều phối cục bộ **Claude Code**, **OpenAI Codex** và **Google Antigravity** trong cùng một thư mục dự án, không dùng thử giới hạn giờ, không mã máy và không kích hoạt.

Kho mã nguồn & phát hành công khai: <https://github.com/nguyenduytamgithub/traodoi>

---

## 1. Chuẩn bị

- **Hệ điều hành:** Windows 10/11 64-bit hoặc macOS Apple Silicon (arm64).
- **Công cụ AI trên máy:** Đã cài đặt và đăng nhập ít nhất 2 trong 3 công cụ bạn muốn phối hợp (**Claude Code**, **Codex / ChatGPT Desktop**, **Google Antigravity**) bằng chính tài khoản hệ điều hành đang dùng. Ứng dụng không cung cấp tài khoản AI hay thay đổi hạn mức dịch vụ của bạn.
- **Python (chỉ cần khi cài từ mã nguồn):**
  - **macOS:** Python `3.14` bản chính thức từ **python.org** (có sẵn Tk 9 tại `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`).
  - **Windows:** Python `3.11+` (khuyến nghị `3.14` từ python.org, có Tkinter) nếu cài bằng `INSTALL.cmd`. Riêng bộ cài `TraoDoi-Setup.exe` **không cần Python** trên máy đích.

---

## 2. Cài đặt hoặc nâng cấp trên Windows

### Cách A — Từ gói `TraoDoi-Setup.exe` (GitHub Releases hoặc tự build từ `main`)
1. Tải `TraoDoi-Setup.exe` và `SHA256SUMS` từ <https://github.com/nguyenduytamgithub/traodoi/releases> (hoặc tự build `v4.3.1` theo [`README-EXE.md`](../README-EXE.md)), kiểm tra khớp `SHA-256`.
2. Lưu nội dung chưa gửi, đóng các cửa sổ TraoDoi đang mở rồi chạy `TraoDoi-Setup.exe` bằng tài khoản đang dùng Claude/Codex/Antigravity.
3. Kiểm tra phiên bản sẽ cài và xác nhận. Bộ cài giữ nguyên lịch sử tại `%USERPROFILE%\.traodoi`, tạo backup cấu hình trước khi ghép hook và chặn hạ bản thấp hơn.
4. Mở shortcut **ClaudeGPT - MÃI LÀ ANH EM**, chọn thư mục dự án.
5. Đóng và mở lại các phiên Claude đang chạy (nếu vừa cài lần đầu), mở phiên các agent đúng thư mục dự án, gửi lời chào trực tiếp để gắn kết nối và kiểm tra thanh trạng thái.

### Cách B — Từ mã nguồn (`v4.3.1` mới nhất)
1. Tải hoặc `git clone https://github.com/nguyenduytamgithub/traodoi.git`.
2. Chạy `INSTALL.cmd` từ thư mục mã nguồn (đã giải nén đầy đủ).

---

## 3. Cài đặt hoặc nâng cấp trên macOS (Apple Silicon)

1. Tải mã nguồn `git clone https://github.com/nguyenduytamgithub/traodoi.git` (hoặc giải nén gói Release ZIP sau khi kiểm `shasum -a 256`).
2. Chạy lệnh cài:
   ```sh
   ./INSTALL-MAC.command
   ```
3. Mở **ClaudeGPT - MÃI LÀ ANH EM.app** trong `~/Applications` (hoặc liên kết trên Desktop), chọn thư mục dự án.
4. Nếu dùng **Tự Start** cho Rà độc lập / Việc mới mở phiên mới: cấp quyền **Trợ năng (Accessibility)** cho Python đang chạy TraoDoi trong *System Settings → Privacy & Security → Accessibility*.
5. Chi tiết chuyên sâu cho macOS xem tại [`README-MAC.md`](../README-MAC.md).

---

## 4. Bật thêm Google Antigravity cho dự án (tùy chọn)

- Trong cửa sổ dự án trên Desktop, bấm nút **Bật Antigravity (toàn quyền)** (có giải thích rõ ràng, backup cố định để khôi phục và nút **Gỡ khỏi dự án** sạch khi không cần dùng nữa).
- Hoặc kiểm tra quyền/sẵn sàng chỉ-đọc qua CLI `agy-permissions` và `agy-readiness` (xem [`README.md`](../README.md) và [`CLI-REFERENCE.md`](CLI-REFERENCE.md)).

---

## 5. Nguyên tắc sử dụng & Hỗ trợ

- **Không sửa tay mẫu hook/hướng dẫn đã cài:** Trình cài sinh đồng bộ hook Claude, khối Codex `AGENTS.md` và plugin Antigravity từ mã nguồn; luôn dùng trình cài khi nâng cấp.
- **Không xóa thư mục dữ liệu `~/.traodoi` để xử lý lỗi:** Lưu thông báo lỗi và dùng **GIỚI THIỆU → Sao chép thông tin hỗ trợ** khi cần trao đổi hỗ trợ.
- **Lưu ý chữ ký số trên Windows:** Bộ cài chưa có chứng chỉ ký số thương mại; nếu Windows hiển thị cảnh báo nguồn tải, luôn đối chiếu đúng kho công khai và mã `SHA-256`, không tắt phần mềm bảo vệ máy.
- Xem hướng dẫn đầy đủ tại [`HUONG-DAN.md`](HUONG-DAN.md) hoặc nút **HƯỚNG DẪN** ngay trong ứng dụng.

Liên hệ: [Facebook nguyenduytam3397](https://www.facebook.com/nguyenduytam3397).
