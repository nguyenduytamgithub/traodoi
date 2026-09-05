# TraoDoi Windows EXE — thiết kế đã khóa

Ngày: 2026-09-05  
Trạng thái: chủ dự án đã chốt hướng Nuitka standalone + NSIS và đã cấp quyền trực tiếp để tiếp tục  
Baseline: `af1ab35093d43263620df430a61507619c0d8a9c`  
SHA-256 baseline `traodoi.py`: `98C6028DDE534446695FC4EFCFC174677D3D16B2FE43D0C53A25558CB644438D`

## 1. Mục tiêu

Tạo một file `TraoDoi-Setup.exe` cho Windows 10/11 x64 Intel/AMD. Người nhận chạy
file này để cài TraoDoi theo user hiện tại mà không cần Python, Git, `pip`, quyền
Administrator hoặc mạng lúc cài.

Runtime sau cài nằm dưới `%LOCALAPPDATA%\TraoDoi\app`; dữ liệu hội thoại tiếp tục
nằm dưới `%USERPROFILE%\.traodoi`. Setup và runtime không chứa source `.py`, `.pyc`,
dữ liệu cá nhân, project Salework, secret hoặc lịch sử TraoDoi.

## 2. Ngoài phạm vi

- Không sửa hành vi nghiệp vụ trong `traodoi.py`.
- Không dùng PyInstaller, onefile runtime, MSI hoặc backend đóng gói khác.
- Không tự cập nhật qua mạng, tài khoản, cloud, license server hoặc telemetry.
- Không hỗ trợ Win7, Windows 32-bit hoặc ARM trong bản đầu.
- Không hứa chống dịch ngược tuyệt đối hoặc che tuyệt đối chuỗi hằng.
- Không thêm nút ủy quyền sửa code; việc đó để v1.1.
- Không thêm uninstall tự động nếu chưa có một thiết kế riêng được duyệt.
- Không thay đổi dòng phát hành ZIP/source đang dùng nội bộ.

## 3. Kiến trúc phát hành

Hai dòng phát hành tồn tại độc lập:

1. ZIP/source hiện tại tiếp tục phục vụ máy nội bộ và chẩn đoán nhanh.
2. Bản ngoài là một Setup NSIS chứa runtime Nuitka standalone.

Một Windows account chỉ có một active installation tại
`%LOCALAPPDATA%\TraoDoi\app`. Cài EXE sau bản Python sẽ thay integration Python bằng
integration EXE; hai kiểu hook không được cùng tồn tại.

Runtime dùng một entrypoint build-only `traodoi_exe.py`:

- lệnh TraoDoi bình thường chuyển nguyên `argv` tới `traodoi.main()`;
- entrypoint kết thúc bằng `raise SystemExit(...)` để giữ đúng exit code;
- các lệnh nội bộ kiểm manifest và integration được xử lý ngoài `traodoi.py`;
- `traodoi.py` không được sửa một dòng. Nếu Nuitka chỉ chạy được sau khi sửa file
  này thì dừng và báo chủ dự án.

Build dùng Nuitka `standalone`, plugin `tk-inter` và
`--windows-console-mode=attach`. `attach` chỉ là cấu hình cần thử; không được suy ra
CLI chắc chắn giữ output hoặc GUI chắc chắn không nháy console nếu chưa đo thật.

## 4. Thành phần mã nguồn

- `traodoi_exe.py`: entrypoint build-only, dispatch lệnh nội bộ và bảo toàn exit code.
- `install.py`: giữ installer source hiện tại; các primitive nhận diện hook, merge
  cấu hình, backup, compare-before-write và shortcut được parameter hóa đủ để dùng
  cho command Python hoặc command EXE mà không nhân đôi logic sở hữu.
- `build_exe.py`: build orchestration, allowlist, manifest, compilation report,
  privacy/source scan và lời gọi Nuitka/NSIS. File này không đi vào runtime.
- `TraoDoi.nsi`: lớp Setup theo user, staging/swap và lời gọi integration. Script
  không tự sửa JSON/Markdown của Claude/Codex.
- `test_traodoi_exe.py`: kiểm thử riêng cho wrapper, integration, manifest, build
  contract và các trạng thái update.
- `README-EXE.md`: hướng dẫn build/support và lệnh chẩn đoán read-only; người nhận
  cuối vẫn chỉ cần file Setup.

Không tạo module runtime khác nếu bốn thành phần trên đã đủ. Mọi helper có thể dùng
chung phải nằm ở ranh giới rõ và được test trực tiếp.

## 5. Cài đặt, cập nhật và phục hồi

Setup chạy theo user hiện tại, không nâng quyền:

1. NSIS giải payload vào thư mục tạm riêng của chính Setup.
2. Chạy `TraoDoi.exe` từ thư mục tạm để kiểm manifest; helper này không nằm trong
   bất kỳ thư mục installed nào sắp bị rename.
3. Helper copy payload đã xác minh vào `%LOCALAPPDATA%\TraoDoi\app.installing`.
4. Kiểm trạng thái `app`, `app.installing`, `app.previous` và build ID hiện có.
5. Đổi `app` thành `app.previous`, rồi promote `app.installing` thành `app`.
6. Nếu promote thất bại, phục hồi `app.previous` khi có thể và báo đúng bước lỗi.
7. Helper tạm tiếp tục integration cho đường dẫn runtime mới sau khi swap hoàn tất.
8. Integration đọc/parse toàn bộ Claude settings và Codex AGENTS trước mutation,
   backup các file sắp chạm, rồi merge nguyên tử có compare-before-write.
9. Chỉ sau integration thành công mới tạo shortcut trỏ `TraoDoi.exe`.
10. Xóa `app.previous` theo best-effort. File EXE cũ bị tiến trình hook giữ không
   được biến một lượt cài thành công thành thất bại.

Một setup chạy lại cùng build phải có thể hoàn tất integration/shortcut mà không
nhân hook/marker dù `app.previous` còn bị khóa. Khi một build mới cần vị trí rollback
nhưng `app.previous` cũ chưa dọn được, setup dừng trước mutation và hướng dẫn đóng
các phiên Claude đang mở.

Không hứa hook cũ tiếp tục hoạt động sau khi thư mục bị rename. Sau install/update,
thông báo rõ các phiên Claude đang mở có thể mất kết nối và phải mở phiên mới.

## 6. Integration sở hữu

Claude settings:

- nhận diện cả dạng Python (`python.exe`, `traodoi.py`, `hook`) và dạng EXE
  (`TraoDoi.exe`, `hook`);
- xóa/thay đúng hook TraoDoi, giữ mọi hook và trường khác;
- sau cài có đúng một hook `SessionStart` và một hook `Stop`;
- hook mới dùng `TraoDoi.exe --home <home> hook`.

Codex AGENTS:

- tiếp tục sở hữu đúng cặp marker `TRAODOI_CONNECT_START/END`;
- thay toàn bộ block do TraoDoi quản lý bằng command `TraoDoi.exe`;
- giữ nguyên nội dung ngoài marker;
- giữ đầy đủ contract `join`/`post`/`TRAODOI_POST_SAVED` và quy tắc nội dung kênh
  không cấp quyền thao tác máy.

Mọi cấu hình sai schema/encoding hoặc thay đổi sau preflight đều làm integration
dừng mà không ghi đè. Backup chỉ phục vụ kiểm tra/phục hồi có chủ đích, không được
rollback mù lên thay đổi mới của người dùng.

## 7. Manifest và nguồn phát hành

Manifest EXE khác manifest ba file Python. Nó chứa build ID, phiên bản, kiến trúc,
Nuitka version và SHA-256 của toàn bộ file runtime standalone theo đường dẫn tương
đối chuẩn hóa.

Các quy tắc bắt buộc:

- file manifest thiếu, file runtime thiếu/thừa hoặc hash sai đều bị từ chối;
- runtime và Setup không chứa `.py` hoặc `.pyc`;
- build chỉ lấy file từ allowlist; không package nguyên thư mục làm việc;
- compilation report được giữ làm bằng chứng build nhưng không đưa cho người dùng;
- artifact cuối là `dist/exe/TraoDoi-Setup.exe` và SHA-256 riêng.

## 8. TDD và cổng dựng thử

Trước production code, test phải đỏ đúng lý do rồi mới implement tối thiểu.

Các nhóm test bắt buộc:

1. Entrypoint chuyển tiếp argv và giữ exit code `0`, `1`, `2`.
2. Hook nhận stdin JSON, giữ stdout/stderr và exit code khi compile.
3. Python hook được thay bằng đúng một EXE hook; hook khác không đổi.
4. Marker Codex idempotent và command không trỏ source/Python.
5. Manifest chấp nhận runtime đúng, từ chối thiếu/thừa/sai hash và source code.
6. Fresh install, same-build rerun, Python-to-EXE, newer build, locked previous,
   integration failure và đường dẫn Unicode/khoảng trắng.
7. Build script từ chối artifact có PII, source hoặc file ngoài allowlist.

Cổng prototype chạy trước khi viết/đóng gói Setup hoàn chỉnh:

- Nuitka standalone tạo được `TraoDoi.exe` cùng Tcl/Tk;
- `--help` và một đường hook thật giữ output/exit code;
- GUI mở được, không có console đen gây khó chịu khi quan sát trực tiếp;
- runtime chạy sau khi bỏ toàn bộ source khỏi thư mục thử;
- tiến trình hook chờ được chạy, thư mục standalone bị rename, sau đó hook được
  đánh thức để đo hành vi thật;
- Microsoft Defender quét toàn runtime không phát hiện malware.

Một cổng không đạt thì dừng và báo bằng chứng. Không tự sửa `traodoi.py`, không đổi
backend và không làm nhẹ tiêu chí. Kết quả rename quyết định cảnh báo/yêu cầu đóng
phiên thực tế; không suy từ CPython sang Nuitka.

Defender malware scan và SmartScreen reputation là hai việc khác nhau. Bản đầu chưa
có chứng thư ký mã nên không được hứa máy lạ sẽ không hiện cảnh báo danh tiếng.

## 9. Nghiệm thu cuối

Sau automated tests và prototype gate:

- build Setup bằng NSIS và giữ log/compiler report;
- cài mới trên một Windows user/máy không có Python;
- cài đè từ bản Python hiện tại và xác nhận không nhân hook/marker;
- mở GUI từ shortcut, gửi/nhận bằng Claude và Codex;
- cập nhật khi có hook cũ đang chờ, kiểm cảnh báo mở lại Claude;
- chạy Setup lại cùng build và một build mới;
- làm hỏng có chủ đích một runtime file để lệnh chẩn đoán phát hiện;
- quét Defender artifact cuối và runtime installed;
- xác nhận `%USERPROFILE%\.traodoi` không bị xóa/thay nội dung.

Claude review working tree chưa commit sau khi Codex tự kiểm đủ. Codex giữ quyền sửa;
Claude chỉ review. Không commit implementation trước khi hết blocker review.

## 10. Ngân sách và cổng dừng

Chưa đặt trần dòng cho Gói EXE trước phép đo prototype. Sau TDD wrapper + manifest +
integration tối thiểu, Codex báo số dòng theo từng subsystem và đề xuất hard cap.
Không minify, gộp statement hoặc bỏ validation/comment để lách trần.

Mọi tuyên bố đạt phải kèm lệnh, mã thoát và artifact/hash tương ứng. Quan sát từ
một sandbox hoặc một process không được suy thành trạng thái host nếu chưa có phép
đối chiếu độc lập.
