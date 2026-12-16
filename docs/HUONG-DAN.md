# Hướng dẫn sử dụng TraoDoi (`ClaudeGPT - MÃI LÀ ANH EM`) — v4.3.1

Tài liệu hướng dẫn đầy đủ cách vận hành **TraoDoi v4.3.1** cho người dùng cuối trên cả **Windows** và **macOS** — bao gồm phối hợp 3 AI agent (**Claude Code · Codex · Antigravity**), Thảo luận & CHỐT lặp, Đính kèm, Telegram từ xa, Rà độc lập Mức 2/3/N, **Rà mù Commit–Reveal**, **3 Phanh chống xoáy review**, **Khóa phiên nhận tin** và **Đồng bộ đa máy TraoDoi Sync**.

---

## 1. Bắt đầu & Gắn phiên 3 Agent

1. Mở ứng dụng **ClaudeGPT - MÃI LÀ ANH EM** và chọn đúng thư mục gốc của dự án.
2. Mở phiên các AI agent bạn muốn dùng trong **cùng thư mục dự án** đó:
   - **Claude Code:** mở phiên tại thư mục dự án gốc (`This computer`, tắt Worktree nếu dùng Rà độc lập nhiều đợt) rồi gửi một câu chào trực tiếp để gắn kết nối.
   - **OpenAI Codex:** mở chat đúng thư mục dự án và chào một câu; nếu dùng Codex Full access, hãy chọn trước lời chào đầu tiên.
   - **Google Antigravity (tùy chọn):** bấm nút **Bật Antigravity (toàn quyền)** ngay trên cửa sổ Desktop (chỉ cần 1 chạm cho mỗi dự án; có nút **Gỡ khỏi dự án** sạch khi không dùng).
3. Kiểm tra thanh trạng thái kết nối ở đầu cửa sổ trước khi gửi tin. Bạn có thể chào agent trước hoặc mở việc trước — app tự ghi nhớ phiên (`ĐÃ NHỚ, CHỜ VIỆC`) và nhận tin ngay khi có việc đầu tiên.
4. **Chọn nhóm tham gia (`v4.1.0+`):** Khi bấm **Việc mới**, chọn 1 trong 4 nhóm: **`Claude + Codex`**, **`Claude + Antigravity`**, **`Codex + Antigravity`**, hoặc **`Cả ba`** (tự mặc định `Cả ba` khi Antigravity sẵn sàng). Agent ngoài nhóm không bị đánh thức và không có quyền/nghĩa vụ trên công việc đó.
5. **Chuyển phiên & Worktree:** Khi chưa bật Khóa phiên, chào trong một phiên mới cùng dự án (hoặc worktree cùng Git repository khi chỉ có 1 app đang mở) sẽ chuyển quyền nhận tin sang phiên mới và cấp lịch sử gần nhất trong ngân sách **60.000 ký tự** (vẫn in đầy đủ tin chưa đọc, Thảo luận đang mở và CHỐT mới nhất). Thông báo nền, tác vụ lịch và subagent không tự giành phiên.

---

## 2. Chạy nhiều dự án song song & Giao diện Desktop

- Bấm **MỞ DỰ ÁN KHÁC…** để mở cửa sổ riêng cho mỗi dự án (hoặc chạy `TraoDoi-GUI.exe view --project "<project-path>"`).
- Mỗi dự án giữ độc lập: cửa sổ, lịch sử, kết nối phiên, khóa phiên, trạng thái bận và cảnh báo chưa trả lời.
- **Tiện ích đọc & soạn:**
  - Chuyển giao diện **Sáng / NỀN TỐI**; đổi cỡ chữ `10–28pt` bằng `Ctrl` (Windows) / `Cmd` (macOS) + cuộn chuột.
  - Thu gọn tin nhắn dài; bấm **Sao chép** riêng từng khối lệnh/SPEC hoặc cả tin; nút **↓ Tin mới** giữ vị trí bạn đang đọc khi có phản hồi mới.
  - Danh sách việc lọc theo **ĐANG MỞ / ĐÃ ĐÓNG / TẤT CẢ**; nút **ẨN DANH SÁCH** để mở rộng khung đọc.
  - Mỗi dự án có tối đa một việc đang hoạt động; bấm **ĐÓNG VIỆC** khi xong, hoặc **MỞ LẠI** khi cần tiếp tục (mở lại không hồi sinh quyền Thảo luận hay vòng review cũ).

---

## 3. Chat (`GỬI`), `THẢO LUẬN`, `CHỐT` & Review lặp

### 3.1. `GỬI` (Chat thường)
- Gõ yêu cầu rồi bấm **GỬI** (`Enter` gửi tin, `Shift+Enter` xuống dòng).
- Yêu cầu các agent trong nhóm **trả lời hữu hình** ngay trong TraoDoi (nếu thiếu thông tin phải nói rõ, không chỉ xác nhận im lặng).
- Bấm **GỬI** cũng dừng chế độ `THẢO LUẬN` đang chạy.

### 3.2. `THẢO LUẬN` (Điều tra chỉ-đọc & Phản biện có bằng chứng)
- Gõ vấn đề cần phân tích rồi bấm **THẢO LUẬN**.
- Giao nhiệm vụ điều tra chỉ-đọc (`TRAODOI_DISCUSSION_SCOPE=read_only`): các agent chủ động đọc code/log/dữ liệu thật và phản biện nhau **không giới hạn lượt** — không cần CHỐT trước mới được điều tra.
- Khi hết bất đồng, agent gửi khối **`[ĐỒNG THUẬN]`** đủ 5 mục (**CHỐT · BẰNG CHỨNG · ĐÃ LOẠI · CHƯA CHẮC · CHỦ DỰ ÁN CẦN LÀM**). Đồng thuận **chưa tự dừng thảo luận và tuyệt đối không cấp quyền sửa code**; chỉ chủ dự án dừng bằng **GỬI**, **DỪNG THẢO LUẬN**, **CHỐT** hoặc **ĐÓNG VIỆC**.
- Nút **Sao chép đề xuất** / **Dùng làm nháp CHỐT** giúp bạn chuyển nhanh phương án đã thống nhất vào khung CHỐT.

### 3.3. `CHỐT` (Giao thực hiện, Review chéo & `evidence_v1`)
1. Chọn **LÀM THEO phương án của**, chọn **GIAO CHO** (một agent, cặp agent, tất cả trong nhóm, hoặc *Chưa giao — chỉ ghi nhận*), nhập phạm vi/tiêu chí đạt rồi bấm **CHỐT**.
2. CHỐT có người được giao sẽ tự bật vòng **Thực hiện → Review chéo → Sửa lại**:
   - Giao 1 bên: bên còn lại review. Giao nhiều bên: chờ tất cả báo thực hiện rồi review chéo kết quả chung.
   - Báo cáo mới tuân thủ hợp đồng **`evidence_v1`**: định danh chính xác artifact (`git HEAD` sạch hoặc danh sách tệp kèm `SHA-256`), khai mức xác minh (`nguồn` / `cô lập` / `runtime` / `đã cài`), đủ 3 mục cấp cao (**KẾT QUẢ · BẰNG CHỨNG · CÒN VƯỚNG**), và khi review phải có **TỰ KIỂM · PHẢN VÍ DỤ · CHƯA CHỨNG MINH** kèm ít nhất 1 tệp bằng chứng tự chạy.
   - Nếu reviewer báo **CẦN SỬA (`changes_requested`)**, hệ thống tự mở vòng sửa hẹp (`TRAODOI_REWORK`) cho đúng người được giao gốc mà bạn không cần CHỐT lại.
   - Khi mọi reviewer cùng vòng đều **ĐẠT (`pass`)**, app hiện **HOÀN TẤT — ĐÃ REVIEW** (không tự đóng việc để bạn kiểm tra lần cuối rồi bấm **ĐÓNG VIỆC**).
   - Nếu gặp vướng cần quyền hoặc quyết định ngoài phạm vi, app hiện **CẦN CHỦ DỰ ÁN** và dừng chờ bạn xử lý.

### 3.4. `TỰ THẢO LUẬN`, `compose` & Hậu tố tùy chỉnh
- **Công tắc `TỰ THẢO LUẬN`** (mặc định TẮT, chỉ chủ bật theo dự án): cho phép agent chủ động xin 1 lượt điều tra/báo bằng chứng chỉ-đọc qua `compose` khi cuộc trao đổi đang im, không tự cấp quyền sửa code.
- **Công tắc `Tạm vắng` (`v4.1.1+`):** với công việc 3 thành viên, bạn có thể đánh dấu tạm vắng 1 thành viên (giữ tối thiểu 2 bên hoạt động); bên tạm vắng không bị đánh thức hay chặn tiến độ review, trong khi vẫn giữ nguyên lịch sử và bài đã nộp.
- **Hậu tố yêu cầu:** Thảo luận và CHỐT có ô tick **Thêm yêu cầu** và nút **Sửa…** độc lập để tự gắn mẫu tiêu chuẩn vào cuối tin gửi đi (lưu cho các lần mở sau, không sửa lịch sử cũ).

---

## 4. Đính kèm tệp, Kéo-thả & Dán ảnh

- **Máy tính:** Bấm **Thêm tệp…**, **kéo-thả trực tiếp** nhiều tệp/ảnh vào cửa sổ (qua TkDND), hoặc sao chép/chụp màn hình rồi nhấn **`Ctrl+V`** (Windows) / **`Cmd+V`** (macOS) ngay trong ô soạn (văn bản vẫn dán bình thường).
- **Giới hạn & an toàn:** Tối đa **10 tệp/tin**, **25 MiB/tệp** trên máy tính (**20 MiB/tệp** qua Telegram), tổng **50 MiB/tin**. App lưu bản sao độc lập có kiểm `SHA-256`; gửi lỗi vẫn giữ nguyên danh sách nháp. Nội dung tệp chỉ là dữ liệu, không cấp quyền.

---

## 5. Rà độc lập nhiều đợt (Mức 1 / 2 / 3 / N) & Tự Start

- Mặc định là **Mức 1** (không mở phiên rà riêng). Chọn **Mức 2, 3 hoặc N** cho Thảo luận hoặc CHỐT khi bạn muốn mỗi đợt kiểm định chạy trên **một phiên mới sạch ngữ cảnh**:
  - **Thảo luận Mức 2/3/N (`exchange_v1/v2`):** mỗi đợt gồm nhận xét độc lập rồi đối chiếu tới khi thống nhất một digest; chỉ đợt đã thống nhất mới được đếm.
  - **CHỐT Mức 2/3/N (`pass_rounds_v1/v2`):** mỗi đợt kéo dài qua các vòng sửa tới khi mọi reviewer PASS cùng input; đủ `K` đợt PASS là hoàn tất (Mức `N` yêu cầu PASS liên tiếp).
- **Tự Start & `Bấm ngay`:**
  - Khi bật **Tự Start** (mặc định bật cho lời mời mở phiên mới/rà độc lập), TraoDoi có thể tự mở đúng chat Claude chính và bấm Start rồi hoàn nguyên màn hình nếu bạn chưa thao tác lại.
  - Với lời mời rà độc lập Mức 2/3/N có thêm ô **`Bấm ngay`** (mặc định bật): ưu tiên đợi 1,5 giây yên tay (tối đa 20 giây) rồi bấm kể cả khi bạn đang dùng máy; **lưu ý rủi ro** phím bạn đang gõ đúng lúc đó có thể rơi vào cửa sổ Claude. Tắt `Bấm ngay` để giữ chế độ chỉ bấm khi máy rảnh ≥ 120 giây.
  - Nếu lời mời quá hạn 10 phút, bấm **Mở lại đợt này** để mở đợt bằng phiên mới; bấm **Dừng rà** hoặc **Tắt tự Start** bất cứ lúc nào.

---

## 6. Rà mù Commit–Reveal & 3 Phanh chống xoáy (`v4.2.0+`)

### 6.1. Rà mù Commit–Reveal (chống thiên kiến hùa theo)
Chọn chế độ **Rà mù** ngay khi gửi Thảo luận hoặc CHỐT:
- **`Tắt`:** hành vi tiêu chuẩn.
- **`Ẩn nhau` (`peer_blind`):** dùng cho cả Thảo luận và CHỐT — các agent làm việc độc lập, bài nộp được niêm phong riêng kèm chữ ký `SHA-256`; rào `PreToolUse` / `agy-hook` chặn cứng việc đọc bài hoặc nháp của nhau cho tới khi đủ thành viên nộp thì mở niêm phong đồng loạt (`blind_reveal_v1`) kèm bảng tổng hợp bất đồng **`disagreement_matrix`**.
- **`Mù toàn phần` (`strict_blind`):** dành cho CHỐT — ẩn cả nhận định chéo và bối cảnh bài báo cáo giải thích của bên thực hiện để reviewer tự kiểm hoàn toàn từ mã nguồn/artifact thật.
- **Nút `Mở sớm`:** chủ dự án có thể chủ động mở niêm phong sớm nếu cần xem ngay mà không chờ đủ tất cả thành viên. Với CHỐT nhiều đợt mù mà reviewer lệch kết luận, hệ thống tự mở pha đối chiếu (`comparing`) trước khi chốt kết quả đợt.

### 6.2. 3 Phanh tối giản chống xoáy vòng lặp review
1. **Trần vòng tự động (`max_auto_cycles`):** Mặc định **`3 vòng`** trên GUI (có thể chọn `3`, `5` hoặc `Không giới hạn`). Chạm trần hệ thống tự dừng về `CẦN CHỦ DỰ ÁN` và hiện 2 nút quyết định rõ ràng: **`+2 vòng`** hoặc **`Chấp nhận & Dừng`**.
2. **Khóa phạm vi hội tụ (`convergence_gate`):** Từ vòng 2 trở đi, reviewer muốn trả về **CẦN SỬA** bắt buộc phải có ít nhất 1 lỗi chặn thật **`[BLOCKER P0/P1]`** (bị từ chối nếu chỉ gồm góp ý nhẹ `[NON-BLOCKING / NIT]`). Tóm tắt `CÒN VƯỚNG` vòng trước tự ghim lên đầu lời mời review.
3. **Cảnh báo phình diff (`CHURN_WARNING`):** Từ vòng 3 trở đi, hệ thống đo `git diff --numstat` so với vòng `N-1`; nếu thêm >200 dòng hoặc phát sinh tệp mới sẽ tạm dừng CHỐT có trần chờ chủ xác nhận tiếp tục review hoặc **Chấp nhận & Dừng**.

---

## 7. Khóa phiên nhận tin theo từng mô hình (`KHÓA PHIÊN`, `v4.3.0+`)

Khi bạn muốn mở thêm nhiều cửa sổ chat phụ cho cùng dự án mà **không để chúng cướp kênh nhận tin chính** của TraoDoi:

1. Bấm nút **`KHÓA PHIÊN`** trên cửa sổ Desktop (mặc định TẮT cho cả 3 mô hình; tắt khóa sẽ quay về 100% cơ chế tự nối cũ).
2. Chọn bật/tắt khóa độc lập cho từng mô hình (**Claude**, **Codex**, **Antigravity**) bằng 1 trong **3 cách chống gán nhầm**:
   - **Khóa phiên đang nối:** khóa ngay phiên hiện tại chỉ bằng 1 bấm.
   - **Bắt phiên bằng 1 câu chat (*Capture-then-Lock* 90 giây):** bấm bắt phiên → sang đúng cửa sổ chat bạn muốn ghim và gõ bất kỳ 1 câu ngắn → TraoDoi tự nhận diện đúng lượt mới nhất, khóa chặt phiên đó và tự điền tên hiển thị.
   - **Chọn từ danh sách phiên:** xem danh sách phiên native của đúng dự án kèm tiêu đề sidebar, trích đoạn câu đầu/cuối, giờ hoạt động và nút **Mở đúng chat Claude**.
3. **Biểu hiện khi đang khóa:** Thanh trạng thái Desktop và lệnh `/status` trên Telegram hiện nhãn **`🔒[Tên phiên]`**. Mọi cửa sổ chat phụ mở ngoài TraoDoi bị bỏ qua im lặng (không cướp kết nối); `Việc mới → Phiên mới` nhắm vào mô hình đang khóa cũng bị chặn an toàn, trong khi **Rà độc lập Mức 2/3/N** và rào **Rà mù** vẫn chạy bình thường.
4. Dữ liệu khóa lưu thuần cục bộ theo từng máy (`~/.traodoi/session_locks/`), không đồng bộ sang máy khác.

---

## 8. Điều khiển từ xa qua Telegram (tùy chọn)

1. Bấm nút **`TELEGRAM`** trên cửa sổ Desktop.
2. Tạo bot riêng bằng `@BotFather` trên Telegram, nhập token vào màn hình cấu hình rồi bấm **Kiểm tra và lưu token** (token được mã hóa bằng Windows DPAPI hoặc macOS Keychain; tuyệt đối không dán token vào chat).
3. Bấm **Tạo mã ghép tài khoản**, gửi `/start <mã>` vào bot trong chat riêng (hiệu lực 5 phút), rồi xác nhận đúng tài khoản trên máy tính và chọn các dự án được phép.
4. **Bàn phím cố định trên Telegram** (không cần gõ lệnh hằng ngày): **Chat · Thảo luận · CHỐT · Việc mới · Danh sách việc · Xem tin nhắn · Cấu hình**.
   - **Chat** gửi tin thường; **Thảo luận / Việc mới / CHỐT** hỗ trợ soạn nhiều phần, đính ảnh/tệp (tối đa 20 MiB/tệp), xem trước rồi xác nhận.
   - Gõ `/status` để xem nhanh trạng thái kết nối và nhãn **`🔒`** Khóa phiên của từng mô hình.
   - Máy tính, cửa sổ dự án và các phiên agent phải đang chạy và có mạng (có thể thu nhỏ; ngủ/tắt máy thì chưa thực thi).

---

## 9. Đồng bộ đa máy — TraoDoi Sync (`ĐỒNG BỘ`)

Dành cho người làm việc luân phiên giữa nhiều máy (ví dụ Windows chính và MacBook):
1. Bấm nút **`ĐỒNG BỘ`** trên cửa sổ Desktop (hoặc dùng CLI `traodoi sync ...` trong [`CLI-REFERENCE.md`](CLI-REFERENCE.md)).
2. Cấu hình 1 lần thông tin máy, SSH tới VPS Hub (`traodoi_hub_ctl.py` forced-command) và `rclone` Google Drive (nếu dùng lưu trữ `external_blob` cho dự án có tệp lớn).
3. **Quy trình bàn giao 2 bước an toàn:**
   - Khi rời Máy A: bấm **Gửi bàn giao** (`sync send`) — hệ thống tự quét bí mật/PII, đóng gói mã nguồn/tài liệu và tùy chọn đính kèm bản sao lịch sử TraoDoi.
   - Khi ngồi vào Máy B: bấm **Nhận tiếp nối** (`sync receive`) — tải checkpoint đã kiểm `SHA-256`, áp dụng an toàn và nhận quyền ghi duy nhất (`active_host`). Lịch sử hội thoại từ máy trước nằm trong kho chỉ-đọc `synced_history/` để tham khảo mà không làm hỏng `bindings` hay `session_locks` cục bộ.
   - Nếu mất mạng giữa chừng, dùng **Phục hồi (`sync recover`)** để tiếp tục đúng mốc nhật ký đang dở.

---

## 10. Khắc phục sự cố nhanh & Liên hệ

- **Chưa thấy agent phản hồi:** kiểm tra đúng thư mục dự án, việc đang ở trạng thái **Đang mở**, trạng thái kết nối và biểu tượng **`🔒` Khóa phiên** (có thể bạn đang nhắn ở cửa sổ không phải phiên đang khóa). Nếu vừa cài/nâng cấp, hãy đóng và mở lại các phiên Claude đang chạy.
- **Báo `TRAODOI_JOIN_ERROR` hoặc tệp khóa hỏng:** không xóa `~/.traodoi` hay sửa tay file JSON; với tệp khóa phiên hỏng có thể dùng `traodoi session-lock reset-corrupt --project "<path>" --by user` (tự sao lưu trước khi đặt lại sạch).
- **Cập nhật & hỗ trợ:** Xem số phiên bản ở đầu cửa sổ, mở **GIỚI THIỆU → Sao chép thông tin hỗ trợ** để gửi khi cần trợ giúp.

Phát triển và phát hành bởi **NDT** · [Facebook nguyenduytam3397](https://www.facebook.com/nguyenduytam3397). Thông tin giấy phép thư viện bên thứ ba nằm tại [`THIRD-PARTY-NOTICES.txt`](../THIRD-PARTY-NOTICES.txt).
