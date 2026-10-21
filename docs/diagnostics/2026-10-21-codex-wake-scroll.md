# Codex bật vị trí cuộn khi nhận tin TraoDoi — 2026-10-21

## Trạng thái

Đã vá và cài cơ chế thông báo ngắn của bridge trên máy macOS đang điều tra.
Đã xác minh trong transcript thật rằng Codex nhận wake 382 ký tự, đọc thành
công tệp hướng dẫn đầy đủ và gọi join không bind.
Chưa nghiệm thu hết hiện tượng tự bật lên đầu trong ứng dụng Codex thật.
Đây là biện pháp xử lý một tác nhân đã đo được, chưa phải kết luận về nguyên
nhân duy nhất của toàn bộ lỗi cuộn. Không ghi nhận unit test là bằng chứng UI
thật đã hết lỗi.

## Hiện tượng người dùng báo

Khi Codex nhận tin từ ClaudeGPT và đang trả lời, kéo xuống để xem tin cuối
thì nội dung trong **ứng dụng Codex** tự nhảy lên đầu. Người dùng xác nhận
không phải ô lịch sử của cửa sổ Tk ClaudeGPT và chỉ gặp khi đang trả lời.

Môi trường: ClaudeGPT macOS 3.0.0, nguồn trước bản vá `edb1503`, Codex desktop
26.928.31416 (build 12553), Python.org 3.14. Không sửa bundle Codex.

## Bằng chứng và điều đã loại trừ

- `queue_codex_once` gửi nguyên hướng dẫn giao thức vào `codex queue --message`.
  Các wake thật trong transcript được kiểm tra dài **9.869 ký tự mỗi tin**.
  Đây là một user message hiển thị trong lịch sử Codex, không phải metadata ẩn.
- GUI kiểm tra tin mỗi 2 giây nhưng bridge lưu dấu chống trùng theo dự án,
  channel, session và mốc tin. Những wake đã đối chiếu tương ứng với tin mới;
  chưa thấy vòng lặp gửi trùng giải thích hiện tượng. Test qua restart cũng đạt.
- Mã `yview` của Tk chỉ điều khiển lịch sử ClaudeGPT, không điều khiển khung
  cuộn Codex. Không sửa nó để chữa báo cáo này.
- Log cho thấy phiên đang lỗi và phiên điều tra dùng cùng app-server process.
  Chưa có bằng chứng một app-server thứ hai liên tục ghi lại cuộc trò chuyện.
  Thứ tự turn trong dữ liệu lịch sử đã kiểm tra tăng đúng, không có ordinal trùng.
- Đã đọc mã scroll/virtualizer của bundle Codex và dựng phép thử React cô lập.
  Với tin dài khoảng 10.000 ký tự, lúc nhận tin: `scrollTop=3220`,
  `scrollHeight=5619`, `clientHeight=500`; phần cuối nằm ngoài vùng nhìn khoảng
  1.899 px. Với tin ngắn: `3240.5 / 3741 / 500`, phần cuối nằm ngay vùng nhìn.
  **Phép thử vẫn cuộn tay xuống được**: chưa tái hiện việc bật lên đầu lặp lại.
  Mô hình dùng thành phần cuộn trích từ bản cài nhưng thay store/row/CSS;
  không được coi là nghiệm thu ứng dụng thật hoặc bằng chứng xác định race.

## Bản vá và hợp đồng cần giữ khi nâng cấp

`_compact_codex_wake` chuyển nguyên nội dung hướng dẫn sang
`<TRAODOI_HOME>/codex_wake_instructions/<sha256>.txt`. Bubble chỉ chứa thông báo
ngắn, đường dẫn tệp, yêu cầu đọc trước khi hành động, join một lần không bind,
và nhắc không cấp thêm quyền thực thi.

1. Nội dung đầy đủ vẫn giữ nguyên. Đối chiếu AST của biểu thức tạo hướng dẫn
   trước/sau xác nhận giống hệt; chỉ thêm lớp vận chuyển qua tệp.
2. Ghi UTF-8 bằng tệp tạm, flush/fsync, rồi thay thế nguyên tử trước khi queue.
   Nếu ghi thất bại thì không gửi wake và không để dấu như đã queue thành công.
3. Tên theo SHA256 giữ mỗi phiên bản nội dung riêng. Không dùng một tệp chung
   bị ghi đè bởi tin sau; không xóa cache khi vẫn có wake cũ có thể đọc nó.
4. Chống gửi trùng, binding, cursor, thẩm quyền, snapshot và lệnh sinh sẵn
   không thay đổi. Không reset lịch sử/cursor để chữa UI.
5. Unit test giới hạn bubble dưới 600 ký tự với đường dẫn thử, kiểm Unicode,
   khoảng trắng, giữ tệp cũ và lỗi ghi. Không đưa lại nguyên giao thức vào bubble
   chỉ vì một bản Codex mới trông có vẻ đã sửa cuộn.

## Kiểm tra đã chạy

```sh
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B -m unittest \
  test_traodoi_bridge test_wake_reliability test_wake_origin_regressions
```

Kết quả: 66 test, 65 đạt, 1 skip; exit 0. Đối chiếu AST hướng dẫn đầy đủ: đạt.
Smoke test import từ thư mục runtime đã cài, ghi/đọc tệp wake cô lập và kiểm
toàn bộ hash trong manifest: đạt. Smoke test không gửi tin tới agent.

Đã thay `traodoi_bridge.py` trong
`~/Library/Application Support/TraoDoi/app`, cập nhật hash tương ứng trong
`install-manifest.json`, và mở lại cửa sổ ClaudeGPT đúng dự án đang dùng.
SHA256 bridge đã cài:
`f104489bc25f4f87b2c3b7469ebb4d21672ae6e6186c4fcb462f57c3ee8013a9`.
Bản gốc và manifest được lưu tại
`~/.traodoi/backups/codex-short-wake-20261021-185138/`.
Không đổi cấu hình hook, binding, cursor hoặc lịch sử. Đây là bản vá cục bộ,
chưa phát hành phiên bản mới.

## Đối chiếu runtime sau cài và phản ánh phải nhắc mới trả lời

Mốc giờ Việt Nam ngày 2026-10-21, lấy từ transcript thật và log TraoDoi:

- 18:53:56: còn một wake cũ dài 9.869 ký tự được xử lý. Bản vá không sửa
  nội dung đã nằm trong hàng đợi/lịch sử.
- 18:54:08: Codex lưu `TRAODOI_ACK_SAVED` cho tin đối tác, sau một lượt đọc
  có `USER_REPLY_DUE=NO`, `DEBATE_REPLY_ALLOWED=YES`. ACK không đăng lời đồng ý
  hữu hình trong kênh.
- 18:54:11: wake mới dài **382 ký tự**, chứa đường dẫn hướng dẫn của bản vá.
- 18:54:14: lệnh đọc tệp hướng dẫn trả exit 0 và đủ nội dung đầu/cuối.
- 18:54:17: gọi join không `--auto-bind`/`--bind`, exit 0. Đầu ra là context
  và nhắc đồng thuận đang chờ CHỐT, không có POST/ACK mới cần thực hiện.
- 19:10:17 và 19:10:32: chủ nhắc trực tiếp trong Codex. Agent mới nói rõ
  đã đồng ý, và thừa nhận trước đó chỉ xác nhận đã đọc mà chưa nói rõ.

Vì vậy, phản ánh "phải nhắc mới đọc" ở lượt này không phải bằng chứng
wake bị mất: có bằng chứng đọc trước lời nhắc và ACK đã lưu. Phần chưa rõ
với người dùng là phản hồi hữu hình về kết quả. Không chữa bằng reset cursor,
gửi lại wake hoặc ép hai agent tạo thêm lượt tranh luận. Cũng không lấy
delivery/read thành công này làm bằng chứng lỗi cuộn đã hết.

## Nghiệm thu tiếp và kiểm lại khi nâng cấp

- Gửi tin mới qua ClaudeGPT trong dự án thử được chủ cho phép. Xác nhận wake
  mới là thông báo ngắn và agent đọc được tệp hướng dẫn trước khi xử lý.
- Khi Codex đang trả lời: cuộn xuống tin cuối, cuộn lên đọc tin cũ, rồi xuống
  lại; thử cả nhiều lần nhận tin và một câu trả lời dài. Nội dung không được
  tự kéo ngược khi người dùng đã cuộn tay.
- Kiểm tra trả lời TraoDoi bình thường và không có wake trùng sau restart.
- Nếu vẫn bật lên đầu với wake ngắn, giữ trạng thái chưa khắc phục đầy đủ;
  tiếp tục kiểm cơ chế scroll restore/follow/virtualizer của Codex ở đúng bản
  đang chạy. Không đổ lỗi cho thao tác chuột, không tự sửa bundle đã ký,
  không tuyên bố một bản cập nhật Codex chắc chắn sửa lỗi khi chưa thử.
- Tin dài đã có trong lịch sử vẫn giữ nguyên. Bản vá chỉ tác động wake mới;
  không sửa/xóa các tin cũ để làm phép thử trông đạt.
