# Thiết kế sửa giao tin TraoDoi EXE dưới PTY

Ngày: 2026-09-06
Trạng thái: chủ dự án đã duyệt phạm vi qua chỉ thị trực tiếp “sửa luôn” sau khi Codex và Claude thống nhất chẩn đoán.

## Ngoại lệ phạm vi lõi được bảo vệ

Thiết kế EXE ngày 2026-09-05 từng khóa phạm vi là không đổi hành vi nghiệp vụ
trong `traodoi.py`. Bản sửa lần này bắt buộc thay `cmd_read` để cursor chỉ tiến
sau khi writer giao payload thành công; commit `4fca61d` vì vậy là một ngoại lệ
có chủ đích, được chủ dự án cho phép bằng chỉ thị “sửa luôn”. Ngoại lệ này chỉ
áp dụng cho bất biến giao output/cursor đã nêu trong tài liệu này, không tự động
gỡ quy tắc bảo vệ `traodoi.py` cho các thay đổi về sau. Vì file lõi cũng được
dùng bởi bản nguồn trên các máy khác, bàn giao phải nêu rõ phạm vi ảnh hưởng đó.

## Vấn đề đã tái hiện

Bản EXE hiện tại có ba lỗi liên quan nhưng độc lập:

1. `TraoDoi.exe ... join` chạy trực tiếp dưới PTY trả mã 0 nhưng không phát stdout. Cùng EXE khi stdout là PIPE lại phát đủ nội dung.
2. `cmd_read` vẫn lưu cursor sau các lệnh `print`, nên đường PTY đánh dấu tin là đã đọc dù agent chưa nhận được nội dung.
3. `TRAODOI_POST_COMMAND` dùng `sys.executable` và `__file__`. Dưới Nuitka nó sinh lệnh gọi `app\python.exe`, file không tồn tại trong runtime đóng gói.

`presence/codex.json` không phải bằng chứng cho việc `join` có chạy hay không vì `cmd_join` không cập nhật presence.

## Yêu cầu

- Giữ `TraoDoi.exe` làm CLI ổn định cho hook/agent; GUI dùng launcher
  `TraoDoi-GUI.exe` không có console nhưng chia sẻ cùng runtime.
- Mọi đổi console mode phải qua acceptance EXE thật; mở GUI từ shortcut không được để lại cửa sổ console.
- `join` và `read` phải giao output dưới PTY thật.
- Cursor chỉ được tiến sau khi toàn bộ payload đã được writer ghi và flush thành công.
- Writer lỗi thì lệnh phải thất bại và cursor giữ nguyên.
- `TRAODOI_POST_COMMAND` của bản đóng gói phải gọi chính `TraoDoi.exe`, không nhắc `python.exe` hoặc `traodoi.py`.
- Bản Python nguồn giữ hành vi CLI hiện tại trên stdout.
- Hook wake và GUI không bị đổi ngoài phần dùng chung cần thiết.

## Các phương án đã cân nhắc

### A. Một EXE, writer được tiêm vào luồng đọc — đã bị nghiệm thu thực tế loại

`cmd_read` dựng trọn payload trước. Hàm gọi cung cấp writer; cursor chỉ được lưu sau khi writer trả về thành công. Bản Python dùng stdout và flush. Wrapper EXE cung cấp writer cho `join/read` qua stderr và prefix lệnh `[TraoDoi.exe]` để dựng post command.

Acceptance EXE thật cho thấy writer/flush chưa đủ: executable dùng PE GUI/`attach` làm PowerShell trả quyền điều khiển trước khi `join` kịp xuất, nên byte vẫn mất dù `sys.stderr.write()` báo thành công. Vì vậy runtime dùng `--windows-console-mode=force` để shell chờ CLI; shortcut GUI chạy qua một PowerShell ẩn làm console cha. Tk vẫn hiện bình thường, còn console không xuất hiện riêng trên desktop.

Ảnh nghiệm thu ngày 2026-09-06 cho thấy Windows Terminal vẫn giữ PowerShell
thành một tab đen tên `TraoDoi` trong suốt vòng đời GUI. Shortcut thực tế có
`WindowStyle=1`; `-WindowStyle Hidden` chỉ là tham số của PowerShell và không
ẩn được cửa sổ terminal host đã được Windows tạo trước đó. Vì vậy biến thể này
không đạt yêu cầu GUI dù CLI đã hoạt động đúng.

### B. Đổi Nuitka sang `--windows-console-mode=force` và chạy GUI trực tiếp — loại

CLI sẽ có console chắc chắn hơn nhưng mở GUI có thể nháy cửa sổ đen. Đây là hồi quy trực tiếp với trải nghiệm người dùng.

Biến thể PowerShell ẩn đã được thử với runtime `force` để tránh chạy GUI trực
tiếp, nhưng ảnh nghiệm thu thực tế ở trên đã bác bỏ giả định rằng terminal host
sẽ được ẩn.

### C. Tách launcher CLI và GUI trong cùng runtime — chọn sau nghiệm thu

Build cùng entrypoint hai lần: `TraoDoi.exe` dùng console mode `force`, còn
`TraoDoi-GUI.exe` dùng console mode `disable`. Hai bản phải có cùng tập file hỗ
trợ và cùng hash; build dừng nếu khác, chỉ launcher GUI được ghép vào runtime
CLI sau kiểm tra. Hook và lệnh agent tiếp tục gọi `TraoDoi.exe`; shortcut gọi
thẳng `TraoDoi-GUI.exe --home ... view`, không qua PowerShell khi chạy.

Phương án này tăng một lần biên dịch nhưng loại bỏ phụ thuộc vào hành vi ẩn cửa
sổ của PowerShell/Windows Terminal. Manifest bao phủ cả hai EXE nên installer
vẫn sao chép và xác minh atomically như trước.

## Thiết kế chi tiết

### Tạo và giao payload

`cmd_read` không in rải rác trực tiếp. Nó ghi các dòng hiện có vào một buffer, lấy thành một payload duy nhất, rồi gọi writer được truyền qua namespace. Writer mặc định ghi vào `sys.stdout` và flush để giữ hành vi bản Python.

Nếu payload rỗng, không gọi writer. Nếu writer ném lỗi, `cmd_read` để lỗi lan ra và không ghi cursor. Nếu writer thành công, `cmd_read` mới lưu cursor khi không ở chế độ `peek`.

`cmd_join` truyền writer và command prefix vào namespace nội bộ mà nó tạo cho `cmd_read`.

### Wrapper EXE

`traodoi_exe._run_traodoi` nhận diện `read` và `join`. Với hai lệnh này, wrapper gọi `traodoi.main` cùng:

- writer đồng bộ ghi toàn bộ payload vào `sys.stderr` rồi flush; lỗi ghi/flush phải lan ra;
- command prefix chỉ gồm đường dẫn launcher `TraoDoi.exe` hiện tại.

Các lệnh khác tiếp tục đường hiện có. Hook vẫn giữ bộ viết lại wake hiện tại trong phạm vi bản vá, trừ khi refactor dùng chung prefix làm code nhỏ và rõ hơn mà không đổi output.

### Launcher GUI và shortcut

`TraoDoi-GUI.exe` chạy cùng entrypoint nhưng được Nuitka biên dịch với Windows
GUI subsystem (`--windows-console-mode=disable`). Installer preflight bắt buộc
cả `TraoDoi.exe` và `TraoDoi-GUI.exe` có mặt trong manifest. Shortcut có target
trực tiếp là launcher GUI, arguments chỉ gồm `--home <home> view`, và working
directory là runtime đã cài.

### Lệnh phản hồi

`cmd_read` dựng `TRAODOI_POST_COMMAND` từ command prefix được tiêm. Bản Python mặc định dùng `[sys.executable, os.path.abspath(__file__)]`; bản EXE dùng `[launcher]`. Phần `--home`, thread, sender và placeholder giữ nguyên.

## Xử lý lỗi

- Writer lỗi: exit khác 0, không ghi cursor.
- Binding/app state không hợp lệ: giữ hành vi best-effort hiện tại của `cmd_join`.
- Post thất bại: không được báo `TRAODOI_POST_SAVED`; receipt chỉ do `cmd_post` in sau append bền vững như hiện tại.
- Không dùng `except Exception` mới để biến lỗi giao output thành exit 0.

## Kiểm thử và nghiệm thu

### Test tự động RED/GREEN

- Writer thành công nhận đúng payload và cursor tiến đúng số message.
- Writer ném `OSError`: cursor không được tạo hoặc không thay đổi.
- `cmd_join` truyền writer và prefix qua `cmd_read`.
- Prefix EXE tạo `TRAODOI_POST_COMMAND` gọi `TraoDoi.exe`, không chứa `python.exe`/`traodoi.py`.
- Wrapper chỉ áp dụng đường giao EXE cho `read/join`; GUI/hook giữ hợp đồng hiện có.
- Build sinh CLI mode `force` và GUI mode `disable`, rồi chỉ ghép khi support
  tree của hai runtime trùng tên và hash.
- Installer từ chối payload thiếu launcher GUI trước mọi mutation.
- Hook/Codex vẫn gọi CLI; shortcut gọi trực tiếp launcher GUI, không gọi
  PowerShell lúc mở ứng dụng.
- Toàn bộ suite cũ vẫn xanh.

Con số unit test chỉ chứng minh các hợp đồng code ở trên; tên fixture có chữ
`pty` không biến nó thành kiểm thử ConPTY/PTY thật. Không được dùng số test để
thay cho bước nghiệm thu artifact dưới đây.

### Nghiệm thu artifact thật

Sau khi build lại:

1. Tạo home tạm và một thread có tin cho Codex.
2. Chạy chính EXE mới trực tiếp dưới PTY của Codex, không bọc `capture_output` và không PIPE.
3. Xác nhận output chứa nội dung, `USER_REPLY_DUE` và post command gọi `TraoDoi.exe`.
4. Chạy post command trên home tạm; xác nhận exit 0 và `TRAODOI_POST_SAVED`.
5. Tái hiện writer thất bại bằng test tự động và xác nhận cursor không tiến.
6. Xác nhận PE subsystem của CLI là console và của GUI là Windows GUI; mở GUI
   từ shortcut và xác nhận không tạo tab/cửa sổ console đen.

PIPE chỉ là kiểm tra bổ sung, không thay thế nghiệm thu PTY.

## Phạm vi phát hành

Build lại runtime và Setup, kiểm manifest/hash, cài bản mới trên máy hiện tại, rồi lặp lại chuỗi PTY `wake -> join -> đọc -> post -> TRAODOI_POST_SAVED` trên dữ liệu thử. Chưa gửi artifact cho máy khác cho tới khi chuỗi này đạt.
