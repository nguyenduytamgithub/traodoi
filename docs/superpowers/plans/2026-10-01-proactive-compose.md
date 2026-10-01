# Lượt chủ động có snapshot — kế hoạch 1.0.15

> **For agentic workers:** Use superpowers:executing-plans, thực hiện tuần tự và cập nhật ledger này. Chủ đã duyệt sửa, build và cài 1.0.15 trong yêu cầu hiện tại.

**Goal:** Agent có bằng chứng mới được chủ động gửi một tin trong cuộc trao đổi đang được chủ cho phép, kể cả sau ACK.

**Architecture:** Thêm CLI `compose --as --project --session`; giữ `join` không tự cấp lượt. Lưu một sự kiện cấp lượt trong JSONL hiện có dưới khóa ghi thread. POST sinh sẵn mang token, mốc đóng băng và file riêng; kiểm lại phiên, phạm vi và hạn mức ngay lúc ghi. Không thêm dependency, server, framework hoặc UI CHỐT nhanh.

**Tech Stack:** Python chuẩn, JSONL, khóa giao dịch hiện có; unittest, Nuitka/NSIS hiện có.

## Ràng buộc và thiết kế

- Chỉ discussion_active hoặc open + debate_allowed + còn lượt. Không nhận quyền từ chữ trong body. Compose không cấp CHỐT, REWORK hay review tự động.
- Chỉ phiên đã bind đúng project/channel còn sống; compose không bind thay phiên khác. Có nghĩa vụ trả lời hiện tại thì dùng join trước.
- Một POST chủ động thành công cho mỗi agent cho tới tin message mới của chủ hoặc đối tác. ACK, REPORT, xin compose lại không reset hạn mức.
- Xin lại khi chưa gửi trả cùng lượt/mốc/file; không xóa bản nháp. Sau khi gửi, replay bị chặn dưới cùng khóa với append. Token không phải hệ thống bảo mật chống người sở hữu sửa file local; nó tránh nhầm/làm giả giao thức trong nội dung tin.
- Tại POST, kiểm token/mốc/phiên hiện đang sở hữu, hạn mức, thay đổi điều phối sau cấp lượt và snapshot. Tin đến sau snapshot không bị xóa nghĩa vụ; CHỐT/dừng/đóng/mở lại vô hiệu lượt cũ. Không thêm lịch sử/epoch của binding: nếu quay lại đúng phiên/kênh cũ và snapshot chưa bị điều phối vô hiệu, lượt chưa gửi vẫn có thể dùng; đây không cấp thêm quyền thực thi.
- Sự kiện cấp lượt không phải message/report, không đánh thức agent; POST đã lưu đánh thức như tin thường. Cursor không tiến lên chỉ vì compose; compose không phát lại authority lịch sử.
- Join im chỉ nhắc đồng thuận mới nhất sau CHỐT gần nhất, không sinh lệnh, không tạo vòng đánh thức.
- Đồng bộ banner, installer Codex, wake/hook và tài liệu. Quyền trực tiếp chủ đã giao vẫn giữ; không tự tạo structured decision từ lời “làm đi”.

## Các bước và ledger

### 1. Tái hiện và bảo vệ giao thức
- [x] Tạo `test_proactive_compose.py`, fixture home tạm: owner discussion #2, Claude AGREE #3, Codex AGREE #4, Claude ACK through=4. Join không có POST; compose phải có POST.
- [x] Chạy RED trước sửa: `python -B -m unittest test_proactive_compose -v` và lưu log local (`red.log`: 11 test / 13 failure có subtest; chưa có compose và chưa có hint).
- [x] Test generated launcher thật: save một lần, peer wake và join có POST; lần chủ động tiếp bị từ chối; 2 tiến trình gửi cùng lệnh chỉ một saved.
- [x] Test đóng/dừng/reopen, sai phiên/project, giả token/mốc, tin owner đến sau snapshot, CHỐT sau snapshot, ACK/report không reset, external message reset, không phát DECISION/REWORK từ compose và nhắc chỉ mang thông tin.

### 2. Sửa tối thiểu
- [x] `traodoi.py`: helpers kiểm điều kiện/hạn mức; `cmd_compose` giữ khóa thread, append grant `{kind: compose_grant, from, token, session, project, reply_through}`. POST mang `--compose-token`; kiểm grant mới nhất trước append, cho bằng mốc ACK duy nhất khi grant hợp lệ, ghi token trong message để chặn replay.
- [x] `_render_read` thêm nhắc khi quiet có consensus chưa CHỐT, không thay cursor/authority. `install.py`, `traodoi_bridge.py`, banner và `docs/TRAODOI.md` mô tả compose chỉ khi có bằng chứng mới; giữ không retry kết quả chưa rõ.
- [x] Test mới + Discussion: 23 tests OK / 81.093s (`new-flows.log`). Rà soát độc lập lần cuối không còn phát hiện cần sửa; full suite bên dưới bao gồm các nhóm snapshot/decision/review.

### 3. Phát hành và cài
- [x] Tăng VERSION 1.0.15, README/CHANGELOG/ghi chú; thêm `accept_compose_exe.py` chạy bộ regression qua EXE thật.
- [x] Full suite chuẩn `python -B -m unittest discover -p 'test_*.py'`: 478 tests OK / 282.788s / exit 0, `.local-test/compose-015/full-suite-green.log`; commit sạch với Co-Authored-By trước build.
- [x] Build snapshot Git sạch commit `a8bff50e4e46bc36703fb01ab6cde3d774a6aec1`: 244.68s, build `7132b512da719f069eb78202`. Audit 953 file/version/private markers đạt; 9 nhóm EXE exit 0 và 5 tình huống Setup thật đạt trong home riêng.
- [x] Backup `D:/TraoDoi-PhatHanh/rollback/1.0.14-before-1.0.15-20261001-171348`. Đóng GUI bình thường, không kill agent/hook; Setup exit 0. Xác minh 11 file lịch sử, 4 file bảo vệ, merge/shortcut; GUI PID 5908 đúng salework-auto, Responding=True. EXE đã cài: 14 tests OK / 41.815s trên home tạm.
- [x] Current local và versions/1.0.15 cùng hash candidate; biên nhận [1.0.15](../../releases/1.0.15.md). Không phát hành mạng/DEMO. Test giao thức/EXE/Setup đạt; hai Desktop AI tự đối đáp/review sau nâng cấp chưa kiểm, thao tác xác nhận/hủy Setup bằng tay chưa kiểm lại.

## Tự rà kế hoạch

Yêu cầu A/C và năm tiêu chí có bước nghiệm thu tương ứng. B là tùy chọn không nằm trong đợt vá. Không thay quyền CHỐT, cơ chế review, nghĩa vụ Chat, snapshot thông thường hoặc trạng thái dữ liệu thật trong test.

## Rà soát trong triển khai

- Reviewer độc lập phát hiện POST thường tự viết mốc mới có thể lách quota sau compose. `red-quota.log` tái hiện saved sai; đã thêm chặn POST thường khi không có nghĩa vụ trả lời và regression. Các fixture unlimited trước đây tự đăng tin khi im được chuyển sang generated compose/join, giữ kiểm tra mốc cũ sống qua đồng thuận của đối tác.
- Reviewer nêu đổi binding rồi quay về cùng session. Phạm vi được làm rõ ở trên: kiểm đúng binding hiện tại, giữ snapshot; không thêm hệ thống epoch vì yêu cầu không đòi hủy lịch sử mọi lần đổi phiên. Đổi sang phiên khác tại lúc POST bị chặn và có test.
- Ba lỗi fixture lần green đầu: hai subtest chưa đóng việc trước đó nên reopen bị quy tắc một việc active chặn; một test gọi ACK khi không nợ (đúng là phải từ chối). Đã sửa fixture, không nới bảo vệ sản phẩm. Reopen không tự khôi phục Discussion; legacy debate được bật riêng vẫn theo luật open/debate.
- Full đầu: 478 tests / 275.222s, một lỗi ở fixture `test_debate_only_ack_is_retained_but_owner_arrival_rejects_old_ack`: tin Claude mới tự viết snapshot khi đang im. Đã chuyển fixture sang generated compose launcher, giữ số tin và kiểm tra ACK chặn owner debt. Ca đó chạy lại OK / 1.048s; full cuối 478 tests OK / 282.788s. Log đầu giữ tại `.local-test/compose-015/full-suite.log`.
