# SPEC v3 — Bộ cài nhanh Windows x64 và Mac Apple Silicon

Bản để hai bên xác nhận cùng nội dung. Chủ đã giao trực tiếp: Codex làm, Claude kiểm. Chưa coi bản này là đồng thuận trước khi Claude xác nhận đúng SHA256.

## LÀM THEO

Phương án kết hợp trong Thảo luận 419: tận dụng Setup Windows và quy trình đóng–cài–mở lại do Claude đề xuất; bổ sung đối chiếu tiến trình, đóng bình thường, rollback có kiểm tra thay đổi đồng thời, gói Mac tự chứa và đường gọi executable/helper do Codex kiểm tra. Giữ chức năng của 4.0.9 cộng hotfix `dc8db65fdc0eaf3ffc7a1f78cdc009f942605ce2`.

## GIAO CHO

Codex MAIN chịu trách nhiệm thực hiện toàn bộ nguồn, kiểm thử, đóng gói và cài thử; điều phối thao tác native qua phiên Mac hiện có khi cần. Claude chỉ rà soát độc lập từng mốc và bản tích hợp cuối, không sửa chồng lên mã Codex. Không tạo thêm agent hoặc framework điều phối cho công việc này.

## MỤC TIÊU

Mỗi nền tảng có một tệp mang sang máy khác: Windows `TraoDoi-Setup-<version>.exe`; Mac một ZIP chứa ứng dụng cài tự chứa. Người dùng giải nén nếu là ZIP, mở bộ cài, xác nhận Cài và nhận cửa sổ bản mới; máy nhận không cần Python, pip, brew, compiler, Terminal hay script riêng theo máy.

Trên các máy nghiệm thu đã đủ điều kiện: từ xác nhận Cài tới cửa sổ bản mới có heartbeat không quá 120 giây; lần mở ứng dụng sau cài không quá 10 giây. Đây là tiêu chí phải đo, chưa phải kết quả đã đạt. Ghi riêng thời gian tải tệp, build, đăng nhập và thao tác cấp quyền hệ điều hành.

## PHẠM VI

- Windows 10/11 x64 và Mac Apple Silicon M1 trở lên theo xác nhận trực tiếp của chủ. Mac thử trên máy đang có macOS 26.6.2; khai rõ minimum OS thực tế của toàn bộ bundle và điều kiện Claude/Codex, không suy từ một máy thành đã thử mọi phiên bản OS. Mac Intel và Windows ARM không thuộc đợt này.
- Thay đổi bộ cài, đóng gói, định vị runtime/executable, tương thích đường gọi khi compiled, đóng/mở lại view và rollback cần thiết cho việc cài. Giữ UI nghiệp vụ, giao thức quyền, binding, cursor, snapshot, chống trùng, logic wake và tính năng hiện có.
- Máy nhận phải có Claude và ChatGPT/Codex cài, đăng nhập và dùng được cho tài khoản hiện tại. Máy mới chọn dự án và nối phiên như hiện nay; bộ cài không chép session/login/token/binding/lịch sử từ máy khác, không tự gửi tin chủ hoặc tự Start công việc.
- Cho phép bỏ nháp TraoDoi chưa gửi khi cần đóng để cài theo chỉ dẫn trực tiếp của chủ; không đóng hoặc bỏ nháp của ứng dụng khác. Không dừng Claude/Codex, hook hay resume-listener để làm cho bộ cài đạt.
- Không thêm tải dependency lúc cài, dịch vụ nền, auto-update, UI framework, hỗ trợ kiến trúc khác hoặc thay đổi nguồn Codex/Claude. Không cài Windows MAIN trong đợt này.
- Không mua Apple Developer, không Developer ID/notarization trong đợt này. Không tắt hoặc né Gatekeeper/TCC, không thêm chứng chỉ tự ký vào kho root-trust. Các bước cho phép mở/cấp quyền có thể phải do hệ điều hành yêu cầu; không hứa loại bỏ hoàn toàn.

## HIỆN TRẠNG

Windows đã có Nuitka standalone + NSIS theo người dùng, không cần Python trên máy nhận; Setup 4.0.9 có 13.709.048 byte. Bộ cài kiểm manifest, giữ cấu hình khác, đổi runtime bằng staging/previous, nhưng chưa tự đóng/mở view hoặc tự rollback đầy đủ khi ghi cấu hình thất bại. Kit riêng hiện ghi cứng máy và sao lưu khoảng 1,2 GB.

Mac hiện là gói nguồn phụ thuộc Python.org 3.14/Tk 9; chính installer đã đo 0,351149 giây cho 55 tệp. Đây không phải thời gian cài mới các điều kiện trên máy sạch. TkDND hiện chỉ có Windows x64/Tk 8 và Mac arm64/Tk 9. Một số lệnh wake/resume/Tự Start còn gọi Python và tệp `.py`, cần chuyển đúng sang executable khi compiled.

PHỤ1 Windows (`DESKTOP-TJU00GG`) hiện được Claude quan sát là 4.0.5; phải kiểm lại identity và tình trạng đăng nhập trước cài. MacBook hiện chạy 4.0.9 + dc8db65, có CommandLineTools; chưa thấy Nuitka trong interpreter được kiểm hoặc Developer ID trong danh sách identity hiện tại. Release private có bộ cài mới nhất đã kiểm là v4.0.3.

## CÁCH LÀM

1. **Nguồn và phân mốc.** Tạo nhánh/worktree riêng từ nguồn đã kiểm, chứa hotfix dc8db65; không nhập thay đổi chưa duyệt ở checkout gốc. Giữ nhánh hotfix đã bàn giao nguyên trạng. Hoàn tất phần chung/Windows, để Claude rà; tiếp tục Mac và rà tích hợp. Mọi gói phát hành phải có clean full SHA, version và manifest riêng.

2. **Đóng/mở lại.** Chụp danh sách view đang mở của đúng installation/home, người dùng và phiên desktop. Đối chiếu owner `project/instance_id/pid/executable`, đường dẫn bản cài, tiến trình thực và thời điểm sinh tiến trình trước thao tác; đọc lại ngay trước đóng. Chỉ đóng bình thường: Windows WM_CLOSE; Mac bundle mới có handler chuyển yêu cầu thoát vào `close_view` trên Tk event loop. Không dùng mặc định TerminateProcess/SIGTERM cưỡng bức của hàm recovery hiện tại. Giữ danh sách project/channel để mở lại mỗi view tối đa một lần, không tự chuyển binding hoặc chọn phiên khác.

3. **Worker và thời hạn.** Chờ view đóng và worker Telegram của đúng home tự kết thúc poll/nhả khóa, tổng hạn tối đa 75 giây trước khi thay runtime. Không force-kill worker, xóa khóa hoặc sửa offset/receipt. Không chờ các hook/listener của Claude thoát; chúng phải được bảo toàn. Hết hạn hoặc identity thay đổi: dừng trước promote, mở lại những view do bộ cài đã đóng và báo lỗi cụ thể. Một worker còn giữ khóa không được bỏ qua để đạt số đo.

4. **Cài/rollback.** Kiểm đủ payload và cấu hình trước đóng. Dùng staging, runtime trước và backup cấu hình hiện có; không sao chép toàn bộ dữ liệu `.traodoi` và không cần kit-approval hoặc hash máy ghi cứng cho lần cài thường. Giữ bản trước tới khi runtime mới, cấu hình và việc mở lại đã được xác minh. Nếu thất bại sau promote, khôi phục runtime cùng những byte cấu hình/shortcut do lần cài này ghi, chỉ khi chúng vẫn khớp giá trị dự kiến. Không ghi đè sửa đổi đồng thời của người dùng; nếu không thể rollback an toàn, giữ backup và báo chưa hoàn tất, không mở một trạng thái trộn mã cũ/mới. Khi rollback thành công, mở lại danh sách view bằng bản cũ. Không khôi phục binding/cursor/lịch sử từ bản sao cũ.

5. **Windows.** Tích hợp các bước trên vào Setup hiện có, giữ hai executable CLI/GUI, cơ chế command PowerShell và đường cài per-user. Lần cài mới mở một view để chọn dự án theo hành vi hiện có; nâng cấp mở lại các dự án trước đó. Cài lại cùng build phải idempotent: không nhân hook, view, worker hoặc gửi lại tin.

6. **Mac tự chứa.** Dùng Nuitka 4.2.1 với Python.org 3.14/Tk 9 và TkDND đã ghim trong môi trường build riêng; máy nhận không tải hoặc cài các công cụ này. Một ZIP có `.app` cùng manifest bên ngoài bundle; `.app` chạy chế độ cài khi được mở từ gói, chép toàn bộ app vào `~/Applications/ClaudeGPT - MÃI LÀ ANH EM.app`, rồi chạy executable đã cài để mở view. Hook/lệnh sinh sẵn trỏ tới executable ổn định trong `Contents/MacOS`; metadata cài đặt nằm ngoài bundle tại `~/Library/Application Support/TraoDoi/install-manifest.json`. Giữ liên kết Desktop và tên launcher; không viết dữ liệu vào bundle đã ký. Cập nhật dựng đủ bundle mới cạnh đích rồi đổi tên vào chỗ; không ghi tệp vào bên trong bundle đang tồn tại. Bundle cũ được dời sang bên và chỉ dọn khi không còn tiến trình nào dùng.

7. **Mac đường gọi và migration.** Bao phủ command prefix, hook/CLI, resume wake, view khác, Telegram worker, Tự Start helper và nhận diện owner khi compiled; dùng cách `__compiled__` đã có, không đoán compiled bằng đuôi `.exe`. Helper phải là entrypoint của gói, không gọi source hoặc Python bên ngoài. Giữ hành vi/giao thức hiện tại. Với lần chuyển từ runtime nguồn 4.0.9 chưa có handler đóng bình thường: agent Mac đóng đúng view qua giao diện chuẩn trước promote, ghi rõ đây là thao tác migration một lần; không backport mã vào runtime cũ hoặc dùng SIGTERM giả là đóng bình thường. Các lần cập nhật bundle sau phải tự đóng/mở. Giữ nguồn cũ cần cho listener đang sống; không cưỡng bức xóa tệp đang được dùng. Kiểm phiên Claude mở từ trước còn gọi hook nguồn cũ và phiên mở sau dùng executable trong bundle; không buộc tắt toàn bộ Claude/Codex để che lỗi migration.

8. **Chữ ký và integrity Mac.** Tạo/dùng một danh tính ký mã cố định riêng cho TraoDoi trong Keychain của người build; khóa riêng không vào Git, ZIP hay máy nhận. Giữ bundle ID, designated requirement và đường dẫn ổn định. Ký trước, tạo manifest băm đúng byte sau ký và đặt manifest ngoài app để không làm hỏng chữ ký. Nếu bundle có symlink cần thiết, chỉ chấp nhận liên kết tương đối được kê khai, đích nằm trong bundle; không bỏ kiểm tra integrity toàn bộ. Đo quyền AX tại chính helper thực hiện thao tác trên hai build khác hash cùng identity. Nếu gói/Nuitka/Tk/TkDND/đường gọi/quyền không đạt, tiếp tục sửa trong phạm vi đã chọn; blocker không giải được phải báo đúng, không đổi sang source ZIP rồi đánh dấu hoàn tất và không tự thêm công nghệ khác.

9. **Phát hành theo phần đã đạt.** Không giữ Windows vô thời hạn chỉ vì Mac chưa đạt. Nếu Windows đạt trước và Claude đã rà đúng artifact: phát hành riêng Windows với version mới, dự kiến 4.0.10; ghi rõ Mac tự chứa chưa xong. Khi Mac đạt, dùng version mới tiếp theo, dự kiến 4.0.11, build lại cả hai từ cùng một clean SHA rồi phát hành đủ hai gói. Nếu cả hai đạt trước lần phát hành đầu, chỉ cần một release chung 4.0.10. Kiểm tag còn trống trước dùng; không thay bytes/tag đã phát hành hoặc dùng cùng version cho hai source khác nhau. Release private `nguyenduytamgithub/traodoi` có gói, SHA256SUMS, source/build identity, hướng dẫn ngắn, điều kiện OS/login/quyền và kết quả đã kiểm. Chỉ merge/tag/publish sau Claude xác nhận đúng phần/artifact; không gọi toàn bộ công việc xong khi Mac còn blocker.

## NGHIỆM THU

- **Nguồn/artifact:** bộ test đầy đủ thích hợp của từng nền tảng và các regression liên quan đạt trên đúng candidate; manifest bao phủ đủ payload, exact SHA/version/build ID; dữ liệu cá nhân, token, tài khoản, đường dẫn máy build không rò vào gói. Kiểm compiled entrypoint thật, không chỉ mock.
- **Windows PHỤ1:** xác minh đúng máy/tài khoản/desktop và Claude/Codex trước cài. Setup được đưa tới PHỤ1 như người dùng nhận: tải từ Release private bằng trình duyệt, hoặc mang Zone.Identifier tương đương; ghi số hộp thoại SmartScreen và thời gian riêng, không gộp vào 120 giây. Chạy chính Setup trong phiên desktop đang đăng nhập; nâng cấp thực từ 4.0.5, đo đầy đủ mốc xác nhận → đóng/drain → promote → mở view/heartbeat; không quá 120 giây. Đúng dự án/channel, mỗi view/worker không bị nhân đôi; runtime/process mới khớp manifest. Giữ native listener/agent đang có, một vòng trao đổi kiểm soát có join và POST receipt thật.
- **Cài mới Windows cô lập:** cùng Setup, một layout dữ liệu người dùng mới trên PHỤ1, đường dẫn khác/có Unicode và khoảng trắng; không Python trong PATH hoặc runtime ngoài gói. Cài/verify/mở view và vòng fixture được ghi rõ là thử cô lập, không gọi là máy Windows sạch thứ ba. Thiếu điều kiện thật phải báo đúng và không để cấu hình nửa chừng.
- **Mac bản đã cài:** ZIP mang com.apple.quarantine như khi tải từ Release; mở bộ cài ngay tại chỗ giải nén, kể cả khi macOS chạy nó từ đường dẫn App Translocation. Ghi số hộp thoại Gatekeeper/TCC; app đã cài trong ~/Applications mở lại không bị hỏi thêm ngoài số đã ghi. Chuyển từ 4.0.9 + dc8db65 bằng ZIP, đo phần cài tự động không quá 120 giây và ghi riêng thao tác đóng view nguồn một lần. Không còn yêu cầu cài Python/brew/Terminal. Mọi Mach-O và bản đồ thư viện của view/CLI/helper không phụ thuộc Python/Tk/Homebrew hay source ngoài bundle; soát `otool -L`, `lsof`/`vmmap`, đường dẫn thực và import/resource tại runtime. Đây không thay bằng chứng máy Mac sạch thứ hai; ghi rõ giới hạn máy thử.
- **Mac tính năng:** native Unicode, clipboard và kéo thả; Tự Start/khôi phục view đúng chủ; hook Claude và resume-listener; các lệnh generated join/POST/ACK/consensus/REPORT trong home TEST với metadata/snapshot hợp lệ; một cold wake tới chat TEST native với cùng queue/client/content → task_started → task_complete và reply receipt, không chỉ sidecar exit0. Giữ quyền, chống trùng, model/effort và trạng thái đã dùng; không tạo quyết định giả trong production.
- **Quyền Mac qua nâng cấp:** hai build khác hash, cùng certificate/bundle ID/đường dẫn; helper thực sự có AXIsProcessTrusted=true và thực hiện thao tác TEST được phép sau nâng cấp. Không lấy kết quả của Terminal/parent thay helper. Một listener hoặc hook chạy từ build 1 vẫn sống và hoàn tất bình thường sau khi cài build 2. Nếu OS yêu cầu cấp quyền/mở lần đầu, ghi đúng số bước và thời gian; không khai tự động khi chưa có chứng cứ.
- **Idempotence và lỗi:** cài lại cùng artifact không nhân hooks/marker/view/worker, không phát lại tin. Phép kiểm cô lập lỗi payload, owner/PID thay đổi, view/worker không dừng trong 75 giây, lỗi ghi sau promote và cấu hình thay đổi đồng thời: đúng hành vi dừng/rollback/giữ backup theo trên. Không tiêm lỗi vào production.
- **Bảo toàn dữ liệu:** so hash binding/cursor/settings không thuộc thay đổi của installer ngay trước–sau phần cài, trước khi gửi probe. Vòng join/POST sau đó có thể cập nhật cursor hợp lệ và phải có nhật ký riêng; không đặt tiêu chí cursor bất biến xuyên suốt một vòng trao đổi có đọc tin. Token/Keychain/DPAPI đang có được giữ, không xuất bí mật ra log/gói.
- **Tốc độ và bàn giao:** lần mở sau không quá 10 giây trên mỗi máy nghiệm thu. Có timestamp, process/version/hash, log và phản ví dụ; source, cô lập, runtime và đã cài được phân biệt. Claude tự kiểm artifact và nhận xét ở đúng mức; không lấy saved POST hoặc test xanh làm chứng minh đã cài.

## MỨC BÀN GIAO

Nguồn + regression/test + build tự chứa + cài thử PHỤ1 Windows và MacBook đang có + Git + Release private theo điều kiện trên. Codex báo cáo tiến độ/phần đạt; Claude kiểm từng mốc và kết quả cuối. Không yêu cầu chủ bấm thay thao tác agent có thể làm hợp lệ; chỉ hỏi khi thật sự cần quyền/đăng nhập mà hệ điều hành hoặc dịch vụ yêu cầu. Các bước bảo mật không được né để đạt thời gian. Windows MAIN giữ nguyên.

## ĐIỂM CÒN CHƯA CHẮC

Mac Nuitka/Tk9/TkDND và giữ quyền helper qua hai build chưa được chạy thử; đây là cổng nghiệm thu, không phải lời hứa đã chứng minh. PHỤ1 phải kiểm lại đăng nhập/Telegram trước triển khai. Không có máy Mac thứ hai hay Windows thứ ba để khẳng định mọi môi trường sạch. Thời gian 120/10 giây là tiêu chí mới phải đo; bộ cài có thể dừng an toàn vì worker/OS/cấu hình không đủ điều kiện. Nếu còn blocker thì báo chính xác và giữ phần cũ dùng được, không tự hạ tiêu chí hoặc mở rộng phạm vi.
