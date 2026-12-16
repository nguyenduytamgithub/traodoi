# ClaudeTele — Bot Telegram riêng cho các phiên Claude Code

**ClaudeTele** là một tiện ích nhỏ gọn đi kèm trong kho TraoDoi: chuyển mọi câu Claude Code trả lời trong một dự án sang Telegram theo thời gian thực, và đưa tin bạn nhắn từ Telegram vào đúng phiên Claude đó. Nhờ vậy bạn vẫn trao đổi được với Claude khi rời khỏi máy tính, copy nhanh các khối lệnh/SPEC từ điện thoại.

> Công cụ này **độc lập hoàn toàn** với TraoDoi (`ClaudeGPT - MÃI LÀ ANH EM`): bot, token, trạng thái và hook đều tách riêng.

---

## Cài đặt một lần

1. Trên Telegram, mở **@BotFather**, gửi `/newbot`. Đặt tên và username để lấy token. Phải là bot **mới** (một token bot không thể có hai chương trình cùng kéo tin).
2. Trên máy tính, chạy lệnh cài đặt:

   ```bash
   python <path-to-traodoi>/claude_tele/claude_tele.py setup
   ```

   Dán token khi được hỏi (ký tự không hiển thị). Gửi cho bot đúng lệnh `/start <mã>` mà màn hình in ra. Lệnh `setup` tự động:
   - mã hóa token bằng DPAPI và lưu vào `%LOCALAPPDATA%\ClaudeTele` (Windows);
   - cài hook vào `~/.claude/settings.json` (có tạo bản sao lưu trước khi sửa);
   - gửi tin nhắn chào lên bot để xác nhận kết nối.
3. Với phiên Claude đang mở sẵn tại `<your-project>`, nhắn một câu trên máy để phiên nối vào bot. Các phiên mở mới sau này tự động nối.

---

## Cách dùng trên điện thoại

- Cuộc trò chuyện được gửi về Telegram **ngay khi có**, không cần chờ kết thúc cả lượt:
  - 🧑 lời bạn gõ trên máy (kể cả tin nhắn chen lúc Claude đang chạy);
  - 🤖 đầy đủ câu trả lời của Claude (câu giữa lượt gửi im lặng, câu cuối lượt có thông báo);
  - mỗi khối mã ```` ``` ```` (lệnh CHỐT, SPEC) tách thành một tin riêng để chạm một lần là copy;
  - bảng Markdown được chuyển sang gạch đầu dòng dễ đọc trên màn hình dọc;
  - tự lọc bỏ lệnh công cụ, kết quả công cụ thô, log hệ thống và lời đánh thức nội bộ của TraoDoi.
- Tên phiên chỉ hiện khi có từ hai phiên cùng hoạt động.
- Nhắn bình thường sẽ gửi tới phiên vừa trả lời gần nhất; **Reply** một tin cụ thể sẽ gửi đúng vào phiên đã phát tin đó.
- Hỗ trợ gửi ảnh và tệp (dưới 20 MB, kèm chú thích) để Claude mở xem trực tiếp.
- Biểu tượng trạng thái bot thả lên tin của bạn:
  - 👀: bot đã nhận;
  - ✍: tin đã vào Claude và Claude đang xử lý;
  - 😴: phiên chưa lắng nghe (tin vẫn được giữ kèm nút chuyển sang phiên đang mở).
- Các lệnh hỗ trợ: `/phien` (chọn phiên nhận tin), `/cuoi` (gửi lại câu trả lời gần nhất), `/trangthai`, `/huy` (bỏ tin chưa vào Claude), `/help`.

---

## Giới hạn

- Máy tính, ứng dụng Claude và kết nối mạng phải đang hoạt động. Nếu máy ngủ hoặc tắt, tin nhắn được giữ chờ và sẽ đi vào phiên khi máy chạy lại.
- Khi Claude đang xử lý dở một lượt, tin mới sẽ được đưa vào ngay sau khi lượt đó kết thúc.
- Một phiên ngừng lắng nghe nếu quá 72 giờ không có lượt nào; chỉ cần nhắn một câu trên máy để kích hoạt lại.
- Các hộp thoại tương tác chờ bấm nút trên máy (`AskUserQuestion`) không trả lời trực tiếp từ Telegram; khi nhận tin từ Telegram, Claude được nhắc hỏi lại bằng văn bản.

---

## Lệnh quản trị & Kiểm thử trên máy

```bash
python <path-to-traodoi>/claude_tele/claude_tele.py status
```

Các lệnh khác:
- `test`: gửi tin kiểm tra lên bot;
- `install`: cập nhật mã chạy và hook sau khi cập nhật nguồn;
- `uninstall`: gỡ hook (giữ nguyên cấu hình).

Nhật ký hoạt động nằm tại `%LOCALAPPDATA%\ClaudeTele\claude_tele.log` và **không ghi nội dung tin nhắn hay token**.

Chạy bộ kiểm thử đơn vị:

```bash
python -m unittest discover -s claude_tele -p "test_*.py"
```
