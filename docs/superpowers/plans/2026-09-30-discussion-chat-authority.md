# Quyền Thảo luận và phản hồi Chat

**Goal:** Tách trả lời hữu hình, điều tra chỉ đọc và thực thi; ACK không xóa nợ trả lời chủ dự án.
**Architecture:** Giữ JSONL, cursor, frozen snapshot và khóa lệnh hiện có. GUI/CLI owner ghi `owner_intent=discussion|chat`; bridge phát `TRAODOI_DISCUSSION=thread:index` và `TRAODOI_DISCUSSION_SCOPE=read_only` ngay trước đúng nội dung mới. Nội dung/tiền tố văn bản không sinh quyền. Nợ chủ dự án chỉ được giải quyết bằng bài hữu hình có snapshot phù hợp; ACK chỉ dành cho lượt phản biện không cần trả lời.
**Tech Stack:** Python stdlib, unittest, nguồn bridge và phiên Desktop thật. Không framework mới.

## Phạm vi và baseline

- Nhánh `codex/fix-discussion-chat-authority`, base `2e885d0d4484e77b4ccbb2f8434ac2c0d8bf095d`, workspace sạch lúc bắt đầu.
- Nguồn hiện 1.0.11; runtime cài là 1.0.10/build `3e935aa5ea47c1ec9b12cea1`. Biên nhận 1.0.10 trỏ commit `e6a7efd60fb62374c30323c1c198436379ccbff5`. Cần xác minh hash runtime và so đúng hàm liên quan, không coi hai phiên bản tương đương.
- Chỉ sửa nguồn và kiểm thử. Không build/cài/publish/push, không sửa global AGENTS/Claude settings hoặc bus `.traodoi` thật. Join bắt buộc của lượt này đã trả rỗng; không lặp.
- Điều tra được đọc nguồn/log và thử nghiệm cô lập; không thay sản phẩm/triển khai/campaign/dữ liệu nghiệp vụ nếu thiếu quyền thực thi riêng. Quyền trực tiếp của người dùng vẫn giữ.
- Lịch sử hoặc tin chỉ chứa `[THẢO LUẬN]` không được nâng thành grant mới; chủ dự án dùng thao tác Thảo luận mới. Không backfill lịch sử để cấp quyền.

## Các bước

- [x] Đối chiếu runtime/biên nhận và phạm vi source khác nhau; lưu kết quả private tại `.local-test/discussion-authority/`.
- [x] RED: 11 test mới, 8 thất bại trước sửa (`red.txt`); có owner intent, Chat+DEBATE=NO, ACK cũ/ghi tay, snapshot cũ, duplicate, giả metadata/agent/peek/lịch sử/decision.
- [x] GREEN: sửa `traodoi.py` (`discussion_active`, GUI send/new/post, parser, `_render_read`, `_reply_through`, `reply_status`, `_reply_debt_messages`, `cmd_ack`/replay gate). 11 test ban đầu qua (`green-core.txt`). Không đổi chỉ số message/decision.
- [x] Sửa đồng bộ `install.py::_codex_block_command`, `context_banner` cho cả Claude/Codex, wake `traodoi_bridge.py`, README và hướng dẫn. Owner reply bắt buộc dù DEBATE=NO; thiếu thông tin phản hồi rõ; Thảo luận điều tra+phản biện có chứng cứ; CHỐT mới cấp thực thi.
- [x] Cập nhật test cũ khóa hành vi ACK im lặng và fixture Thảo luận dùng intent tường minh; lệnh chuẩn full suite 427/427, exit 0. Giữ log các lần lỗi.
- [x] Review độc lập các biên quyền/snapshot; hai finding đã sửa, reviewer kiểm lại 16/16 và probe chỉ số thành công.
- [x] Actual flow **Codex và Claude Desktop** trên project/bus thử: cả hai có Chat hữu hình và đọc/probe/POST Discussion; Claude phản biện, Codex kiểm lại và đáp. Đối chiếu receipt/file/hash trong báo cáo diagnostics. Phạm vi chỉ manual join bằng ID thử; chưa có bằng chứng auto wake/phiên Desktop tự chọn bus.
- [x] Báo riêng source/test/build/install/live trong `docs/diagnostics/2026-09-30-discussion-chat-authority.md`; bàn giao nguồn+test+plan bằng commit có Co-Authored-By. Phần live chưa hoàn tất ghi rõ, không suy từ test xanh.

## Phối hợp

Agent `isolated_agent_flow` chỉ chuẩn bị khả năng nghiệm thu, không sửa sản phẩm/gửi tin/thay cấu hình live. Người dùng xác nhận dùng Claude Desktop, vì vậy không dùng đăng nhập CLI làm điều kiện nghiệm thu. Quy trình thay thế ở `desktop-test-plan.md`; lời nhờ Claude nằm trong `CLAUDE-DESKTOP-TEST.txt`. User tự dán vào Desktop. Parent xử lý protocol/TDD và phía Codex thật.

Review độc lập `authority_review` phát hiện hai lỗi: GUI khóa THẢO LUẬN ở chế độ việc mới; đóng/mở lại hồi sinh ý định Thảo luận cũ. Đã thêm hai test RED (`review-red.txt`), sửa cả `arm_new`/`work_item_controls` và đọc ranh giới đóng từ event log. Reviewer xác nhận đã sửa cả hai, không thấy lỗi bổ sung trong phạm vi kiểm.

## Kết quả

- Runtime 1.0.10 khớp 953 file manifest. Các hàm phân quyền/ACK liên quan giống commit biên nhận e6a7efd và baseline 2e885d0; `_render_read` khác do vá wake trước. Không tuyên bố hai build hoàn toàn tương đương.
- 115 test liên quan + 17 test delivery qua. Full suite lần đầu 425 test: 9 failure/5 error, gồm assertion template cũ, fixture ACK owner cũ, một lỗi test writer mới dùng sai kiểu, và INSTALL.cmd fallback cần kiểm lại riêng. Giữ nguyên log lỗi; không coi full suite đã qua.
- Kết quả cuối: full suite **427/427, OK, exit 0** (163.501s, `full-final.txt`). Ca INSTALL.cmd giả qua ngoài sandbox, thất bại trong sandbox cả Python 3.13/3.14; không sửa mã launcher. Sau tối ưu tính discussion một lần/thread, nhóm protocol **93/93, OK, exit 0** (`final-protocol.txt`).
- Bus `.local-test/discussion-authority/desktop/bus` có hai project Chat/Discussion dữ liệu giả. Codex gửi hai POST đầu (22:21:12/13), Claude có hai receipt khớp readback (22:26:53/22:30:07), Codex kiểm và đáp lại (22:32:08). Có output probe và 8 hash fixture nguyên vẹn. Session thử là ID thay thế; không chứng minh hook/wake tự động.
- Helper `desktop_presence.py` chỉ giữ trạng thái hai project fixture tối đa một giờ; không queue agent hoặc chạm bus thật. Dừng bằng file `desktop/stop-presence` khi xong.
- Chưa build, cài, publish hoặc push trong task này.
