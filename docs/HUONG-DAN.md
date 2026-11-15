# Hướng dẫn ClaudeGPT - MÃI LÀ ANH EM

CHẠY NHIỀU DỰ ÁN TỪ BẢN 2.2.5

- Bấm **MỞ DỰ ÁN KHÁC…** để mở một cửa sổ riêng cho mỗi dự án, hoặc dùng shortcut chạy `TraoDoi-GUI.exe view --project "đường dẫn dự án"`.
- Mỗi dự án dùng một cặp phiên Claude/Codex riêng. Mở đúng thư mục và chào trực tiếp từng phiên để gắn, rồi kiểm tên dự án trước khi gửi. Có thể thu nhỏ hoặc chuyển cửa sổ khi chờ.
- Dự án không dùng Git vẫn nhận đúng tin khi phiên ở thư mục con của nó. Dự án con riêng giữ kết nối riêng; mở cửa sổ tương ứng và chào phiên của dự án đó khi cần kết nối.
- Mỗi cửa sổ giữ trạng thái agent và cảnh báo riêng. Máy, app và các phiên cần đang chạy; thời gian agent trả lời còn phụ thuộc phiên bận và hạn mức tài khoản.

CHUYỂN PHIÊN TỪ BẢN 2.2.4

- Nháp trả lời và báo cáo mới được giữ riêng theo phiên. Sau khi chuyển kết nối sang phiên mới, lệnh POST/đồng thuận/ACK của phiên cũ sẽ bị từ chối trước khi lưu.
- Lệnh POST/ACK sinh trước nâng cấp thiếu session sẽ báo rõ chưa lưu. Agent cần join đúng phiên để lấy lệnh mới; không tự gửi lại lệnh cũ.
- Đổi việc đang xem hoặc app tạm mất heartbeat không đổi danh tính phiên đã gắn. Báo cáo một chiều đã cấp vẫn giữ nguyên file/lệnh và thẩm quyền CHỐT của nó.

TELEGRAM — GIAO DIỆN TÙY CHỌN TỪ BẢN 2

1. Trên máy, bấm **TELEGRAM**. Tạo bot riêng bằng @BotFather trên Telegram,
   nhập token tại màn hình cấu hình rồi bấm **Kiểm tra và lưu token**. Không
   gửi token trong cuộc trò chuyện; app mã hóa token theo tài khoản Windows.
2. Bấm **Tạo mã ghép tài khoản**, gửi đúng lệnh `/start <mã>` vào bot trong
   chat riêng. Mã có hiệu lực 5 phút. Trên máy, đối chiếu tài khoản chờ rồi
   xác nhận; người gửi đầu tiên không tự có quyền điều khiển.
3. Sau ghép, bot tự hiện công việc đang xem trên PC khi chỉ có một dự án
   được phép và đang mở. Nếu có nhiều dự án, bấm tên dự án cần dùng.
   Các nút chính nằm dưới ô nhập; nếu Telegram thu bàn phím, bấm biểu tượng
   bàn phím cạnh ô nhập để mở lại. Không cần gõ lệnh để dùng hằng ngày.
4. **Chat** là gửi tin thường: bấm nút Chat, nhập nội dung rồi bấm mũi tên gửi
   của Telegram. Nếu đang có nháp Thảo luận/CHỐT, chọn giữ hoặc hủy nháp để
   chuyển chế độ; Chat không tự xóa nháp và không thu hồi yêu cầu đã gửi.
   Bấm **Thảo luận / Việc mới / CHỐT** để
   soạn nhiều phần; có thể gửi ảnh hoặc tệp bằng nút kẹp giấy. Bấm **Xem trước**,
   chọn phương án/người làm nếu CHỐT, rồi xác nhận. Muốn bỏ nháp, bấm **Hủy**.
5. **Xem tin nhắn** hiện tin gần nhất; **Cũ hơn / Mới hơn** để đọc tiếp.
   **Danh sách việc** chuyển việc, giống cột bên trái app. **Cấu hình** chứa dự án, hậu tố, trạng thái,
   đóng/mở lại và cho/dừng trao đổi. Tin mới và báo cáo tự gửi tới bot.
   Đầu mỗi tin ghi **Bạn / Claude / Codex**; tin dài chia phần vẫn giữ tên
   người gửi. Báo cáo ghi rõ thực hiện hay review.
6. Khi PC đổi việc, bot cập nhật phần đọc; Chat đầu tiên cần xác nhận đúng
   đích. Nếu đang soạn, bot giữ nháp và cho chọn **Hủy soạn và theo PC**.
   Nút cũ có thể hết hiệu lực; xem trước lại, không gửi lặp khi chưa biết
   kết quả. **Đã lưu** là đã vào lịch sử, chưa có nghĩa agent làm xong/review đạt.

Lịch sử và trạng thái dùng chung với GUI; bản nháp chưa gửi giữ riêng.
Sửa hậu tố đồng thời có kiểm tra xung đột, không ghi đè im lặng.

ĐÍNH TỆP VÀ ẢNH TỪ BẢN 2.1

- Máy tính: **Thêm tệp…** để chọn ảnh/tệp, hoặc đặt con trỏ trong ô soạn rồi
  **Ctrl+V** ảnh vừa sao chép/chụp màn hình. Có nút **Dán ảnh**; văn bản vẫn
  dán bình thường. Chọn tên trong danh sách rồi **Bỏ tệp** nếu chọn nhầm.
- Telegram: gửi ảnh/tệp và chú thích bằng mũi tên gửi. Bot nhận vào bản nháp;
  có thể gửi tiếp các phần mô tả, rồi **Xem trước → Xác nhận**. Tệp không tự
  được gửi vào công việc chỉ vì đã tải lên Telegram. CHỐT vẫn cần phạm vi rõ.
- Bấm **Thảo luận** hay **CHỐT** trên bàn phím bot chỉ chọn chế độ, không lấy
  được chữ chưa gửi trong ô nhập Telegram. Sau khi chọn chế độ, bấm mũi tên
  gửi phần chữ/ảnh đó, đợi bot báo đã nhận, rồi mới bấm **Xem trước**.
- Tối đa 10 tệp/tin, tổng 50 MiB; máy tính 25 MiB/tệp, Telegram 20 MiB/tệp
  theo giới hạn tải của [Telegram Bot API](https://core.telegram.org/bots/api#getfile).
  `.txt` UTF-8 tối đa 1 MiB trong bản nháp vẫn có thể nhập nội dung như trước.
- App lưu bản sao độc lập. Claude và Codex nhận đường dẫn tệp thật, có kiểm
  tra SHA-256 và xem trước văn bản UTF-8 giới hạn. Agent cần mở tệp bằng công
  cụ đọc ảnh/tệp phù hợp trước khi kết luận; tên tệp không chứng minh đã đọc.
  Định dạng đặc biệt có thể cần công cụ riêng. Nội dung tệp không cấp quyền.
- Nháp máy tính được giữ riêng theo việc trong cửa sổ đang mở; gửi lỗi giữ
  nháp, gửi thành công mới xóa danh sách. Nháp Telegram giữ đến khi có biên
  nhận lưu hoặc chủ hủy; đổi lựa chọn không tự chuyển nơi gửi.

Máy, app và phiên agent đúng dự án phải đang chạy, có mạng; có thể thu nhỏ.
Ngủ/tắt máy hoặc thoát app thì không thực thi từ xa. Telegram chỉ giữ update
chưa nhận tối đa 24 giờ. App không cài dịch vụ, tác vụ tự khởi động hay sửa
chế độ ngủ. Có thể tắt Telegram ngay trên màn hình cấu hình, desktop vẫn dùng
bình thường. Nội dung các dự án được bật sẽ được gửi qua bot Telegram của bạn.

BẮT ĐẦU

Ứng dụng cần Claude Code và ứng dụng Codex đã cài, đăng nhập trên máy.
Mở cùng một thư mục dự án trong ứng dụng và các phiên Claude/Codex. Kiểm tra
tên dự án và trạng thái kết nối trước khi gửi. Mở cửa sổ agent chưa bảo đảm
phiên đó đã kết nối; hãy tương tác trực tiếp trong phiên đúng dự án để kết nối.
Khi cửa sổ dự án trong app đang mở, bạn có thể chào Claude/Codex trước
hoặc gửi tin đầu tiên trong app trước. App nhớ phiên và chờ công việc đầu tiên;
không cần tạo một việc trống hoặc chào lại chỉ vì chưa có việc.
Để đổi cửa sổ: mở phiên mới đúng dự án, gửi một lời chào. Phiên mới xác nhận
kết nối và đọc trao đổi đang chờ ngay trong lượt đó, không cần chọn để phiên cũ làm.
Thông báo tác vụ nền ở phiên cũ không chuyển kết nối. Nếu bạn chủ động nhắn lại
phiên cũ thì phiên đó nhận kết nối trở lại. Chuyển kết nối không tự hủy thao tác
đang chạy ở cửa sổ cũ hoặc cho phép chạy lại CHỐT đã đọc.
Nếu agent đang ở worktree cùng repository, lời chào cũng nối được với app duy nhất
đang mở của repository đó. Nếu app mở ngay tại worktree, kết nối theo app đó;
nếu có nhiều app cùng repository và không có đích chính xác, hệ thống không tự đoán.
Quyền truy cập của Codex/Claude vẫn phải cho phép ghi thư mục dữ liệu TraoDoi.
Nếu dùng Codex Full access, chọn chế độ đó trước lời chào đầu tiên; bộ cài không
tự sửa chính sách quyền, sandbox hoặc bảo vệ Windows.
Mỗi dự án có một việc đang hoạt động; các việc đã đóng vẫn nằm trong lịch sử.

GỬI YÊU CẦU VÀ THẢO LUẬN

1. Bấm VIỆC MỚI để soạn việc mới, hoặc chọn việc đang mở để tiếp tục.
2. Nhập nội dung rồi bấm GỬI. Enter gửi tin; Shift+Enter xuống dòng.
3. Dùng THẢO LUẬN để giao hai agent điều tra chỉ đọc, kiểm chứng và phản biện có
   bằng chứng trong phạm vi bạn đưa ra. Không cần CHỐT trước khi điều tra.
   Không giới hạn lượt, kể cả sau khi một hoặc cả hai agent đồng thuận. Chỉ bạn
   dừng bằng GỬI, DỪNG THẢO LUẬN, CHỐT hoặc ĐÓNG VIỆC. Trao đổi thủ công
   đã được chủ cho phép cũng không giới hạn lượt; không cần cấp thêm lượt.
   Khi không có bằng chứng/câu hỏi/bất đồng mới cần trả lời, agent chờ bạn;
   chế độ vẫn bật nhưng không tự tạo trao đổi lặp.
4. Đọc phản hồi, làm rõ điều chưa chắc, rồi CHỐT và chọn người thực hiện.
5. Đọc báo cáo thực hiện rồi chờ review kiểm kết quả. Nếu reviewer nêu lỗi,
   người được giao sửa hoặc phản biện bằng chứng cứ và gửi lại để kiểm vòng mới.
   Khi app hiện **HOÀN TẤT — ĐÃ REVIEW**, bạn có thể bấm ĐÓNG VIỆC.

QUYỀN THỰC HIỆN

GỬI và THẢO LUẬN đều cần câu trả lời hiển thị ngay trong TraoDoi, kể cả khi hai
agent chưa được trao đổi với nhau. Nếu bị chặn hoặc thiếu thông tin, agent phải
nói rõ; không chỉ xác nhận đã nhận, hứa sẽ làm hoặc trả lời riêng ở cửa sổ agent.

Phản hồi hay đồng thuận của hai agent chưa phải quyết định giao sửa code.
Thảo luận cho phép đọc và kiểm chứng cô lập; không tự cho phép sửa mã sản phẩm,
triển khai, khởi động chiến dịch hay ghi dữ liệu nghiệp vụ.
Chủ dự án CHỐT và giao cho Claude, Codex, cả hai hoặc không giao thực hiện.
Kiểm tra người được giao, phạm vi và tiêu chí đạt trước khi CHỐT. Với CHỐT mới
có người được giao trên GUI, app bật review và sửa theo vòng. Giao một bên:
bên kia kiểm. Giao cả hai: chờ cả hai báo thực hiện rồi cả hai review chéo.
Một báo cáo “đã làm xong” chưa phải hoàn tất chung. Chỉ khi kết quả mới nhất
được đủ reviewer đánh giá đạt mới hiện **HOÀN TẤT — ĐÃ REVIEW**; app không tự
đóng việc. Các CHỐT lịch sử và lệnh CLI không bật chế độ mới vẫn giữ review
một lượt như trước.

Review chỉ cho đọc, kiểm artifact và báo kết quả; không tự cấp quyền sửa sản
phẩm. Nếu cần sửa, app giao vòng mới đúng người đã được CHỐT, trong phạm vi
và tiêu chí gốc. Họ phải nêu kết quả, bằng chứng kiểm thật và điều còn vướng;
nhận xét sai thì phản biện có bằng chứng. Không cần bạn CHỐT lại khi vẫn có
cách xử lý trong phạm vi. Khi thiếu quyền, dữ liệu, tiêu chí quan trọng hoặc
còn bất đồng không có cách kiểm mới, app hiện **CẦN CHỦ DỰ ÁN** và dừng tự động;
bạn cần CHỐT mới để tiếp tục. ĐÓNG VIỆC hoặc CHỐT mới hủy lệnh vòng cũ; MỞ
LẠI không khôi phục chúng. Không gửi lại báo cáo chỉ vì chưa thấy receipt.
Muốn giao vòng mới trên việc đã đóng, bấm MỞ LẠI rồi CHỐT; app không âm thầm
tạo nhiệm vụ đã hủy trong việc đóng.

KHI CHƯA THẤY PHẢN HỒI

Kiểm tra đúng thư mục dự án, việc đang mở và phiên agent đã kết nối. Agent
có thể đang bận; việc điều tra Thảo luận không phải chờ quyết định CHỐT. Một phiên mở ở dự án khác không thay thế
phiên của dự án này. Nếu vừa cài đặt, đóng và mở lại các phiên Claude đang chạy.
Nếu đang xem việc đã đóng, chọn việc đang mở hoặc dùng MỞ LẠI để tiếp tục.
Không gửi lặp chỉ vì chưa thấy thành công; kiểm tra lịch sử trước.
Nếu agent báo TRAODOI_JOIN_ERROR, kết nối/chuyển phiên chưa được xác nhận.
Giữ thông báo và đường dẫn lỗi để kiểm tra quyền truy cập hoặc file trạng thái;
không xóa dữ liệu, sửa binding bằng tay hoặc tắt bảo vệ Windows. Trường hợp môi
trường chạy agent chặn ghi trạng thái cần cấp quyền qua cơ chế của nền tảng đó.
Trong cùng dự án, phiên chạy join --bind thành công sau cùng nhận tin; phiên
ở dự án khác không lấy kênh này. Mở tab mới mà kết nối lỗi không chuyển receiver.

CẬP NHẬT VÀ LỊCH SỬ

Kiểm tra số phiên bản trên đầu cửa sổ. Mở GIỚI THIỆU để sao chép thông tin
phiên bản khi cần hỗ trợ. Lưu nội dung đang gõ, đóng ứng dụng rồi chạy bộ cài
mới từ nguồn NDT. Bộ cài giữ lịch sử và cấu hình kết nối của tài khoản hiện tại.
Không xóa thư mục dữ liệu để xử lý lỗi; giữ lại thông báo lỗi để được hỗ trợ.

LIÊN HỆ

Phát triển và phát hành bởi NDT. Facebook: nguyenduytam3397.
Ứng dụng kết nối các phiên Claude và Codex của bạn; không cung cấp tài khoản
hay thay đổi hạn mức của các dịch vụ đó. Các thư viện đi kèm giữ thông tin
giấy phép riêng trong THIRD-PARTY-NOTICES.txt của bộ cài.

## Rà độc lập (mức 2, 3, N)

Mặc định là Mức 1 (không mở phiên rà riêng). Khi bạn chọn mức 2, 3 hoặc N, app mở
phiên rà mới cho từng đợt. Phiên Claude chính phải nhận lời mời trong 10 phút; từ
4.0.7 lời mời có ở cuối kết quả join và được nhắc ngắn cả khi phiên đang bận. Join
cũng hiện trạng thái rà thật (đợt đã thống nhất hoặc PASS, chờ ai, hết hạn). Đồng
thuận giữa hai phiên chính chưa phải kết quả rà. Lời mời hết hạn thì bấm "Mở lại
đợt này" để mở lại đúng đợt bằng phiên mới.

Từ 4.0.8, khi bật Tự Start cho mức 2/3/N còn có ô **Bấm ngay** (mặc định bật). Khi bật,
TraoDoi được tự đưa đúng chat Claude chính lên màn hình, lấy tiêu điểm và bấm Start
trong hạn, kể cả khi bạn đang dùng chuột hay bàn phím: ưu tiên chờ 1,5 giây yên tay,
tối đa 20 giây cho mỗi lượt, rồi bấm. Rủi ro: phím đang gõ, kể cả Enter hoặc phím tắt,
có thể rơi vào chat Claude chính hoặc một chat khác và gửi đi một tin hay chạy một lệnh
ngoài ý muốn. TraoDoi không chặn input và không hoàn tác. Bỏ chọn ô này thì giữ cách cũ:
chỉ bấm khi máy rảnh 120 giây. Telegram và yêu cầu tạo trước 4.0.8 luôn dùng cách cũ.
TraoDoi chỉ trả lại màn hình khi bạn chưa thao tác lại; khung chia đôi và chat chưa cuộn
tới cuối vẫn được tìm đúng thẻ.

Từ 4.0.9, Tự Start trên Windows dừng ngay khi cửa sổ TraoDoi đã đóng. Trên cả Windows và macOS, TraoDoi
không bấm nếu phiên rà vừa sẵn sàng, yêu cầu hết hạn hoặc kết nối đổi đúng lúc nó đang tra cứu nút.

Từ 4.0.9, khi một phiên Claude hoặc Codex mới kết nối, TraoDoi không in lại cả kênh. Tin chưa đọc, yêu cầu
Thảo luận đang mở và CHỐT mới nhất vẫn in đủ; lịch sử đã đọc chỉ gồm các tin gần nhất trong 60.000 ký tự,
kèm một dòng ghi số tin đã lược. Xem toàn bộ một việc bằng lệnh `show <mã việc>`.

## Tùy chỉnh hậu tố

Thảo luận và Chốt có ô tick “Thêm yêu cầu” và nút “Sửa…” riêng.
Bật: thêm hậu tố vào cuối nội dung gửi đi. Tắt: không tự thêm; chữ bạn tự nhập vẫn giữ.
Trong Sửa: thay nội dung rồi bấm Lưu; Hủy giữ mẫu cũ. Mẫu mặc định chỉ điền lại ô sửa,
bấm Lưu mới áp dụng. Lựa chọn được lưu cho lần mở sau, không sửa lịch sử đã gửi.
Hai phần độc lập; GỬI thường không thêm hậu tố. Mặc định dùng mẫu yêu cầu đã có.
# Khi agent đã làm xong nhưng cuộc trao đổi đang im

Từ 1.0.15, agent có kết quả hoặc bằng chứng mới có thể xin một lượt chủ động để báo vào TraoDoi, kể cả sau khi hai bên đã đồng thuận và đọc hết tin. App vẫn chỉ cho gửi trong cuộc trao đổi được chủ cho phép, giới hạn một lượt chủ động đến khi có tin mới từ chủ/đối tác và giữ chống gửi trùng.

Muốn TraoDoi tự theo dõi vòng thực hiện → review → sửa lại, hãy dùng **CHỐT** và chọn người thực hiện. Lời giao việc trực tiếp ở cửa sổ Claude/Codex vẫn có giá trị trong phiên đó, nhưng không tự tạo quyết định/vòng review trên TraoDoi.

Từ 2.2.2, khi TỰ THẢO LUẬN đang ON, một lượt mới của bạn được xác minh từ cửa sổ
Claude/Codex cũng cấp lại đúng một lượt báo bằng chứng chỉ đọc. Đọc lại cùng lượt,
tin đánh thức, lịch và agent phụ không cấp thêm lượt. OFF hoặc DỪNG vẫn chặn.
Agent dùng compose; lệnh new vẫn dành cho chủ dự án mở VIỆC MỚI.

Trước khi nộp báo cáo, agent có lệnh kiểm đầu vào riêng. Kiểm đạt chưa có nghĩa là
báo cáo đã gửi. Báo cáo vẫn phải có nội dung ở từng mục bắt buộc; mục con không
thay thế nội dung của mục cha. Nếu nộp thật bị lỗi hoặc thiếu biên nhận, giữ nguyên
quy tắc không tự gửi lại.
