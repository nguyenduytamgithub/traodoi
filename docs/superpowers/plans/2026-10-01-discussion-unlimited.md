# Thảo luận không tự dừng vì đồng thuận — kế hoạch 1.0.13

**Goal:** Sửa lỗi đồng thuận làm Discussion rơi lại trần 3 lượt; kiểm thử nguồn, build CLI/GUI và nghiệm thu EXE thật.
**Architecture:** Giữ event log và hàm `discussion_request` làm nguồn trạng thái chung. Chỉ thao tác của chủ dừng Discussion; không tăng max_rounds, không sửa log/cursor hoặc replay tin. Dùng pipeline snapshot Nuitka/NSIS hiện có.
**Tech Stack:** Python 3.14.5, unittest, Tk/Win32, Nuitka 4.2.1, NSIS 3.12.

## Quyền và phạm vi

Bàn giao chủ dự án từ task `01a0d781-276c-73d3-a946-3a6058c1ae2d`, file `C:/Users/Admin/AppData/Local/Temp/codex-readiness167-20261001/traodoi-fix-handoff-20261001.txt`, đã đọc đầy đủ. Chỉ TraoDoi chính thức; không sửa Salework/Firebase/Sheet, không DEMO hoặc public source. Quyền nâng cấp máy này đã có từ yêu cầu trực tiếp “kiểm kĩ lần nưa ok thì cài luôn đi”; chỉ cài nếu mọi gate đạt và có backup.

Baseline sạch: `6da07c77f37d760816db9671d6046c31cbf878c0`; nhánh mới `codex/fix-discussion-unlimited`. Runtime 1.0.12/build `22eff91cbe6a7d90fb5b1e69`. Join bắt buộc trả rỗng, không dùng bus thật để thử.

## Thiết kế đã đối chiếu yêu cầu

- Bỏ hai nhánh agent consensus làm `active=None` trong `discussion_request`. Structured owner discussion lịch sử còn hiệu lực sẽ được diễn giải theo policy mới, không sửa sự kiện; peek/lịch sử vẫn không phát lại grant mới.
- Chủ dừng bằng GỬI, `allow --off`/nút dừng, CHỐT hoặc ĐÓNG. `allow --on` và reopen không hồi sinh Discussion. Nút trao đổi hiện có thành DỪNG THẢO LUẬN khi chế độ đang bật; không thêm hệ thống điều phối.
- `reply_status`, post và actionable/wake tiếp tục cùng dùng trạng thái chung; giữ counts lịch sử làm số thống kê, nhưng không dùng trần trong Discussion. Hiển thị read/show/list/GUI/post là không giới hạn, không còn 19/3 hoặc số lượt âm. Nút thêm 3 bị vô hiệu hóa trong Discussion.
- Đồng thuận không tự tạo lượt ping-pong: chỉ trả lời khi còn bằng chứng/bất đồng/câu hỏi; peer ACK hợp lệ vẫn tiêu thụ nợ, không có tin mới thì không tự đánh thức. Giữ nghĩa vụ trả lời chủ, watermark, snapshot, decision/review authority, lock và receipt.
- Đồng bộ banner, wake, installer và tài liệu khách hàng. Không sửa nội dung hậu tố người dùng đã lưu.

## Các bước và nghiệm thu

- [x] RED: test vòng >3 đối xứng hai agent, generated POST đóng băng trước counterpart agree vẫn được lưu một lần; một/hai agree, legacy agreement text, bằng chứng mới, không ping-pong sau ACK. Regression stop/decision/close/reopen và UI. Fixture hoàn toàn tạm, không khách hàng thật.
- [x] GREEN: sửa tối thiểu `traodoi.py`, guidance `install.py`/`traodoi_bridge.py`, cập nhật kỳ vọng cũ trong `test_discussion_delivery.py`, `test_trusted_decisions.py`; thêm `test_discussion_unlimited.py` và acceptance tái sử dụng cùng ca CLI trên EXE.
- [x] Kiểm liên quan rồi toàn suite `python -B -m unittest discover -p 'test_*.py'`. Review độc lập phạm vi/state/gates sau khi có diff, không dùng assertions chuỗi thay POST thực.
- [x] Tăng VERSION/notes/docs/test identity 1.0.13. Commit sạch có Co-Authored-By; build snapshot và giữ hash/manifest/compiler receipts. Không ghi đè bytes 1.0.12.
- [x] Kiểm EXE mới bằng regression thật: hai phía >3, agree giữa read/send, snapshot/dedup, wake/ACK/authority. Package audit, GUI/resource/version; Setup mới/nâng/cài lại/hạ bản trên hồ sơ tạm.
- [x] Nếu tất cả đạt: backup 1.0.12 + dữ liệu/cấu hình; cài và mở lại đúng dự án, verify PID/path/build/hash/history. Cập nhật current nội bộ, không publish mạng. Nếu chưa cài ghi rõ.
- [x] Báo cáo nguyên nhân, RED/GREEN, SHA, artifact path/version/build/hash và giới hạn live Desktop. Commit bàn giao.

## Tiến độ

Nguồn đã vá nguyên nhân consensus gây tắt. Test RED tái hiện generated POST bị trần 3 lượt ở cả hai agent; giữ log `.local-test/unlimited-013/red-fixture-corrected.txt`. Cập nhật fixture cũ khi restart Discussion để dùng snapshot bao phủ đúng tin owner mới.

Review độc lập phát hiện thêm POST đã soạn trước CHỐT còn lọt khi dưới cap và manual debate bật. Đã thêm test RED (`red-decision-boundary.txt`), chặn snapshot trước owner decision mới ngay trong thread lock; kiểm câu hỏi owner sau CHỐT vẫn được trả lời bằng snapshot mới. Không tự nâng snapshot/retry. Đã sửa tài liệu còn mô tả consensus dừng Discussion; reviewer tái kiểm không còn phát hiện nguồn trong phạm vi vừa sửa (`independent-review.md`).

Focused command: `python -B -m unittest test_discussion_unlimited test_discussion_delivery test_discussion_authority test_trusted_decisions test_reply_attribution`: **95 tests, OK, 115.251s, exit 0**, log `focused-green.txt`. Hook fixture dùng Stop thường cho wake đầu, active Stop tiếp theo để kiểm không lặp (active Stop không có receipt vốn bỏ qua tin cũ đúng thiết kế). Chưa build/cài 1.0.13; đang chạy full suite, chuẩn bị helpers pipeline chỉ official.

Full suite lượt đầu: 439 tests, 341.273s, hai assertion chuỗi cũ trong `test_traodoi.py` thất bại (`source-final-green.txt`). Output thực đã dùng nhãn có dấu chung và tách giới hạn/“người chốt”; cập nhật kỳ vọng, thêm helper `round_limit_label` vào vùng kiểm dấu tiếng Việt, vẫn kiểm cả hai chuỗi. Hai test đó đã đạt 2/2, 2.794s (`display-expectations-green.txt`). Không sửa sản phẩm để chiều test cũ; đang chạy lại full suite vào `source-verified.txt`.

Full suite cuối: **439 tests, OK, 346.170s, exit 0**, cùng lệnh chuẩn trên (`source-verified.txt`). Version, hướng dẫn và test identity 1.0.13 đã đồng bộ. Chuẩn bị commit nguồn sạch để build; chưa có artifact hay cài đặt 1.0.13 tại mốc này.

Hoàn tất: build commit `8d15d74fc88a3197c1ed2e020da8f5ae871f5448`, 280.45s, build `79955c9aec047cfc1788f61b`. 953 file audit khớp; bảy nhóm acceptance EXE đều exit 0, năm kịch bản Setup đạt. Đã backup và cài 1.0.13, mở lại GUI PID 46808 đúng project/kênh, giữ 11 tệp lịch sử. Helper kiểm mở GUI ban đầu đọc heartbeat khởi động trước khi chọn việc; đọc lại cùng PID xác nhận đúng kênh, không chạy lại Setup/GUI. EXE đã cài đạt 7 regression, 28.526s. `current` nội bộ đã cập nhật; không publish/push. Bằng chứng và giới hạn tại `docs/releases/1.0.13.md`.
