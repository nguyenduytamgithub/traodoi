# TraoDoi 2.1.0 — đính tệp, ảnh và Ctrl+V

## Kết quả

- Nhánh `codex/attachments-2-1`, source commit `f04e6624101e8ba3aeb2012231eb1ea747976324`, từ baseline `61d8dc9` / 2.0.8. Root checkout không sửa.
- Máy tính: Thêm tệp…, Dán ảnh, Ctrl+V ảnh/tệp clipboard, danh sách chọn và Bỏ tệp trong ô chat và CHỐT. Văn bản Unicode vẫn dán bình thường. Tệp nháp riêng theo công việc/ô soạn; lỗi gửi giữ nháp, thành công mới xóa danh sách. Ảnh không tự gửi. CHỐT cần nội dung phạm vi.
- Telegram: nhận photo/document và caption từ chủ đã ghép trong chat riêng, lưu bản nháp; Xem trước rồi Xác nhận mới đưa vào công việc. Album thêm từng ảnh vào cùng nháp. Giữ kiểm tra đích, phiên GUI, sửa nháp sau preview, yêu cầu đang xếp hàng, chống gửi trùng và biên nhận. Tệp `.txt` UTF-8/BOM trong trình soạn cũ vẫn dùng được.
- Bản sao độc lập có SHA-256, đường dẫn nội bộ; cả Claude và Codex nhận đường dẫn tuyệt đối tới tệp thật. Văn bản UTF-8 có preview giới hạn 8 KiB/40 dòng. Ảnh cần công cụ đọc ảnh của agent; định dạng khác cần công cụ tương ứng. Tên tệp/nội dung không trở thành metadata quyền.
- Giới hạn: 10 tệp/tin, tổng 50 MiB, máy tính 25 MiB/tệp, clipboard 20 triệu pixel; Telegram 20 MiB/tệp theo [getFile](https://core.telegram.org/bots/api#getfile). Không bổ sung gửi tệp ngược ra Telegram; lịch sử bot hiển thị tên/kích thước.

## Điểm thay đổi

| Phần | File:dòng |
|---|---|
| Sao chép, giới hạn và xác minh nội dung | `traodoi_attachments.py:160`, `:173`, `:211` |
| Render đường dẫn và preview có tiền tố dữ liệu | `traodoi_attachments.py:269`, `traodoi.py:258` |
| Chuyển DIB sang PNG, đọc clipboard Windows | `traodoi_clipboard.py:38`, `:290` |
| Bộ nút và Ctrl+V; ghép vào hai ô soạn | `traodoi_attachment_ui.py:10`, `traodoi.py:2900`, `:3060` |
| Kiểm tệp trước khi ghi sự kiện | `traodoi.py:1040` |
| Khóa danh sách tệp vào nội dung xác nhận | `traodoi_owner.py:82` |
| Telegram tiếp nhận và tải nhị phân | `traodoi_telegram.py:217`, `traodoi_telegram_api.py:206` |

Quyền Thảo luận, CHỐT, phân công, frozen snapshot, review và chống replay giữ nguyên. Không dùng --bind vào phiên thật, không sửa lịch sử/thư mục dữ liệu thật, không gửi bot thật.

## Bằng chứng kiểm thử

1. TDD RED trước GREEN cho storage, clipboard, UI, delivery, OwnerActions, Telegram controller/API. Log tại `.local-test/*red.log` và `*green.log`.
2. Review độc lập phát hiện và đã sửa ba P2 có test tái hiện: stdin bị bỏ khi có --attach; trình sửa `.txt` cấp dự án bị đòi việc đang mở; EOF HTTP thiếu byte được nhận khi thiếu file_size. Recheck độc lập 56/56 PASS.
3. Full suite cuối: `python -B -m unittest discover -v`, **801 test / 790.398 giây, exit 0, OK (skipped=5)**. 796 test đạt; 5 skip đều do Windows không cấp quyền tạo symlink. Hai test junction Windows thật đạt. Log `.local-test/full-2.1.0-final.log`.
4. Lượt full đầu 799 test không đạt do test version cũ và fixture AST/fake Tk chưa khai báo attachment controls. Chỉ cập nhật fixture tương ứng, giữ nguyên 699 assertion cũ được đối chiếu AST; 97 test bị ảnh hưởng sau cập nhật đạt trước full suite cuối.
5. Tk thật: Ctrl+V thêm đúng một PNG, giữ văn bản tiếng Việt; thất bại giữ nháp; CHỐT có phạm vi lưu đúng tệp; đổi việc/Việc mới không lẫn nháp. Layout 900×600 vẫn hiện đủ nút hành động và tám widget đính kèm.
6. EXE thật: `accept_attachments_exe.py --runtime build/exe/TraoDoi.dist --output .local-test/attachments-exe-final`, exit 0. Receipt có source SHA trên, `source_dirty=false`; stdin giữ nguyên, bản gốc xóa vẫn đọc bản sao PNG/Markdown, join Claude và Codex đều có đúng path/hash/preview. GUI biên dịch đi qua ít nhất hai heartbeat có đúng channel sau dựng controls, refresh lịch sử đính kèm và không có view_error.log. Đây là smoke/history refresh, không phải thao tác clipboard thật trên GUI biên dịch.
7. `accept_telegram_exe.py`: Setup cài mới, nâng cấp từ 2.0.8, cài lại, từ chối downgrade, khôi phục và đọc lịch sử đều đúng trong **layout tài khoản cô lập**. GUI biên dịch chạy worker qua proxy loopback chặn kết nối; không có Telegram thật. `.local-test/package-2.1.0/receipt.json`, exit 0.

## Bộ build

- Python 3.14.5 / Nuitka 4.2.1 / Zig / NSIS 3.12, `build_exe.py` exit 0. Hai launcher cùng runtime đã verify.
- Toolchain riêng tại `D:\TraoDoi-Build-20260911`; Python base trước đó đã chuyển ổ D nên venv còn trỏ đường dẫn cũ. Đã sao lưu pyvenv.cfg rồi sửa riêng home/executable để dùng Python314 hiện có; không cài dependency mới hoặc đổi PATH toàn máy.
- Build ID: `7900d16f542c6897e980a7e9`.
- Setup: `dist/exe/TraoDoi-Setup.exe`, 11,808,919 byte.
- Setup SHA-256: `b352f0fbaa13c99c4a0e8925fe86322f485cb68c1b83f27110f17013ef2aeb98`.
- Runtime manifest SHA-256: `f2a9a598bfebf7ed6c7ee5a6bb88c38b991b120722e71e784f410dfa2948b94e`.
- Receipt đóng gói: `dist/exe/TraoDoi-Setup.build.json`; log `.local-test/build-2.1.0.log`.
- Bản 2.0.8 trước giữ ở `build/exe/previous-runtime-1xa3q70_/TraoDoi.dist`; Setup cũ có bản sao `.local-test/previous-setup-2.0.8`.

## Phạm vi chưa xác minh và cài đặt

Chưa cài 2.1.0 lên máy chính hoặc Máy phụ 1, chưa phát hành/push. Chưa thử gửi qua tài khoản Telegram thật hoặc cho mô hình Claude/Codex thật diễn giải ảnh; đã kiểm bytes, đường dẫn và luồng đọc của hai agent. Không coi các kiểm tra offline là bằng chứng agent đã hiểu hình thực tế.

Khi chủ đồng ý cài: lưu nháp, đóng cửa sổ app, chạy bộ Setup trên bằng tài khoản Windows sử dụng app, mở lại phiên Claude để nạp hook. Mở đúng dự án trong app và các agent, tương tác trực tiếp để kết nối như trước; sau đó thử một ảnh và một tệp từ desktop/Telegram để nghiệm thu live. Hướng dẫn thao tác trong `docs/HUONG-DAN.md` đã cập nhật.
