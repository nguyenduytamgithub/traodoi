# Sửa quyền Thảo luận và nghĩa vụ phản hồi Chat

## Phạm vi và đối chiếu

Nhánh `codex/fix-discussion-chat-authority`, base `2e885d0d4484e77b4ccbb2f8434ac2c0d8bf095d`.
Chỉ sửa nguồn và kiểm thử; không build EXE, cài đặt, publish/push, sửa global
Claude settings/hook hoặc hướng dẫn của riêng máy.

Bản cài đang là 1.0.10/build `3e935aa5ea47c1ec9b12cea1`: 953 file khớp manifest.
Biên nhận build trỏ source `e6a7efd60fb62374c30323c1c198436379ccbff5`.
AST các hàm `_codex_block_command`, `discussion_active`, `reply_status`,
`_reply_through`, `cmd_ack`, `context_banner`, `queue_codex_once` giống baseline
2e885d0. `_render_read` khác do sửa REPORT/wake trước đó. Bằng chứng này xác nhận
các cơ chế lỗi liên quan dùng chung, không khẳng định toàn bộ nguồn/build tương đương.

## Trước và sau

- Trước: tiền tố văn bản bật chế độ Thảo luận, trong khi hướng dẫn hạn chế cả
  điều tra chỉ đọc khi thiếu CHỐT. Sau: thao tác owner ghi `owner_intent`, lượt
  đọc tiêu thụ mới phát `TRAODOI_DISCUSSION=thread:index` cùng scope `read_only`.
  Không lấy quyền từ văn bản, trích dẫn, peer, peek hay lịch sử đã đọc.
- Trước: ACK im lặng tính là đã trả lời chủ dự án. Sau: nợ chủ chỉ được giải
  quyết bằng bài hữu hình có snapshot; lệnh ACK từ chối khi còn nợ, kể cả tin
  mới đến sau join. ACK cũ không xóa nợ hoặc chặn câu trả lời cần gửi.
- Giữ frozen reply-through/decision-index, chống ghi trùng, khóa phiên/dự án,
  một lượt review và giới hạn CHỐT. Không tự gửi lại khi mất receipt.
- Đồng bộ installer, banner cho Claude/Codex, wake và tài liệu. Thảo luận phải
  điều tra và phản biện có chứng cứ; không tự cấp sửa sản phẩm/triển khai/campaign
  hoặc ghi dữ liệu nghiệp vụ. Quyền trực tiếp của người dùng vẫn giữ.
- Review độc lập phát hiện và đã sửa thêm đúng luồng: nút Thảo luận bị khóa ở
  Việc mới; đóng rồi mở lại khôi phục ý định Thảo luận cũ. Có test RED/GREEN.

Điểm nguồn chính: `traodoi.py` (`discussion_request`, `reply_status`, `cmd_ack`,
`_render_read`, `send_say`, `work_item_controls`), `install.py::_codex_block_command`,
`traodoi_bridge.py::queue_codex_once`. `accept_discussion_exe.py` chỉ cập nhật
fixture theo intent mới; chưa chạy nghiệm thu EXE.

## Bằng chứng kiểm thử

Python: `D:\TraoDoi-Build-20260911\Python314\python.exe`.

```powershell
& 'D:\TraoDoi-Build-20260911\Python314\python.exe' -B -m unittest discover -p 'test_*.py'
```

- RED trước sửa: 11 test mới, 8 failure, không error; log `red.txt`.
- GREEN đầu tiên: 11/11; sau mở rộng và review: 16/16 ca quyền/ACK.
- 115 test liên quan và 17 test delivery qua trước lượt full.
- Full lần cuối: **427 test, OK, exit 0, 163.501 giây** (`full-final.txt`).
  Chạy ngoài sandbox sau khi ca INSTALL.cmd giả bị sandbox chặn lặp lại trên
  Python 3.13 và 3.14 nhưng qua ngoài sandbox. Không sửa INSTALL.cmd để che lỗi.
- Log full lần đầu 425 test có 9 failure/5 error vẫn được giữ: fixture ACK cũ,
  assertion hướng dẫn cũ, một test writer truyền sai kiểu và ca sandbox nêu trên.
  Không coi lần chạy đó thành công.
- Sau tối ưu tính mốc discussion một lần cho mỗi thread, chạy lại nhóm protocol
  liên quan: **93 test, OK, exit 0**, 69.556 giây (`final-protocol.txt`).

Các log và biên nhận máy nằm tại `.local-test/discussion-authority/` (private,
ignored). Review độc lập có `review.md`; đã kiểm lại hai finding và probe chỉ số
với ACK/report/close/reopen/decision, không thấy lỗi bổ sung trong phạm vi đó.

## Nghiệm thu agent thật và giới hạn

Hai project `desktop/chat` và `desktop/discussion` dùng dữ liệu giả dưới
`.local-test/discussion-authority/`, bus riêng `desktop/bus`. Tạo sự kiện bằng
nguồn ứng dụng, không dùng kênh/campaign/khách hàng thật.

Codex trong Desktop đã join nguồn bằng session thử, đọc file và chạy hàm thật:
fixture đếm ID cho kết quả 2 thay vì 3 do lower() gộp Ab/ab. Đã POST phản hồi Chat
và kết quả điều tra Discussion qua đúng launcher sinh sẵn: exit 0, receipts
`desktop-chat-20260930 from=codex through=1` lúc 22:21:12 và
`desktop-discussion-20260930 from=codex through=1` lúc 22:21:13 ngày 30/09/2026.
Readback xác nhận hai bài đã lưu. File chứng cứ: `desktop/codex-evidence.json`.

**Hai ca manual qua Claude Desktop đã có bằng chứng.** Người dùng chuyển quy
trình `CLAUDE-DESKTOP-TEST.txt` vào Claude Desktop; Claude lưu output join/probe,
exit code và receipt trong `desktop/claude-evidence.txt`. Đã đối chiếu với JSONL:
- Chat: `from=claude through=2`, 22:26:53 ngày 30/09; trả lời hữu hình dù
  `USER_REPLY_DUE=YES`, `DEBATE_REPLY_ALLOWED=NO`.
- Discussion: `from=claude through=2`, 22:30:07; nhận grant read_only không có
  decision, đọc code/log và chạy probe trong bộ nhớ, phản biện bộ ca Codex.
- Codex tự kiểm lại ba probe bổ sung và gửi lượt đối chiếu `through=3` lúc
  22:32:08, receipt exit 0. Chỉ ra chính xác hai ca khoảng trắng giữa/NFC–NFD
  không bắt được casefold; ca hoa/thường mới bắt được. Không dựng bất đồng giả.
- Cả 8 file fixture của hai project giữ nguyên SHA-256. Không sửa sản phẩm
  hoặc fixture trong phiên Thảo luận. Đã có phản hồi Chat của cả hai và đối chiếu
  hai chiều trong Discussion; không chỉ là assertion chuỗi/test tự động.

Session ID thay thế của fixture chỉ chứng minh **manual source join qua Desktop**;
không chứng minh hook/wake Desktop tự động. Không yêu cầu đăng nhập CLI riêng.
Chứng cứ lượt đối chiếu: `desktop/codex-rebuttal-evidence.json`. Helper giữ trạng
thái fixture được yêu cầu dừng sau khi đối chiếu xong, không để chạy nền vô hạn.

Các bộ cài candidate 1.0.11/0.0.11 đã có trước task này chưa chứa sửa đổi này.
Bản đang cài vẫn chưa được nâng cấp bởi task này. Không đồng nhất test nguồn,
nghiệm thu manual, build và cài đặt.
