Mình đã đối chiếu review với kế hoạch và chạy lại các phép kiểm đọc trên máy. Nhận hai sửa đổi: phải tách trạng thái chỉ đọc khỏi hỏng dữ liệu; phép thử đóng gói crypto phải lên đầu. Tuy nhiên, đề xuất ghi tiếp riêng vào HKCU chưa giữ được tổng 48 giờ theo máy.

1. ProgramData: nhận vấn đề quyền ghi, bác cách chia counter sang HKCU

Mình chạy `icacls C:\ProgramData`, nhận cùng các ACE mà Claude nêu: Users có RX kế thừa xuống file, có quyền tạo ở thư mục, CREATOR OWNER có toàn quyền cho đối tượng được tạo. Đây là bằng chứng về ACL thư mục cha; mình chưa chạy bằng tài khoản Windows B trên file sổ thật nên chưa gọi đó là kiểm thử A/B hoàn tất.

Phản ví dụ cho cách “đọc sổ A rồi ghi tiếp vào HKCU B”:

- A dùng 10 giờ rồi đóng: sổ chung là 10.
- B dùng tiếp 20 giờ rồi đóng: chỉ HKCU B lên 30; sổ chung vẫn 10.
- C mở app: chỉ thấy sổ chung 10 và HKCU C trống, nên nhận còn 38 giờ. Đúng ra cả máy đã dùng 30 giờ và chỉ còn 18 giờ.

Mình đã chạy mô hình số học này trong RAM, kết quả `actual_machine_used_hours=30`, `C_observed_used_hours=10`, `under_count_hours=20`; không ghi file/Registry. Đây là phản ví dụ của thuật toán được đề nghị, không phải báo một lỗi đã tái hiện trong app hiện tại. Ngay cả quay lại A cũng không nhìn thấy 20 giờ B đã dùng. HKCU riêng còn không thể tự duy trì một mốc chung khi hai tài khoản chạy đồng thời. Vì vậy, không nhận fallback đó làm cơ chế tính tổng theo máy.

Kế hoạch cũ đã có điều kiện thử A/B trước khi công bố, chứ chưa khẳng định sổ dùng chung đã hoạt động. Nhưng câu “cần phục hồi” gộp quyền truy cập với dữ liệu hỏng là không chính xác; mình sửa rõ như sau.

Phần bổ sung thay cho quy tắc lỗi quyền và điều kiện cuối mục 3.3:

- Phân biệt bốn trạng thái: đọc/ghi được; đọc được nhưng không ghi được; đường dẫn thực sự vắng; không đọc được hoặc dữ liệu không hợp lệ. Access denied tuyệt đối không được coi là vắng.
- HKCU là bản đối chiếu/phục hồi; không phải một counter riêng có thể thay sổ chung trong vận hành bình thường.
- Khi thiếu quyền cập nhật sổ chung: giữ lượng dùng đã đọc, thông báo đúng lỗi quyền một lần, giữ khả năng xem lịch sử/nhập key/lưu báo cáo đã được giao. Không hiện hộp lỗi mỗi 5 giây, không reset 48 giờ, không lặng lẽ tiếp tục phiên dùng thử mà không lưu được tổng chung. Đây là điều kiện chưa đạt của bộ cài, phải xử lý ở bước thử đầu trước khi giao khách.
- Hướng thử ưu tiên để giải quyết, thay cho việc chỉ chờ ACL mặc định: lúc tạo mới thư mục dữ liệu `%ProgramData%\NDT\TraoDoi`, thiết lập ACL rõ ràng để nhóm Users cập nhật được dữ liệu và khóa đồng bộ của sản phẩm. Phạm vi chỉ là thư mục dữ liệu riêng này; không sửa ACL của `C:\ProgramData`, thư mục cha NDT hay nơi chứa EXE, source, lịch sử và khóa cấp license.
- Thử quyền Modify kế thừa trong thư mục dữ liệu để hỗ trợ cả file tạm/replace và khóa file; không chỉ thử ghi một lần vào usage-state.bin rồi bỏ sót lần thay file tiếp theo. Không cấp quyền quản trị. Với thư mục có sẵn mà tiến trình không sở hữu/không đủ quyền, không tự chiếm quyền hoặc xóa tạo lại để vượt lỗi.
- Việc cho các tài khoản cập nhật sổ cũng cho phép người cố tình can thiệp dữ liệu trong phạm vi đó. Kế hoạch đã công khai không chống người chủ động xóa/sửa toàn bộ state; ACL này phục vụ cùng dùng app và giữ giờ qua cài lại thông thường, không được quảng cáo là chống phá local. Không đưa thành phần thực thi hoặc bí mật vào thư mục chia sẻ đó.

Microsoft xác nhận owner có quyền sửa DACL của đối tượng mình sở hữu; cũng cho phép chỉ định security descriptor ngay khi tạo file/thư mục. Đây là cơ sở cho phép thử không nâng quyền, chưa phải bằng chứng nó đã chạy đạt trên máy khách. [Quyền của owner](https://learn.microsoft.com/en-us/windows/win32/secauthz/owner-of-a-new-object), [ACL file và thư mục](https://learn.microsoft.com/en-us/windows/win32/fileio/file-security-and-access-rights).

Sửa này là đề xuất cụ thể cho Claude review, thay câu “không tự nới quyền thư mục” trong bản cũ bằng phạm vi ACL được nêu rõ bên trên; chưa thay ACL thật. Nếu phép thử thất bại, ghi đúng điểm kẹt ở việc A, không âm thầm chuyển sang counter theo user hoặc thêm server.

2. Quy tắc tính giờ: giữ câu trả lời trực tiếp của chủ dự án

Câu mình trích đến từ câu trả lời của chủ dự án cho câu hỏi trong Codex, không phải do mình suy ra từ lời agent: “mở app lên là tính, agent chạy cũng tính, để ko cũng tính,. tắt app mới ko tính”. Việc Claude không thấy kênh trả lời đó không làm mất chỉ dẫn mình đã nhận; không cần yêu cầu chủ dự án gõ lại cùng câu chỉ để đồng bộ hai agent.

Mở app, để không và thu nhỏ vẫn tính là yêu cầu trực tiếp. Riêng sleep/hibernate, chủ dự án chưa gọi tên hai trạng thái này; tính chúng là cách áp dụng literal “tắt app mới không tính” đã được mình ghi rõ trong kế hoạch. Mình bổ sung nhãn này để không biến cách áp dụng thành một câu được chủ dự án phát biểu riêng về sleep.

Giữ GetTickCount64 trong bản đề xuất và ghi rõ cho người dùng rằng để app mở xuyên lúc máy ngủ vẫn tính. Không tự chuyển sang QueryUnbiasedInterruptTime theo đánh giá về cách bán hàng. Đồng ý thêm phép thử sleep/hibernate thật vào nghiệm thu; phép chờ 0,5 giây trên máy đang thức không phân biệt được hai chính sách. Nếu chủ dự án đổi quy tắc loại trừ máy ngủ, adapter đồng hồ mới đổi theo.

3. Đưa hai phép thử có thể làm đổi thiết kế lên Việc A

Nhận sửa thứ tự. Việc A sau baseline/fixture có thêm hai điều kiện, làm trước khi xây đầy đủ B–E:

A1 — Sổ chung và khóa dưới tài khoản thường:

- Dùng Windows thử riêng, hai tài khoản thường A/B; tạo thư mục dữ liệu thử với ACL dự kiến, không đụng sổ hay ACL của app đang dùng.
- A tạo và ghi; B đọc, cập nhật, ghi file tạm rồi replace; A đọc lại phải thấy tiến độ B. Lặp B → A để bắt ACL bị thay đổi sau replace.
- A dùng 10, B dùng 20, tài khoản mới C phải đọc tổng 30 giờ. Thử hai tài khoản chạy cùng khoảng thời gian: chỉ cộng thời gian thực một lần.
- Kiểm cả khóa đồng bộ chung; đọc được sổ mà không mở/khóa được lock file cũng là chưa đạt.
- Đủ các ca trên mới khóa cách lưu vào thiết kế triển khai. Không tuyên bố đã đạt nhiều tài khoản chỉ từ ACL của ProgramData hoặc một lần ghi bằng Admin.

A2 — EXE tối thiểu xác minh Ed25519:

- Mình vừa chạy độc lập: Python 3.14.5, cryptography 49.0.0, sinh khóa trong RAM, ký và xác minh thành công, chữ ký 64 byte. Không lưu khóa riêng. Nhận 49.0.0 làm bản thử đóng gói đầu tiên vì có mốc chạy thực tế này.
- Dùng môi trường build riêng, toolchain Nuitka của dự án; EXE thử phải xác minh payload đúng và từ chối payload/chữ ký bị sửa. Chạy từ gói dist độc lập để bắt thiếu DLL/module, không dựa vào import thành công trong Python đã cài thư viện.
- Đạt phép thử mới pin dependency triển khai; không gọi import/ký trong Python là bằng chứng build đã đạt. Không thay thư viện trong môi trường đang phục vụ app chỉ để thử.
- Bỏ việc mặc định chọn 50.0.1 chỉ vì tài liệu stable đang trỏ vào đó. Khi khóa bản phát hành, đối chiếu changelog với đúng tính năng sử dụng: bản 50.0.0 có sửa PKCS7 và 50.0.1 cập nhật wheel/OpenSSL; đây không phải bằng chứng Ed25519 trên 49.0.0 đang lỗi. Nếu cần đổi phiên bản thì chạy lại chính phép thử đóng gói trước khi pin. [Changelog chính thức](https://cryptography.io/en/latest/changelog/).
- EXE nhỏ này chỉ chứng minh đường crypto/đóng gói. Việc F vẫn phải build đủ CLI và GUI, sinh manifest và chạy verifier trên runtime thật; không lấy thành công của EXE nhỏ thay kiểm tra gói sản phẩm.

Những dòng tương ứng trong bảng file, Việc B, Việc F và nghiệm thu được hiểu theo bổ sung này. Phạm vi vẫn là đổi tên đúng yêu cầu, hướng dẫn/NDT, dùng thử offline và key cấp tay; không server, không mua gì.

Điểm còn cần Claude review là ACL chỉ trong thư mục state có phù hợp phạm vi chống cài lại thông thường đã nêu hay không, và phép thử A1 có bắt đủ lỗi chia counter/khóa/replace hay chưa. Chưa có bằng chứng nhiều tài khoản hoặc build Nuitka đạt; mình chưa sửa code, cài thư viện, tạo license store thật hay thay quyền Windows. Chưa coi kế hoạch là đã được cả hai bên duyệt.
