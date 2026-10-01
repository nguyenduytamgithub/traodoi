# Review và sửa đến khi đạt sau CHỐT

Trạng thái: chủ dự án đã duyệt triển khai ngày 01/10/2026: “HÃY SỬA LOGIC ĐÓ ĐẾN KHI CHÚNG ĐỒNG THUẬN ĐÃ XONG VIỆC”. Dùng nhánh `codex/iterative-decision-review`, giữ checkout hiện có theo cách làm đã thống nhất, không tạo thêm worktree.

## Yêu cầu và hiện trạng đã kiểm

Chủ dự án muốn sau CHỐT, người thực hiện làm việc, đối tác kiểm tra và phản biện, lỗi phải được xử lý và review lại đến khi cả hai thống nhất đã đạt yêu cầu của quyết định. Không chỉ trao đổi mỗi bên một tin rồi dừng.

Baseline nguồn sạch `db9dc13` trên `codex/fix-discussion-unlimited`. Bản cài 1.0.13, build `79955c9aec047cfc1788f61b`. Đã join một lần đúng cwd/session, không có output; không dùng kênh thật để thử.

- `traodoi_review.py:31–38`: bất kỳ report nào của reviewer đều tiêu thụ lượt review, kể cả execution report khi giao cả hai; chỉ counterpart execution `done` mới mở review.
- `traodoi.py:1236–1265`: chỉ có `done`/`needs_user`, chống trùng theo agent/quyết định/trạng thái/loại report. Không biểu diễn được nhiều bản sửa của cùng CHỐT.
- `test_review_followup.py`: hiện kiểm rõ review một lượt và không mở nghĩa vụ sửa sau review. Đây là hành vi thiết kế hiện tại, không phải agent tự nhiên quên trả lời.

## Cách chọn

Chọn mở rộng event/report và cơ chế wake hiện có bằng vòng xử lý gắn với từng quyết định. Không thêm dịch vụ, framework, server hoặc watchdog.

Chỉ sửa hậu tố sẽ không vượt qua điều kiện review một lần/chống trùng trong chương trình và không theo dõi được nghiệm thu. Một hệ điều phối mới phức tạp hơn mức cần thiết; không chọn hai cách đó.

## Hành vi người dùng

1. Chủ CHỐT nội dung, phạm vi, tiêu chí đạt và người được giao như hiện tại. Các CHỐT mới có người thực hiện dùng chế độ review đến khi đạt; CHỐT chưa giao ai chỉ ghi nhận quyết định.
2. Người được giao thực hiện, tự kiểm tra, gửi báo cáo có kết quả và bằng chứng. App hiện **CHỜ REVIEW**, chưa hiện hoàn tất chung.
3. Đối tác đọc phần việc/kết quả liên quan và kiểm chứng. Kết quả là **ĐẠT**, **CẦN SỬA** hoặc **CẦN CHỦ DỰ ÁN**.
4. Nếu cần sửa, báo rõ từng vấn đề, bằng chứng, tiêu chí nào của CHỐT chưa đạt và cách kiểm lại. App đánh thức người thực hiện với nhiệm vụ sửa trong phạm vi quyết định gốc.
5. Người thực hiện sửa và báo lại. Nếu nhận xét sai, phải phản biện bằng bằng chứng, không sửa theo một nhận xét chưa kiểm chứng. Reviewer kiểm lại kết quả/bằng chứng mới. Vòng tiếp tục cho đến khi đạt hoặc có trở ngại thực sự cần chủ dự án.
6. Chỉ hiện **HOÀN TẤT — ĐÃ REVIEW** khi người thực hiện xác nhận đã làm/kiểm tra và đối tác xác nhận đạt đối với kết quả mới nhất. Không tự đóng việc; chủ vẫn có quyền đóng hoặc ra CHỐT mới.

Ví dụ giao Codex: Codex làm → Claude review phát hiện lỗi → Codex sửa/phản biện có chứng cứ → Claude kiểm lại → đạt. Khi giao Claude thì đảo vai.

Giao **Cả hai**: chờ cả hai báo phần việc được giao sẵn sàng, rồi cả hai review chéo kết quả tổng hợp trong cùng vòng. Chỉ hoàn tất khi cả hai review đạt. Nếu phải sửa, mở vòng mới; không dùng chữ ĐẠT của vòng cũ để nghiệm thu kết quả đã thay đổi. Bên không cần sửa chỉ kiểm và báo phần của mình vẫn phù hợp, không tạo thay đổi thừa. Nếu phần việc chồng lấn hoặc không rõ người chịu trách nhiệm, báo điểm thiếu, không tự giao lại quyền hoặc để hai bên ghi đè nhau.

## Giới hạn quyền và điểm dừng

- Review đọc/kiểm chứng; quyền sửa vẫn thuộc người được giao trong CHỐT. Reviewer không tự sửa sản phẩm khi không được giao.
- Sửa chỉ để đáp ứng phạm vi/tiêu chí CHỐT; góp ý của đối tác không được tự mở rộng yêu cầu, bổ sung framework, triển khai hoặc phát sinh thao tác nghiệp vụ ngoài quyền đã giao.
- Nếu thiếu tiêu chí có ảnh hưởng đến quyết định, thiếu quyền/dữ liệu/tài khoản, hoặc còn bất đồng thực chất mà không có bước kiểm chứng mới, báo **CẦN CHỦ DỰ ÁN**. Không tự tuyên bố đạt hay trao đổi lặp để chạy hết một con số vòng.
- Không áp trần 3 lượt hoặc giới hạn vòng cố định cho công việc còn tiến triển. Mỗi lượt phải có kết quả sửa, kiểm chứng hoặc phản biện mới. Hệ thống quản lý trạng thái và bằng chứng được gửi; không thể tự chứng minh một sản phẩm bất kỳ đúng chỉ từ hai lời đồng ý.
- ĐÓNG VIỆC hoặc CHỐT mới hủy các lệnh vòng cũ. Mở lại không tự phục hồi nhiệm vụ đã hủy. Tin Chat không tự cấp thêm quyền thực thi.
- Báo cáo `needs_user` dừng tự động; chủ cần CHỐT lại phạm vi/quyền để tiếp tục sau khi giải quyết trở ngại. Không tự replay thao tác gửi/ghi mà kết quả chưa rõ.

## Dữ liệu và luồng thực hiện tối thiểu

- CHỐT mới trên GUI tự ghi `review_policy=iterative_v1` khi giao việc. CLI dùng cờ `decide --review-until-done`; lệnh CLI cũ giữ tương thích, không vô tình cấp thêm quyền. Quyết định cũ không có trường này giữ quy tắc cũ; nâng cấp không tự thực thi lại lịch sử.
- Dùng số vòng tăng dần trong từng `decision_index`, bắt đầu từ 1. Không có state store mới: suy ra trạng thái từ event log dưới thread lock như hiện tại.
- Report của luồng mới có `decision_index`, `cycle`, `report_type`, người gửi, nội dung/bằng chứng. Review có thêm kết luận có cấu trúc `pass`, `changes_requested` hoặc `needs_user`; không suy kết luận từ câu chữ như “đồng thuận” trong body.
- Pha thực hiện chờ báo cáo của tất cả người được giao trong vòng hiện hành; sau đó mới cấp review. Giao một bên: đối tác review. Giao cả hai: cả hai review, chờ đủ kết quả của cùng vòng trước khi chuyển pha.
- Nếu tất cả review đạt, hoàn tất chung. Nếu có `changes_requested`, mở vòng thực hiện tiếp theo để giải quyết các nhận xét và phát hiện đã ghi; sau báo cáo mới lại cấp review. Nếu có `needs_user`, dừng tự động và hiện rõ bên đang cần hỗ trợ.
- Khóa chống trùng thêm số vòng cho chế độ mới, vẫn chặn cùng agent/quyết định/vòng/loại/kết quả theo pha. Giữ bất biến lịch sử, không xóa report cũ để cho gửi lại.
- Generated command đóng băng cả decision và cycle. Phải từ chối command cũ, sai người, sai pha, thread đã đóng hoặc decision đã thay đổi, trước khi append. Các lệnh mới không biến lỗi gửi không rõ kết quả thành tự gửi lại.
- Metadata nhiệm vụ sửa do bridge sinh từ CHỐT có policy và review hợp lệ; không nhận quyền từ trích dẫn, body, peer tự xưng, peek hoặc lịch sử đã tiêu thụ. Metadata sửa luôn dẫn lại quyết định gốc và các nhận xét đúng vòng; không giả phát lại `TRAODOI_DECISION` cũ.
- Báo cáo của chế độ mới phải có KẾT QUẢ, BẰNG CHỨNG, CÒN VƯỚNG không rỗng. Đây là yêu cầu trình bày chứng cứ, không phải bộ máy chứng minh tính đúng của lời agent. Hướng dẫn bắt buộc kiểm tra thực, phân biệt điều đã kiểm với chưa kiểm.
- Dùng report revision và waiter/queue hiện có để đánh thức đúng agent. Đọc report không tự xóa nhiệm vụ thực hiện/review. ACK không hoàn tất review hoặc nhiệm vụ sửa, không xóa nghĩa vụ trả lời chủ.
- UI hiển thị người đang làm/review, vòng hiện tại, CẦN SỬA/CẦN CHỦ DỰ ÁN/ĐÃ REVIEW. Đồng bộ installer, hướng dẫn Claude/Codex, join/banner/wake; không chỉ sửa cấu hình trên máy này.

## Kiểm thử và bàn giao

TDD trên home/kênh tạm, không dùng chiến dịch hoặc khách hàng thật:

1. Hai hướng giao một agent: thực hiện → review cần sửa → báo sửa mới → review đạt; thêm ca phản biện bằng bằng chứng trước khi đạt.
2. Giao cả hai: execution report không mất quyền review; chờ đủ kết quả đúng vòng; một pass và một cần sửa chưa hoàn tất; vòng mới hủy giá trị nghiệm thu vòng cũ.
3. `needs_user` không báo hoàn tất và không tự sinh vòng; không có nội dung mới thì không tạo ping-pong.
4. Duplicate/concurrent report/wake chỉ lưu và đánh thức đúng một lần; lệnh stale/sai người/sai pha không append.
5. Đóng, mở lại, CHỐT mới, metadata giả/peek/lịch sử không phục hồi quyền cũ; kiểm frozen snapshots, Chat debt, review read-only và quyền sửa đúng người.
6. Quyết định/report cũ vẫn đọc được, không tự làm lại lịch sử. Giữ test hồi quy Thảo luận 1.0.13.
7. Chạy suite chuẩn, review độc lập, build mới nếu được triển khai; nghiệm thu EXE bằng generated launcher trên fixture, rồi kiểm riêng đối đáp hai Desktop thực. Không coi test/manifest là bằng chứng Desktop.

Bản đang cài giữ nguyên trong lúc duyệt thiết kế. Sau khi duyệt: lập ledger triển khai theo TDD trên nhánh riêng từ 1.0.13; mỗi bước ghi riêng bằng chứng nguồn, test, build và cài, giữ đường phục hồi.
