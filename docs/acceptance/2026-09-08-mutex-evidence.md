# Bằng chứng lifetime mutex xuyên tài khoản

Máy chính chạy gói probe độc lập, không cần Python cài sẵn. Hai tài khoản Windows
thường mới, SID khác nhau, chạy bằng scheduled task mức Limited. Cả hai ở Session 0;
phép thử này không được trình bày thành bằng chứng chạy khác session tương tác.

ZIP SHA-256: `cd4ff536cead7b69d8a99acc026bda4d33ff588e9a4abe9e6166640278f504ef`.
EXE SHA-256: `975db9876f2e9d27595a1d213f66f5fcf051f50c49744a6ac27d958eac7ecd4c`.
Receipt acceptance SHA-256:
`9ddadedb42fe76b1ba932e512ce72a3219d479174f3feb725a49ee671de0b1df`.

| Trường hợp | Quan sát từ tài khoản còn lại | Kết quả sau đó |
| --- | --- | --- |
| Chủ mutex đóng bình thường | Giữ 3.177 ms, 32 lần quan sát | UNOWNED |
| Chủ mutex crash | Giữ 3.021 ms, 30 lần quan sát | WAIT_ABANDONED |
| Thread chủ kết thúc, process vẫn còn | Giữ 3.059 ms, 31 lần quan sát | WAIT_ABANDONED; xác minh cùng process bằng handle và start time |

Sau khi đóng hết handle, cả ba trường hợp trả OBJECT_MISSING. Mutex nằm trong
namespace Global với nonce riêng; quyền tối thiểu cho Users chỉ đặt khi tạo đúng
mutex mới. Không mở rộng ACL của app, thư mục cha hoặc dự án khác.

Receipt ghi `success=true`, `cleanup_ok=true`, `failure=null`. Chín process thử,
scheduled task, hai tài khoản và quyền batch tạm đều đã dọn. Hai hồ sơ Windows còn
được hệ điều hành nạp nên được hoãn dọn: `profiles_deferred=true`; runner kết thúc
code 3, SSH hiển thị code 1. Không coi exit của vận chuyển là thành công 0 hoặc
khẳng định đã dọn hết hồ sơ. Bằng chứng chi tiết riêng ở
`.local-test/mutex/main-evidence/`, không đưa dữ liệu máy vào gói phát hành.

Adapter sản phẩm dùng cùng mô hình mutex và có 22 test, gồm native mutex fixture,
crash process thật và thread chủ kết thúc. Probe có 21 test. Hai phần đã qua review
spec và chất lượng độc lập. Đây là bằng chứng thành phần; nghiệm thu bản app đóng
gói vẫn thuộc bước F.
