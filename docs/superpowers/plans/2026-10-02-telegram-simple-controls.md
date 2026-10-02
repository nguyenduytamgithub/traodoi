# Telegram 2.0.1 → 2.0.2 — thao tác như app

> Thực hiện inline với executing-plans, TDD và một lượt review độc lập sau sửa. Chủ đã yêu cầu triển khai trải nghiệm dễ dùng và cho phép nâng cấp để dùng thử; không hỏi lại lựa chọn triển khai.

**Goal:** Mở bot thấy hội thoại hiện tại và nút thao tác chính, không cần gõ lệnh slash; chức năng ít dùng nằm trong Cấu hình.

**Architecture:** Dùng controller/outbox/GUI dispatcher hiện có. Bàn phím Telegram cố định chỉ điều hướng hoặc bắt đầu soạn; mọi ghi lịch sử vẫn qua frozen OwnerActions và xác nhận hiện có. Không thêm Mini App/framework/service.

**Tech Stack:** Python hiện tại và Telegram ReplyKeyboardMarkup/InlineKeyboardMarkup.

## Thiết kế đã đối chiếu yêu cầu

- Hàng nút cố định cuối theo góp ý tiếp của chủ: Chat / Thảo luận / CHỐT; Việc mới / Danh sách việc; Xem tin nhắn / Cấu hình. Gõ văn bản và bấm gửi Telegram là Chat mặc định khi không có bản nháp. Nút Chat chỉ chuyển chế độ, không gửi nội dung; nháp đang có phải được giữ hoặc hủy rõ ràng. Tên Công việc / Hội thoại của 2.0.1 vẫn nhận để tương thích bàn phím cũ.
- Cấu hình chứa đổi dự án, hậu tố, cho/dừng trao đổi, thêm lượt khi hợp lệ, đóng/mở lại, trạng thái và trợ giúp. Các bước soạn/xác nhận tiếp tục dùng nút inline, luôn có Hủy.
- Lần ghép đầu hoặc nâng cấp UI: khi đúng một dự án được phép và đang mở, lấy ngay view PC, đưa hội thoại gần nhất và bàn phím chính. Nhiều dự án chưa chọn phải hiện nút chọn tên dự án; không yêu cầu gõ lệnh.
- Tiếp tục mirror message/decision/report tự động. Lịch sử bắt đầu từ phần mới nhất, có nút đọc cũ hơn; không bắt đọc từ trang đầu nhiều ngày trước. Hiển thị tên việc và nhãn tiếng Việt thay cho enum/đường dẫn dài trong luồng chính.
- PC đổi việc: tự cập nhật phần đọc nếu không có bản nháp. Lần Chat đầu sau đổi đích phải xem lại đích trước khi gửi; các lệnh/nút snapshot cũ vẫn bị chặn. Có bản nháp thì giữ nguyên, thông báo có nút hủy soạn và theo PC; không tự chuyển nội dung sang việc khác.
- Kết quả lưu, lỗi và hướng dẫn có nút tiếp tục; không bắt gõ `/projects`, `/menu` hoặc `/history`. Giữ slash làm tương thích, không quảng bá trong luồng chính.
- Bàn phím cố định gửi text từ chính tài khoản đã ghép; chỉ nhận chính xác các nhãn nút cho điều hướng/soạn, không cấp quyền thực thi từ văn bản. Forward/quote/suffix/body không thành callback; CHỐT vẫn cần xác nhận riêng.
- Góp ý bổ sung của chủ: mỗi tin Telegram phải nhận ra người gửi. Đưa Bạn / Claude / Codex lên dòng đầu; phân biệt báo cáo thực hiện và review. Tin dài chia nhiều phần phải lặp nhãn người gửi ở từng phần; áp dụng cho tin mới, lịch sử và bản xuất.

## Phạm vi và trình tự

- [x] TDD: test mới `test_telegram_usability.py` dùng home tạm và fake duy nhất HTTP boundary. RED cho auto mở sole view + lịch sử, menu ít nút/config riêng, không slash, PC đổi việc/draft, nút không gửi vào lịch sử, history mới nhất và chống gửi trùng.
- [x] Sửa `traodoi_telegram.py` có giới hạn: markup bàn phím, điều hướng, sync view và nội dung hiển thị. Điều chỉnh test fixture/menu cũ khi cần, không làm yếu kiểm quyền/snapshot.
- [x] Nhóm controller/đồng bộ/usability 46 test đạt. Review độc lập context/confirm/nonce khép hai lỗi F1/F2 sau một lượt vá; owner/suffix nằm trong full suite cuối.
- [x] Tăng `traodoi_version.py` thành 2.0.1, cập nhật README/CHANGELOG/hướng dẫn. Full suite 598 tests OK (skip 1), build pinned toolchain, Setup cô lập và EXE guards 13 tests đạt.
- [x] Sao lưu runtime/config/home 2.0.0 và cài 2.0.1; manifest đúng, 15 tệp lịch sử/tùy chọn/token/cấu hình ghép không đổi. Kiểm thật phát hiện lỗi bộ đếm worker; Task 2 xử lý cho 2.0.2.
- [x] Telegram đã nhận bàn phím bảy nút 2.0.2 (message_id 72), tin Codex/Claude (73/74); worker do GUI tự sinh đã running. Đã ghi rõ giới hạn: chưa trực tiếp kiểm màn hình điện thoại hoặc đối đáp AI thật.
- [x] Commit có Co-Authored-By và bàn giao bằng push thường lên nhánh private hiện tại; đối chiếu HEAD với remote ở bước bàn giao. Biên nhận nguồn/test/build/cài/API riêng tại `docs/receipts/2026-10-03-telegram-simple-controls.md`.

## Nghiệm thu cụ thể

1. Session trống + một live view + message cũ: sync tự đặt đúng context, gửi tin gần nhất và persistent keyboard, không sinh owner job hay tiêu thụ cursor.
2. Bấm Thảo luận/CHỐT trên bàn phím tạo draft; body tiếng Việt giữ nguyên; xác nhận CHỐT trùng chỉ một event. Nhãn nút không thành Chat. Tin thường vẫn vào GUI một lần.
3. Cấu hình xuất hiện riêng, trở lại Hội thoại bằng nút; suffix/allow/close vẫn có cùng hàng rào.
4. Đổi thread PC khi nháp: không mất nháp, không post sang đích mới. Không nháp: cập nhật đọc, tin Chat đầu cần xác nhận đúng đích; button/queued job cũ không hồi sinh.
5. Sync lặp/restart cùng view không xả lại lịch sử. REPORT/review mới vẫn xuất ra, không bỏ hoặc tự lặp khi timeout chưa rõ.
6. API server chấp nhận reply markup thực tế sau cài; người dùng còn phải xác nhận bố cục và lượt thao tác trên thiết bị của họ.

Phương án chọn: native reply keyboard + inline xác nhận. Chỉ inline dễ trôi khỏi màn hình khi có tin mới; Mini App phát sinh giao diện/web không cần thiết. Dùng API Telegram chính thức, không sửa quyền hệ thống.

### Task 1: Telegram controller and interaction tests

Implement the design and acceptance criteria above in `traodoi_telegram.py`. Own controller and `test_telegram_actions.py`, `test_telegram_sync.py`, `test_telegram_usability.py` only. The eight usability regression tests have already failed by assertion against unchanged production source; RED evidence: `.local-test/telegram-v2/usability-red-2.log`. Preserve all existing authentication, frozen context/request, stale nonce, draft revision, duplicate update, uncertain-send and dispatcher guards. Adjust old UI fixture/tests only for the deliberate menu change, never remove their safety assertions. Add focused real-core regression coverage if implementation reveals a gap. Do not build/install, touch real home, call Telegram or post TraoDoi. Root handles docs/version/build/install in parallel. Python: `D:\TraoDoi-Build-20260911\Python314\python.exe -B -m unittest test_telegram_actions test_telegram_sync test_telegram_usability`. Commit only owned files with `Co-Authored-By: OpenAI Codex <codex@openai.com>`; report tests and remaining limitations in the assigned report file.

### Task 2: Successful worker starts must not exhaust failure budget

Live validation after installing 2.0.1 found `worker-launch.at=1790960104.453951, attempts=3`, followed by successful `worker-status.at=1790962782.6629322, state=running`. Closing and reopening GUI left no worker because ensure_worker caps total launches permanently. This is a pre-existing launch-budget bug exposed by the actual upgrade.

- [x] TDD and minimal repair in `traodoi_telegram_ui.py` / `test_telegram_setup.py`: count consecutive failed starts; a later running heartbeat proves the previous start succeeded. Preserve freshness, cooldown, launch lock, three failed-attempt cap and force behavior. No new scheduler/framework or process polling. Commit 4af6ee6; independent review passed 11 tests and boundary probes.
- [x] Focused independent review, final tests, build 2.0.2. Extended compiled acceptance fixture with persisted attempts=3 and a later successful heartbeat; real compiled GUI started worker. Full suite 607 tests OK (skip 1), EXE 13 tests OK; Setup upgrade/reinstall/rollback acceptance PASS.
- [x] Backed up runtime/config/home, installed tested Setup 2.0.2; 15 history/preferences/pairing files unchanged. GUI10848 automatically started worker89696; Telegram accepted seven-button keyboard and named messages. Private Git delivery is the final item above.

Temporary recovery during this repair used the installed `TraoDoi-GUI.exe --home ... telegram-worker` in a hidden process, retaining the existing holder lock and real GUI lifecycle. This is not the final acceptance of automatic restart. Version 2.0.1 bytes remain identified by their recorded hash; the source repair is 2.0.2.

### Task 3: Explicit Chat and clear main labels

User asked what Công việc/Hội thoại mean and where Chat is. Agreed scope was clarified in reply: add Chat; rename current emitted labels to Danh sách việc and Xem tin nhắn. Main rows: Chat / Thảo luận / CHỐT; Việc mới / Danh sách việc; Xem tin nhắn / Cấu hình. Old label input remains compatible. Pressing Chat alone never posts a user message. Existing draft must remain until explicit keep/resume/cancel choice; stale cancel cannot erase newer draft, and cancel never claims to undo a queued request. TDD and bounded review, no new storage framework or agent changes. Root owns docs/version/build; implementer owns controller/tests only.

Completed at b9eaf52 after bounded T3-F1 fix/re-review: trusted terminal rejection permits explicit local discard; pending/applying/uncertain and mismatched receipts remain protected. Scoped 62 tests pass; independent six tests and receipt/context probes pass. See final receipt for build/install/API evidence.
