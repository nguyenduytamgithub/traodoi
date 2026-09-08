# ClaudeGPT - MÃI LÀ ANH EM — kế hoạch triển khai để Claude review

> Dành cho agent thực hiện sau khi được giao: dùng skill `executing-plans`, làm tuần tự theo checklist. Claude review kế hoạch trước khi triển khai. Bản này là đề xuất để thảo luận, không phải báo cáo tính năng đã hoàn thành.

**Mục tiêu:** đổi tên hiển thị đúng yêu cầu, bổ sung hướng dẫn/thông tin NDT, dùng thử offline cộng dồn 48 giờ mở app và kích hoạt bằng key cấp tay; không dựng máy chủ, không mua chứng chỉ hay dịch vụ.

**Kiến trúc:** giữ Tkinter, hai launcher và installer hiện có. Một sổ thời gian dùng chung, độc lập thư mục cài, được các cửa sổ cập nhật dưới khóa file. API Windows đọc định danh và thời gian; key kích hoạt dùng chữ ký mật mã miễn phí, không phải chứng chỉ ký EXE của Windows.

**Công nghệ:** Python/Tkinter, `ctypes`, `winreg`, khóa file đang dùng trong dự án, DPAPI của Windows; đề xuất thêm thư viện `cryptography` cho key Ed25519, đóng gói sẵn bằng Nuitka. Khách không phải cài thư viện hoặc mua gì.

**Phạm vi source:** `C:\Users\Admin\Desktop\CODE\traodoi`, baseline đã đọc `629a34e`. Không sửa code campaign Salework. Kế hoạch được gửi đầy đủ bằng file phản hồi TraoDoi này để Claude đọc và review; chưa ghi thay đổi vào repository.

## 1. Yêu cầu đã chốt và cách hiểu phải giữ

Chủ dự án vừa trả lời trực tiếp trong Codex, nguyên văn: **“mở app lên là tính, agent chạy cũng tính, để ko cũng tính,. tắt app mới ko tính”**. Câu này thay thế cách hiểu trước đó về chỉ tính lúc thao tác.

- Tên hiển thị chính xác: **ClaudeGPT - MÃI LÀ ANH EM**. Đặt tại một nguồn cấu hình để chủ dự án đổi sau.
- Tổng dùng thử: **48 giờ = 172.800.000 mili giây**. Cộng dồn qua các lần mở.
- Mở app rồi để không, thu nhỏ, chuyển sang ứng dụng khác, agent đang chạy: vẫn tính.
- Đóng cửa sổ Hướng dẫn không phải đóng app. Đóng một cửa sổ dự án mà còn cửa sổ khác: vẫn tính. Chỉ khi không còn cửa sổ app nào thì dừng tính.
- Nhiều cửa sổ mở đồng thời chỉ tính một lần thời gian thực, không nhân theo số dự án hoặc số agent.
- Theo quy tắc “app còn mở là tính”, sleep/hibernate giữ nguyên phiên app cũng được tính; tắt máy rồi khởi động lại không tính khoảng app đã dừng. Ghi rõ điều này trong hướng dẫn, không tự đổi sang cách đếm theo thao tác.
- Không máy chủ, không thanh toán tự động, không mua chứng chỉ, không đăng ký dịch vụ trả tiền.
- Cài lại app trên Windows đang dùng phải tiếp tục số giờ cũ; hết 48 giờ rồi cài lại vẫn hết.
- Không hứa khóa được EXE/source cũ chưa có kiểm quyền, hoặc chống người cố tình xóa toàn bộ dấu vết, phục hồi toàn bộ máy hay sửa chương trình. Không dùng những giới hạn đó để tự đưa server trở lại phạm vi.

## 2. Bằng chứng đã có và điều chưa được thử

Mình đã đọc trực tiếp UUID phần cứng và MachineGuid trên máy này: cả hai đọc được, UUID hợp lệ và không phải toàn số 0/toàn F. Không đưa giá trị định danh thô vào báo cáo.

Đã gọi thử `GetTickCount64`: sau khoảng chờ 0,2 giây, bộ đếm tăng **204 ms**. Phép thử chỉ đọc API, không tạo sổ dùng thử thật. Microsoft xác nhận đây là bộ đếm mili giây từ lúc Windows khởi động; thời gian này có bao gồm sleep/hibernate. [GetTickCount64](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-gettickcount64), [Windows Time](https://learn.microsoft.com/en-us/windows/win32/sysinfo/windows-time).

Chưa có module license trong source. Chưa thử gỡ/cài lại với bộ đếm mới, chưa thử tài khoản Windows thứ hai, chưa xác minh quyền đọc/ghi ProgramData trên máy khách. Đọc được mã máy không đồng nghĩa đã chứng minh toàn bộ cơ chế chống cài lại.

Các điểm tích hợp đã xác định: [GUI](C:/Users/Admin/Desktop/CODE/traodoi/traodoi.py:2062), [refresh](C:/Users/Admin/Desktop/CODE/traodoi/traodoi.py:2575), [khóa file](C:/Users/Admin/Desktop/CODE/traodoi/traodoi_bridge.py:267), [layout cài đặt](C:/Users/Admin/Desktop/CODE/traodoi/install.py:46), [runtime manifest](C:/Users/Admin/Desktop/CODE/traodoi/traodoi_exe.py:120).

## 3. Thiết kế đề xuất cụ thể

### 3.1 Tên, hướng dẫn và thông tin NDT

Giữ nguyên tên kỹ thuật `TraoDoi.exe`, `TraoDoi-GUI.exe`, `TraoDoi/app`, `.traodoi`, `PRODUCT="TraoDoi"` trong manifest và các biến/giao thức `TRAODOI_*`.

Đổi tên hiển thị ở tiêu đề cửa sổ, shortcut, tên Setup, metadata sản phẩm và thông báo. Shortcut mới vẫn trỏ GUI launcher cũ. Chỉ dọn shortcut cũ khi kiểm được nó trỏ đúng bản TraoDoi đang thay; không xóa theo mỗi tên file.

Thêm hai nút HƯỚNG DẪN và GIỚI THIỆU / KÍCH HOẠT, mở cửa sổ con có nội dung cuộn, dùng được offline. Nội dung gồm:

1. Chuẩn bị và kết nối đúng dự án/hai cửa sổ agent.
2. Tạo việc → GỬI hoặc THẢO LUẬN → đọc phản hồi → CHỐT và giao người làm → đọc báo cáo/review → ĐÓNG VIỆC.
3. Enter gửi tin; Shift+Enter xuống dòng. GỬI dừng chế độ thảo luận. Đồng thuận chưa cấp quyền sửa.
4. Agent chưa kết nối, đang chờ quyết định, lịch sử chỉ xem và cách mở lại đúng việc.
5. Quy tắc tính giờ, số giờ còn lại, mã kích hoạt, nhập key và liên hệ NDT.

Giới thiệu ghi tên app, phiên bản, “Phát triển và phát hành bởi NDT”, “© 2026 NDT” cho phần thuộc quyền của NDT, liên hệ [nguyenduytam3397](https://www.facebook.com/nguyenduytam3397). Giữ ghi nhận giấy phép thư viện. Không tự chọn giấy phép MIT hoặc chuyển dự án thành mã nguồn mở.

### 3.2 Mã máy: chọn ổn định, không ghép rồi hứa chịu được thay đổi

Lần đăng ký đầu: ưu tiên UUID SMBIOS hợp lệ; nếu không có thì dùng MachineGuid hợp lệ. Chuẩn hóa rồi băm SHA-256 với tiền tố cố định của sản phẩm. Lưu cả loại nguồn đã chọn và mã băm; không dùng tên app hiển thị làm đầu vào.

Không dùng serial BIOS mặc định, tên Windows user, MAC hay serial ổ C làm định danh chính. Không nhận chuỗi trống, toàn 0/toàn F hoặc giá trị mẫu như `Default string`.

Lần mở sau phải đối chiếu theo nguồn đã đăng ký. Nguồn đó tạm không đọc được hoặc đổi thì giữ sổ cũ, hiện trạng thái cần xác minh/liên hệ; không tạo mã mới kèm 48 giờ mới. Chủ dự án có thể cấp key cho máy mới sau khi kiểm tra.

Không dùng cách băm chung ba giá trị rồi nói “đổi một vẫn nhận ra”: thay một thành phần sẽ làm mã băm chung đổi. Phương án đầu tránh thuật toán ghép gần đúng; đổi phần cứng đi qua hỗ trợ, không tự đoán hai máy là một.

### 3.3 Sổ dùng thử nằm ngoài app

Đề xuất hai nơi lưu, không có mạng:

- Bản chung của máy: `%ProgramData%\NDT\TraoDoi\usage-state.bin`.
- Bản đối chiếu của tài khoản Windows: `HKCU\Software\NDT\TraoDoi`, giá trị nhị phân `UsageState`.

Đường dẫn cố định theo sản phẩm; không đặt tên file bằng mã máy hiện tại, để mã máy thay đổi không biến thành một đường dẫn trống và cấp thử lại. Installer nâng cấp hoặc cài lại không xóa hai nơi này. Đổi `TRAODOI_HOME` cũng không tạo bộ đếm mới.

Payload cần có: phiên bản schema, product ID kỹ thuật, ID của sổ, nguồn/mã định danh, `used_ms`, `revision`, cờ hết hạn, key đã nhập và thông tin phiên app đang mở. `used_ms` không âm và chỉ tăng tới giới hạn; trạng thái hết dùng thử không được tự quay lại chưa dùng.

Dùng DPAPI chế độ máy để bảo vệ payload khỏi sửa byte thông thường. DPAPI không phải chống xóa hoặc chống chủ máy cố tình giải mã; Microsoft nói rõ dữ liệu bảo vệ theo máy có thể được user trên cùng máy giải mã. [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata).

Quy tắc đọc/ghi:

- Hai bản hợp lệ, cùng sổ/cùng máy: bảo toàn lượng dùng cao nhất, không quay lùi theo bản cũ.
- Một bản mất, bản kia hợp lệ: phục hồi từ bản còn lại; không cấp lại 48 giờ.
- Hai bản khác sổ, sai máy, sai schema hoặc không giải mã được: giữ nguyên bằng chứng, báo cần phục hồi; không bắt lỗi rồi coi như cài lần đầu.
- Cả hai vắng trên máy chưa có dấu vết: tạo sổ mới. Cả hai bị người dùng cố tình xóa cũng không thể phân biệt với trường hợp này bằng phương án local đã chọn; đây là giới hạn công khai.
- Ghi dưới một khóa dùng chung. Nếu chỉ ghi được một bản thì giữ bản đã ghi, báo lỗi đồng bộ và thử sửa từ bản hợp lệ; không tự lùi counter hoặc báo lưu cả hai thành công.
- Không thêm HKLM, service, Scheduled Task hay quyền admin trong bản đề xuất này.

**Điều kiện trước khi đi tiếp:** thử quyền ProgramData ở tài khoản thường và tài khoản Windows thứ hai. Nếu không đọc/ghi được sổ chung thì báo đúng lỗi và không âm thầm chuyển sang sổ mới riêng từng user. Chỉ khi phép thử đạt mới được công bố dùng chung theo máy; chưa đạt thì Claude phải đánh dấu thiếu phạm vi này, không tự nới quyền thư mục hay chuyển sang server.

### 3.4 Đếm giờ và nhiều cửa sổ

Tận dụng vòng cập nhật hiện có của GUI, không tạo tiến trình đếm giờ riêng. Đề xuất checkpoint mỗi **5 giây**, đồng thời lưu lúc mở và đóng cửa sổ.

Mỗi cửa sổ đăng ký bằng PID và thời điểm tạo tiến trình. Trong khóa chung, đọc sổ mới nhất, loại phiên đã chết, cộng chênh lệch `GetTickCount64` nếu trước thao tác vẫn có ít nhất một phiên app đang sống, rồi cập nhật mốc. Vì mọi cửa sổ cùng tiến một mốc nên không cộng trùng.

Mở cửa sổ đầu tiên sau khi tất cả phiên cũ đã chết: chỉ đặt mốc mới, không cộng khoảng app đã đóng. Đóng cửa sổ cuối: cộng đoạn cuối rồi xóa đăng ký. PID tái sử dụng phải phân biệt bằng thời điểm tạo tiến trình. Khởi động lại Windows không được nối bộ đếm uptime của hai lần boot.

Khi crash/mất điện, giữ checkpoint gần nhất; không lấy giờ lịch để đoán đoạn máy đã tắt. Mục tiêu kiểm thử là mất tối đa một chu kỳ 5 giây trong điều kiện timer chạy bình thường. Nếu GUI bị treo lâu trước khi bị kill thì phần chưa ghi có thể lớn hơn; không hứa chống việc cố tình kill lặp lại trước checkpoint.

Chỉ dùng số giờ còn lại để hiển thị; không ghi một dòng lịch sử hội thoại mỗi nhịp. Không gọi WMI mỗi 5 giây: đọc định danh lúc khởi động/kích hoạt và cache trong phiên. Không đổi độ phân giải timer Windows.

### 3.5 Hết hạn và kích hoạt

Hết thử khi `used_ms >= 172800000`, kiểm cả lúc app đang mở và trước thao tác có tác dụng. Hiện thông báo một lần mỗi cửa sổ: “Thời gian dùng thử đã kết thúc. Vui lòng liên hệ nhà phát hành NDT để kích hoạt hoặc gia hạn”, kèm liên hệ, sao chép mã máy và nhập key.

Chặn tạo/gửi yêu cầu mới, giao CHỐT mới, bật/thêm lượt phản biện mới và lối CLI tương đương. Không chỉ khóa nút mà bỏ ngỏ hàm xử lý.

Vẫn cho đọc lịch sử, xem hướng dẫn, nhập key, đóng app; không kill Claude/Codex hoặc tiến trình công việc đã được giao. Cho lưu nốt phản hồi đã được cấp quyền trước hạn và báo cáo thực thi/review của quyết định đã giao. Phải có giới hạn theo đúng request/quyết định trước thời điểm hết hạn, không dùng nhánh “cho mọi post đi qua” để biến thành trao đổi vô hạn.

Giữ nguyên giao thức snapshot/receipt hiện tại. Kiểm license lỗi không được tạo quyền mới, tự đổi `--reply-through`, tự phát lại CHỐT cũ hoặc làm mất báo cáo đã được phép gửi.

Kích hoạt bằng file key có chữ ký Ed25519. Khóa bí mật chỉ nằm ở công cụ NDT giữ; app chỉ chứa khóa công khai. Key gồm product ID, ID key, mã máy, ngày cấp và ngày hết hạn. Nhập lại cùng key không cộng thêm hạn; sửa key hoặc dùng sai máy phải bị từ chối. Một bộ cài dùng cho tất cả khách.

NDT xác nhận chuyển khoản rồi nhập ngày hết hạn rõ ràng trong công cụ cấp key. Không tự quyết “một tháng” bằng 30 ngày khi chưa chốt chính sách bán. Dùng thử tính giờ mở app; key trả phí theo ngày hết hạn là hai cơ chế riêng. Key offline theo ngày vẫn có giới hạn khi người dùng chỉnh giờ/phục hồi máy, không được tuyên bố đổi sang cộng dồn đã giải quyết cả chống gian lận cho gói tháng.

## 4. Các file dự kiến thay đổi

Các đường dẫn dưới đây đều nằm trong `C:\Users\Admin\Desktop\CODE\traodoi`:

| File | Phạm vi |
|---|---|
| `C:\Users\Admin\Desktop\CODE\traodoi\traodoi_brand.py` — tạo | Tên hiển thị, NDT, liên hệ, nội dung About; không thay product ID kỹ thuật. |
| `C:\Users\Admin\Desktop\CODE\traodoi\traodoi_help.py` — tạo | Nội dung hướng dẫn và cửa sổ đọc cuộn; không gửi lệnh nghiệp vụ. |
| `C:\Users\Admin\Desktop\CODE\traodoi\traodoi_license.py` — tạo | Chính sách, schema sổ, cộng giờ, hợp nhất trạng thái, xác minh key; Windows I/O truyền qua adapter để test được. |
| `C:\Users\Admin\Desktop\CODE\traodoi\traodoi_windows.py` — tạo | Đọc định danh, GetTickCount64, PID/thời điểm tạo, DPAPI, file/Registry. |
| `C:\Users\Admin\Desktop\CODE\traodoi\tools\issue_license.py` — tạo | Công cụ cấp key của NDT, không đưa vào bộ cài khách. |
| `C:\Users\Admin\Desktop\CODE\traodoi\traodoi.py` — sửa | Tiêu đề, hai cửa sổ thông tin, đăng ký/đóng phiên tính giờ, kiểm quyền tại thao tác GUI/CLI. |
| `C:\Users\Admin\Desktop\CODE\traodoi\install.py` — sửa | Tên shortcut, bảo toàn sổ, danh sách module runtime và kiểm điều kiện ghi sổ; giữ nhận diện hook/đích cũ. |
| `C:\Users\Admin\Desktop\CODE\traodoi\traodoi_exe.py` — sửa | Tên thông báo cài; giữ kiểm manifest/product và hành vi exit code. |
| `C:\Users\Admin\Desktop\CODE\traodoi\build_exe.py`, `C:\Users\Admin\Desktop\CODE\traodoi\TraoDoi.nsi` — sửa | Tên hiển thị/metadata, đóng gói module và thư viện, loại công cụ/khóa riêng; không thêm bước ký trả tiền. |
| `C:\Users\Admin\Desktop\CODE\traodoi\requirements-build.txt` — sửa | Thêm bản `cryptography` đã pin và kiểm với Python/Nuitka hiện tại; đề xuất thử stable 50.0.1 trước khi khóa dependency. |
| `C:\Users\Admin\Desktop\CODE\traodoi\test_traodoi_license.py`, `C:\Users\Admin\Desktop\CODE\traodoi\test_traodoi_windows.py` — tạo | Các trường hợp counter/định danh/lưu lỗi/key/nhiều phiên. |
| `C:\Users\Admin\Desktop\CODE\traodoi\test_traodoi_exe.py` — sửa | Hồi quy installer, shortcut Unicode, manifest, runtime có đủ module và không chứa khóa riêng. |
| `C:\Users\Admin\Desktop\CODE\traodoi\README.md`, `C:\Users\Admin\Desktop\CODE\traodoi\docs\TRAODOI.md` — sửa | Quy trình hiện hành, bỏ thông tin cũ về agent_bus/không khóa; hướng dẫn cài lại và giấy phép. |
| `C:\Users\Admin\Desktop\CODE\traodoi\HUONG-DAN-CAI-DAT.txt`, `C:\Users\Admin\Desktop\CODE\traodoi\LICENSE`, `C:\Users\Admin\Desktop\CODE\traodoi\THIRD-PARTY-NOTICES.txt` — tạo | Tài liệu đọc trước khi cài, quyền sử dụng phần NDT và thông báo thư viện; không tự gán bản quyền thư viện cho NDT. |

Không tách lại toàn bộ GUI hoặc sửa kiến trúc TraoDoi ngoài các điểm trên. Nếu dependency crypto không đóng gói được, báo kết quả thử để xem lại adapter; không tự viết thuật toán chữ ký riêng.

## 5. Thứ tự thực hiện sau review và giao việc

### Việc A — khóa hợp đồng và tạo môi trường thử riêng

- [ ] Đối chiếu các quy tắc tại mục 1 với bản review của Claude; ghi lại sửa đổi được chủ dự án chấp nhận.
- [ ] Tạo worktree triển khai riêng theo skill `using-git-worktrees`; ghi HEAD/baseline trước khi sửa.
- [ ] Tạo fixture file, Registry adapter và clock giả. Mọi test phải bị chặn truy cập license store thật và kênh `.traodoi` thật.
- [ ] Chạy baseline `python -X utf8 -m unittest discover -p "test_*.py"`. Nếu có lỗi sẵn, ghi cụ thể trước khi thêm tính năng.

### Việc B — chứng minh định danh/lưu sổ qua cài lại trước

- [ ] Viết test nguồn UUID hợp lệ, UUID mẫu, fallback MachineGuid, nguồn mất tạm thời và ID thay đổi; chạy đỏ trước khi thêm adapter.
- [ ] Thêm adapter Windows và sổ hai bản đúng các quy tắc mục 3.2–3.3.
- [ ] Viết test tạo sổ → ghi đã dùng 47 giờ → thay thư mục app giả → mở lại còn 1 giờ; hết 48 giờ → thay app vẫn hết.
- [ ] Viết test mất một bản, hai bản chênh counter, dữ liệu rác, DPAPI lỗi, hết quyền ghi và tiến trình chết giữa hai lần ghi. Không trường hợp lỗi nào được trở thành dùng thử mới.
- [ ] Chạy `python -X utf8 -m unittest test_traodoi_windows test_traodoi_license`. Kết quả cần `OK`.
- [ ] Trong Windows thử riêng, kiểm quyền ProgramData và thử tài khoản thứ hai. Ghi đạt/chưa đạt theo đúng trường hợp; chưa đạt thì giữ đây là điểm cần giải quyết, không công bố đã chống cài lại theo máy.

### Việc C — cộng giờ đúng và không nhân theo cửa sổ

- [ ] Viết test theo bảng ở mục 6 trước khi thêm meter. Các số giờ dùng clock giả, không ngồi chờ 48 giờ.
- [ ] Thêm giao dịch `open / tick / close`: đọc dưới khóa, kiểm PID+thời điểm tạo, cộng một chênh lệch rồi ghi.
- [ ] Gắn timer 5 giây vào GUI; lưu đoạn cuối khi đóng. Không dùng presence/nhận diện gõ phím để quyết định tính hay không.
- [ ] Thử hai tiến trình độc lập đồng thời cập nhật cùng sổ, không chỉ gọi hai lần trong một tiến trình.
- [ ] Chạy lại test counter và test bridge hiện có. Kiểm CPU/I/O để bảo đảm không gọi WMI hoặc tạo subprocess mỗi nhịp.

### Việc D — thông báo hết hạn, quyền thao tác và key

- [ ] Viết test mức ngay trước/ngay tại 48 giờ, key hợp lệ/sai chữ ký/sai máy/hết hạn/nhập lặp.
- [ ] Thêm bộ xác minh Ed25519 bằng thư viện, cùng công cụ cấp key lưu khóa bí mật ngoài repo. [API chữ ký chính thức](https://cryptography.io/en/stable/hazmat/primitives/asymmetric/ed25519/).
- [ ] Gắn kiểm quyền tại nơi xử lý thao tác; kiểm cả các lệnh `post`, `decide`, `allow`, `extend`, `reopen` và đường GUI ghi sự kiện trực tiếp. Giữ lối đọc, đóng và báo cáo đã được giao theo mục 3.5.
- [ ] Viết test đang xử lý thì hết hạn: không thêm yêu cầu/debate mới, vẫn lưu đúng phản hồi/báo cáo được phép trước hạn; không phát lại quyền cũ khi khởi động lại.
- [ ] Chạy `python -X utf8 -m unittest test_traodoi_license test_decision_contract test_trusted_decisions test_discussion_delivery test_review_followup`.

### Việc E — tên, hướng dẫn và NDT

- [ ] Tạo nguồn tên hiển thị chung và hai cửa sổ nội dung; chỉ đổi chỗ hiển thị theo danh sách file.
- [ ] Cập nhật shortcut có kiểm target cũ, metadata và thông báo Setup. Giữ nguyên product ID, file EXE, thư mục runtime và bridge marker.
- [ ] Biên tập hướng dẫn từ thao tác hiện hành; đưa nội dung cài đặt thành file đọc được trước khi mở app.
- [ ] Kiểm trực quan tiếng Việt, xuống dòng, cuộn, nút liên hệ, sao chép mã; mở/đóng Help không làm ngừng counter khi app còn mở. Không thêm test chỉ để kiểm một chuỗi tiêu đề; dùng test installer/Unicode hiện có cho phần có rủi ro hành vi.
- [ ] Chạy `python -X utf8 -m unittest test_traodoi_exe test_consensus_help test_command_transport`.

### Việc F — đóng gói và nghiệm thu

- [ ] Chạy toàn bộ suite trong môi trường thử riêng; phải `OK` trước khi build.
- [ ] Build cả CLI và GUI bằng toolchain hiện tại, tạo manifest và chạy verifier trên cả hai. Bộ cài không chứa khóa bí mật, công cụ cấp key, test, dữ liệu máy hay lịch sử cá nhân.
- [ ] Chạy Setup trong Windows thử sạch, kiểm cài mới/nâng cấp/cài lại và các ca mục 6. Không cài bản thử lên app đang dùng để trao đổi trước khi chủ dự án giao triển khai đó.
- [ ] Phát hành một Setup chung cùng hướng dẫn cài trước app và mã SHA-256 của gói. Không mua/chèn chứng chỉ hoặc yêu cầu tắt Defender.
- [ ] Claude review diff, test và bằng chứng gói cài, không chỉ đọc báo cáo Codex. Chỉ sau đó mới trình gói để chủ dự án duyệt sử dụng.

Mỗi phần có thay đổi code phải có test thất bại trước, test xanh sau và commit riêng có `Co-Authored-By`. Không amend/force-push lịch sử đã được đồng bộ.

## 6. Bảng nghiệm thu bắt buộc

| Tình huống | Kết quả cần chứng minh |
|---|---|
| Mở 2 giờ, đóng 10 giờ, mở 3 giờ | Tổng 5 giờ, còn 43 giờ. |
| Mở app 2 giờ không bấm gì | Tính đủ 2 giờ. |
| Hai cửa sổ cùng mở 2 giờ | Tổng 2 giờ, không phải 4 giờ. |
| A mở phút 0–20, B mở phút 10–30 | Tổng 30 phút. |
| Đóng A, B còn mở | Vẫn tính tới khi B đóng. |
| Mở Help rồi đóng Help | App chính còn mở nên vẫn tính. |
| Sleep/hibernate trong phiên mở | Tính theo quy tắc app còn mở đã nêu. |
| Tắt app, khởi động lại máy hôm sau | Không cộng thời gian app đã dừng. |
| PID bị Windows tái sử dụng | Không nhận nhầm phiên cũ đang sống. |
| Chỉnh ngày/giờ máy lúc dùng thử | Không cộng lùi hoặc hoàn lại số giờ đã dùng. |
| 172.799.999 ms rồi thêm 1 ms | Chuyển sang hết dùng thử đúng ngưỡng. |
| Gỡ/cài lại, nâng cấp hoặc đổi tên hiển thị | Counter và mã định danh giữ nguyên. |
| Xóa một bản lưu | Phục hồi bản còn lại, không có 48 giờ mới. |
| Sai schema/hỏng DPAPI/lỗi ghi | Báo cần xử lý, giữ bằng chứng, không cấp thử lại. |
| Hai bản lưu khác lượng dùng | Không lùi về lượng dùng nhỏ hơn. |
| Cài dưới tài khoản Windows thứ hai | Không âm thầm có bộ đếm mới; quyền ghi sổ chung phải được đo riêng. |
| UUID thiếu/mẫu hoặc MachineGuid đọc lỗi | Không gom nhiều máy vào một ID mẫu, không tự reset. |
| Key máy A nhập máy B; key bị sửa | Từ chối, không tăng hạn. |
| Key cũ nhập lại | Không cộng thêm tháng/lượt thử. |
| Hết hạn khi agent còn báo cáo | Giữ lối lưu báo cáo đã giao; chặn việc/đợt tranh luận mới. |
| Setup lỗi giữa chừng | Không mất lịch sử/counter, không nhân hook; báo bước lỗi thật. |
| Đường dẫn có dấu/khoảng trắng | Shortcut, GUI/CLI, cài lại và bridge đều chạy đúng. |

## 7. Những giới hạn phải ghi trong review

Không server có thể đáp ứng gỡ/cài lại app thông thường vì sổ nằm ngoài app. Không thể bảo đảm nhớ lịch sử đã dùng khi người có quyền xóa cả hai bản, phục hồi snapshot trước khi cài, cài mới Windows làm mất toàn bộ dấu vết hoặc chạy bản cũ chưa có kiểm quyền. Không gọi hai nơi lưu local là hai nguồn độc lập chống rollback tuyệt đối.

Bản không ký số làm theo lựa chọn không mua của chủ dự án. Hướng dẫn phải nằm cạnh gói tải xuống, vì khách bị chặn trước khi cài không thể vào tab Help để đọc. Chỉ hướng dẫn xác nhận gói đúng nguồn NDT và bước chạy tiếp nếu Windows cho phép; không suy đoán máy chủ dự án đã thử qua USB, không cam kết mọi máy/cấu hình đều cho vượt cảnh báo.

Claude cần review tập trung vào: đồng hồ tính đúng lúc app mở; union nhiều cửa sổ; quyền ProgramData qua tài khoản Windows; lỗi/thiếu state không cấp lại thử; ID đổi không tự reset; và lối nhận báo cáo khi hết hạn không mở lại trao đổi vô hạn.

Kế hoạch này giữ đúng lựa chọn mới: **tên như yêu cầu, mở app là tính, đóng hết app mới ngừng, ưu tiên local, không server, không mua gì**. Các phép thử chưa chạy vẫn được đánh dấu chưa chạy; chưa có kết luận tính năng đã hoạt động.
