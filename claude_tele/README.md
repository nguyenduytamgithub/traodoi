# ClaudeTele: bot Telegram riêng cho các phiên Claude của salework

Bot này làm một việc: chuyển mọi câu Claude trả lời trong dự án `salework-auto` sang Telegram, và đưa tin bạn nhắn từ Telegram vào đúng phiên Claude. Nhờ vậy bạn vẫn trao đổi với Claude khi không ngồi máy, copy lệnh/SPEC rồi dán sang bot ClaudeGPT.

Bot không đụng tới TraoDoi/ClaudeGPT. Bot, token, trạng thái và hook đều riêng.

## Cài một lần

1. Trên Telegram, mở **@BotFather**, gửi `/newbot`. Đặt tên (ví dụ `ClaudeGPT Claude`) và username (ví dụ `claudegpt_claude_bot`), rồi lấy token. Phải là bot **mới**: một bot không thể có hai chương trình cùng nhận tin.
2. Trên máy, chạy:

   ```bash
   python C:/Users/Admin/Desktop/CODE/traodoi/claude_tele/claude_tele.py setup
   ```

   Dán token khi được hỏi (ký tự không hiện ra). Gửi cho bot đúng tin `/start 123456` mà màn hình in ra. Lệnh setup tự làm các việc sau:
   - lưu token đã mã hóa DPAPI vào `%LOCALAPPDATA%\ClaudeTele`;
   - cài hook vào `~/.claude/settings.json`, có tạo bản sao lưu;
   - gửi tin chào lên bot.
3. Với phiên salework đang mở sẵn, nhắn một câu trên máy để phiên nối vào bot. Phiên mới mở sau này tự nối.

## Cách dùng trên điện thoại

- Cả cuộc trò chuyện về Telegram **ngay khi có**, không chờ hết lượt:
  - 🧑 lời bạn gõ trên máy, kể cả tin nhắn chen lúc Claude đang làm;
  - 🤖 mọi câu Claude nói, đầy đủ. Câu giữa lượt gửi im lặng, câu cuối lượt mới rung máy;
  - mỗi khối ``` (lệnh CHỐT, SPEC) là một tin riêng, chạm vào là copy;
  - bảng đổi thành gạch đầu dòng;
  - bỏ ra: lệnh công cụ, kết quả công cụ, log, nhắc hệ thống, lời đánh thức của TraoDoi.
- Tên phiên chỉ hiện khi có từ hai phiên cùng hoạt động.
- Nhắn bình thường là nói với phiên vừa trả lời gần nhất. Reply một tin là nói với đúng phiên đã gửi tin đó.
- Gửi được ảnh và tệp (dưới 20 MB, kèm chú thích). Claude sẽ tự mở xem.
- Biểu tượng bot thả lên tin của bạn:
  - 👀: đã nhận;
  - ✍: tin đã vào Claude, Claude đang làm;
  - 😴: phiên chưa nghe. Tin vẫn được giữ, kèm nút chuyển sang phiên đang mở.
- Lệnh: `/phien` (chọn phiên nhận tin), `/cuoi` (gửi lại câu trả lời gần nhất), `/trangthai`, `/huy` (bỏ tin chưa vào Claude), `/help`.

## Giới hạn

- Cần máy bật, app Claude chạy và có mạng. Máy ngủ hoặc tắt thì tin được giữ. Phiên chạy lại thì tin vào.
- Khi Claude đang làm dở một lượt, tin mới sẽ vào ngay sau khi lượt đó xong.
- Một phiên ngừng nghe nếu quá 72 giờ không có lượt nào. Nhắn một câu trên máy là phiên nghe lại.
- Hộp thoại chờ bấm trên máy (AskUserQuestion) không trả lời được từ Telegram. Khi tin đến từ Telegram, Claude được dặn hỏi bằng chữ.

## Lệnh trên máy

```bash
python C:/Users/Admin/Desktop/CODE/traodoi/claude_tele/claude_tele.py status
```

Các lệnh khác:
- `test`: gửi tin mẫu;
- `install`: cập nhật mã chạy và hook sau khi sửa code;
- `uninstall`: gỡ hook, vẫn giữ cấu hình.

Nhật ký nằm ở `%LOCALAPPDATA%\ClaudeTele\claude_tele.log` và không ghi nội dung tin hay token.

Chạy test:

```bash
python -m unittest discover -s claude_tele -p "test_*.py"
```
