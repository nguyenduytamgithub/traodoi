# A1 — sổ chung Windows: gói kiểm tra và giới hạn

**Trạng thái: chưa đạt A1 đầy đủ.** Máy thực hiện hiện không elevated, không có
WindowsSandbox.exe hay VM được cấu hình để chạy hai tài khoản thường. Đã hỏi
chủ dự án về máy/VM thử; không tạo account hay yêu cầu mật khẩu.

Probe nằm ở `tools/windows_state_probe.py`; chỉ dùng thư viện chuẩn Windows.
Probe không import app, không chạm `.traodoi`, Registry license thật hoặc nơi
cài TraoDoi. Không phải tính năng license hay bộ cài sản phẩm.

## Những gì tự động đã kiểm được ở tài khoản hiện tại

- Luồng fixture A=10, B cộng20, A đọc lại30 rồi cộng2, B đọc lại32.
  Đây là số liệu fixture và test logic, không phải giờ dùng thử thật.
- Từ chối đóng vai B bằng chính SID của A; trạng thái không đổi.
- Sai schema/stage/identity/counter không trở thành sổ mới.
- DPAPI thực qua CryptProtectData/UnprotectData; MACHINE blob giải mã được ở
  tiến trình Python thứ hai của cùng tài khoản. Blob hỏng báo lỗi.
- Ghi file tạm rồi replace; replace lỗi giữ bản cũ và xóa đúng file tạm của probe.
- Khóa file loại trừ tiến trình thứ hai, thả khóa khi đóng handle.
- QueryUnbiasedInterruptTime tăng khi Windows thức. Chưa thử sleep/hibernate thật.
- CLI chỉ tạo leaf mới có tiền tố `TraoDoi-Acceptance-` và UUID; không đặt ACL
  lên thư mục đã có, app hay thư mục cha. ACL Modify chỉ ở leaf dữ liệu thử.

Các API được test trước khi thêm implementation. Lần RED đầu có5fail, lần RED
Windows API có5fail, lần RED CLI có2fail đúng do phần cần kiểm chưa có.
Không dùng kết quả unit test thay bằng chứng chạy hai tài khoản.

Lần xác minh sau review: `python -X utf8 -m unittest test_windows_state_probe`:
16tests,1.319s,OK (reviewer chạy lại16tests,1.404s,OK).
Suite toàn bộ cùng A2:274tests,80.180s,OK.

Review đã bắt hai đường lỗi, có regression RED/GREEN: lỗi đọc file đối chứng
không được hiểu thành DPAPI từ chối giải mã đúng; lỗi đọc clock không được xuất
hiện sau khi đã tiêu thụ bước cập nhật. Bản hiện tại đọc control ngoài nhánh bắt
lỗi DPAPI và lấy clock trước mọi mutation. Source đã được reviewer duyệt lại.

## Chạy trên Windows thử với hai tài khoản A/B

Chạy các lệnh dưới trong cửa sổ PowerShell thường, **không Run as administrator**.
Đặt gói probe ở thư mục mà cả A/B đọc được. Bản standalone sẽ cho phép chạy không
cần Python; nếu dùng source, thay `WindowsStateProbe.exe` bằng `python -X utf8
tools/windows_state_probe.py` trong từng lệnh.

1. Đăng nhập A, chạy `WindowsStateProbe.exe init`. Lưu JSON kết quả, nhất là `root`.
   Mặc định root là một leaf mới dưới ProgramData. Không dùng `--parent` cho
   nghiệm thu chéo tài khoản: cờ này dành cho test tạm của nhà phát triển.
2. Chuyển sang B, chạy `WindowsStateProbe.exe B --root '<root ở bước 1>'`.
   Phải PASS, fixture_hours30. B phải giải mã được MACHINE blob do A tạo và bị
   từ chối giải mã USER control do A tạo. Không đổi account bằng tham số CLI;
   probe tự đọc SID của tiến trình gọi và chỉ lưu hash.
3. Quay lại A, chạy `WindowsStateProbe.exe A --root '<root>'`.
   Phải đọc được file B đã replace, rồi ghi fixture_hours32.
4. Quay lại B, chạy `WindowsStateProbe.exe B-verify --root '<root>'`.
   Phải PASS, stage `A-B-A-B-verified`, fixture_hours32.
5. A chạy `WindowsStateProbe.exe lock-hold --root '<root>' --seconds 30`.
   Khi thấy LOCK_HELD, B chạy `WindowsStateProbe.exe lock-check --root '<root>'
   --expect-held`: phải PASS với held=true. Sau khi A hết30giây, B chạy lại không
   có `--expect-held`: phải PASS với held=false. Nếu kiểm lúc không giữ khóa mà
   vẫn thêm `--expect-held`, lệnh phải exit2; không coi thiếu tranh chấp là đạt.

Lưu stdout, stderr và exit code từng lệnh. Hai actor hash A/B phải khác. Một lỗi
ở bất kỳ bước nào là ca chưa đạt, không chạy init để che lỗi hay reset fixture.
Giữ thư mục thử để review; probe không có lệnh xóa tự động.

## Điều gói này chưa chứng minh

- Liveness/heartbeat giữa hai phiên GUI, hợp thời gian giữa tài khoản, crash,
  thiếu nhịp, sleep/resume và reboot. Không tự coi TTL là bằng chứng phiên đã chết.
- Gỡ/cài lại app, mirror HKCU, mã máy, key và thao tác GUI/CLI của sản phẩm.
- Ngoại lệ sleep: cần chạy đúng máy thử có sleep thật, không cho máy đang dùng
  để trao đổi ngủ chỉ để tạo bằng chứng.

Chỉ sau khi có môi trường thực và hoàn tất các ca còn lại mới được đánh dấu A1
đầy đủ hoặc đi qua điều kiện triển khai B–F của kế hoạch.

Nguồn Windows: [QueryUnbiasedInterruptTime](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryunbiasedinterrupttime)
loại trừ sleep/hibernate; [CryptUnprotectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptunprotectdata)
mô tả blob/giải phóng bộ nhớ và kiểm lỗi. Phép thử cùng tài khoản không chứng minh
khả năng giải mã chéo tài khoản dù gọi đúng cờ MACHINE.
