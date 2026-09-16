# Phát hành TraoDoi

## Quyền truy cập — yêu cầu hiện hành ngày 16/09/2026

- Mã nguồn `nguyenduytamgithub/traodoi`, bao gồm cả hai nhánh, luôn **private**.
- Bộ cài CHÍNH THỨC `1.x.x` trong `nguyenduytamgithub/traodoi-download` luôn **private**; chỉ chủ dự án hoặc người được cấp quyền mới tải được.
- Kho DEMO Releases cũ `nguyenduytamgithub/traodoi-demo-download` cũng **private**, giữ nguyên lịch sử và tài liệu nội bộ.
- Kho duy nhất được **public** là `nguyenduytamgithub/claudegpt-demo-exe`, chỉ chứa đúng `TraoDoi-Demo-Setup.exe` của kênh `0.x.x`. Không đưa README, tài liệu, metadata, checksum, mã nguồn, workflow hoặc file khác vào kho này; không tạo GitHub Release để tránh các mục Source code tự sinh.
- Quy định này thay thế mô tả công khai kênh 1.x trong kế hoạch và biên nhận lịch sử. Không tự đổi visibility để làm link tải hoạt động.

Trước và sau mỗi lần phát hành, kiểm tra `gh repo view <repo> --json visibility` cho cả bốn kho theo đúng bảng quyền trên. Kho public phải có đúng một đường dẫn EXE và không có Releases; nếu sai thì dừng phát hành. Kiểm tra không đăng nhập: mã nguồn, kênh 1.x và kho DEMO cũ phải trả 404; tải EXE mới về phải khớp SHA-256 của bản đã nghiệm thu. Checksum và biên nhận giữ private. Link gửi người dùng duy nhất: `https://github.com/nguyenduytamgithub/claudegpt-demo-exe/raw/refs/heads/codex/downloads/TraoDoi-Demo-Setup.exe`. Không gửi link repository hay trang Releases thay cho EXE.

## Danh tính phiên bản

Sửa `VERSION`, `RELEASE_DATE`, `RELEASE_NOTES` trong `traodoi_version.py`, rồi cập nhật `CHANGELOG.md` và dòng phiên bản nguồn trong README. Không đặt số độc lập ở giao diện, NSIS hoặc build script. Từ 16/09/2026, số đầu biểu thị kênh: `0.x.x` là DEMO và `1.x.x` là CHÍNH THỨC. Hai số sau tăng theo các đợt tính năng/bản vá trong từng kênh; không viết thêm số 0 đệm ở đầu thành phần. Cặp đầu tiên `0.0.3` / `1.0.3` có cùng tính năng; các đợt góp ý demo sau đó có thể phát triển riêng.

Một phiên bản đã phát hành phải giữ nguyên cả EXE và metadata. Nếu biên dịch lại sinh bytes khác, tăng số phiên bản trước khi phát hành. Đổi tên file không thay đổi phiên bản đã nhúng trong chương trình.

## Hai kênh riêng

| | DEMO | CHÍNH THỨC |
|---|---|---|
| Phiên bản | `0.x.x`, bắt đầu `0.0.3` | `1.x.x`, hiện tại `1.0.3` |
| Nhánh nguồn private | `codex/traodoi-demo` | `codex/traodoi-thin-v1` |
| Kho tải | `nguyenduytamgithub/claudegpt-demo-exe` — **public, chỉ EXE** | `nguyenduytamgithub/traodoi-download` — **private** |
| File gửi người dùng | `TraoDoi-Demo-Setup.exe` | `TraoDoi-Setup.exe` |
| Thư mục phát hành trên máy | `D:\TraoDoi-PhatHanh\demo` | `D:\TraoDoi-PhatHanh` |

Kênh chính thức giữ Releases private. DEMO dùng link raw EXE cố định ở trên, không dùng Releases public. Publisher từ chối ghi kênh khác vào thư mục đã có current. Demo public Setup là bản sao cùng hash của Setup đã nghiệm thu. Nội bộ mỗi root vẫn lưu `current/TraoDoi-Setup.exe`, `versions/<version>/TraoDoi-Setup.exe` và checksum; cập nhật EXE public bằng commit thường, không force-push, không thay bytes của bản cũ đã phát hành.

Từ DEMO 0.0.4, mỗi phiên bản có 48 giờ mở app khi máy thức; edition lấy từ VERSION biên dịch, không lấy build ID. Cài lại cùng VERSION giữ hạn. Hai kênh giữ chung đường dẫn ứng dụng/dữ liệu và shortcut để nâng DEMO lên CHÍNH THỨC mà giữ lịch sử. Mỗi tài khoản Windows chỉ dùng một kênh đã cài; không cài song song hai bridge. Bộ cài CHÍNH THỨC có thể nâng DEMO lên `1.0.3`; bộ cài DEMO không được hạ ngược `1.x.x` xuống `0.x.x`. Không đổi VERSION trên nhánh chính thức để phát hành demo, và không merge toàn bộ nhánh demo vào chính thức: chỉ chuyển các thay đổi tính năng đã duyệt, giữ danh tính kênh đích và loại toàn bộ đường gọi trial khỏi chính thức.

## Build và kiểm tra

Dùng Python 3.14, Nuitka 4.2.1, Zig 0.16.0 và NSIS 3.12. Đưa `zig.exe` vào PATH của tiến trình build, và Dependency Walker vào cache Nuitka riêng. Không cần thay Python hoặc PATH toàn máy.

Mỗi lần build cất runtime trước đó trong `build/exe/previous-runtime-*` (và thư mục GUI tương ứng), rồi tạo runtime hiện tại ở đường dẫn cố định. Đây là đầu ra kỹ thuật được Git bỏ qua, không phải các bộ cài để người dùng lựa chọn trên Desktop.

```powershell
python -B -m unittest discover -p 'test_*.py'
python -B build_exe.py --makensis 'C:\Tools\NSIS\Bin\makensis.exe'
```

Build tạo `build/exe/TraoDoi.dist`, hai báo cáo biên dịch, `dist/exe/TraoDoi-Setup.exe` và `TraoDoi-Setup.build.json`. Biên nhận nối SHA-256 của Setup với mã build, phiên bản, manifest runtime và báo cáo biên dịch CLI; không được trộn biên nhận hoặc báo cáo của lần build khác.

Kiểm tra Setup trong hồ sơ riêng bằng USERPROFILE, LOCALAPPDATA, TRAODOI_HOME và TRAODOI_DESKTOP. Các biến này KHÔNG cách ly trial production (Known Folder/HKCU). Chỉ chạy GUI trial production trên VM Windows có snapshot hoặc máy thử được chỉ định. Cần có cài mới, nâng cấp, cài lại, từ chối hạ bản mà giữ nguyên dữ liệu, xác nhận/hủy cài và khóa shortcut tạm thời. Kiểm tra version resource của cả hai launcher và Setup, cùng số phiên bản nhìn thấy trên GUI. Không dùng lịch sử hoặc phiên agent thật làm fixture.

Ma trận trial gồm hết hạn/cài lại/cấp bản mới, nhiều GUI, sleep/hibernate/reboot, lỗi hai nơi lưu và report đang làm. Không thay kiểm thử native bằng unit test clock giả. Chỉ helper kiểm thử ngoài runtime được chuẩn bị sổ sát hạn trong VM; EXE không có cờ reset/bypass. Giữ candidate riêng đến khi nghiệm thu và chính sách tải công khai được duyệt. Source private; không tự chuyển quyền repository hoặc ghi đè current.

## Công bố bộ cài hiện hành

Chỉ chạy sau khi gói đã qua kiểm tra:

```powershell
python -B release_exe.py --setup 'dist\exe\TraoDoi-Setup.exe' --runtime 'build\exe\TraoDoi.dist' --report 'build\exe\compilation-report.xml' --root 'D:\TraoDoi-PhatHanh\demo'
```

Thư mục kết quả:

```text
TraoDoi-PhatHanh/demo/
  current/TraoDoi-Setup.exe
  current/release.json
  versions/0.0.3/TraoDoi-Setup.exe
  versions/0.0.3/release.json
  legacy/                         # bộ cài lịch sử đã đối chiếu hash
```

Shortcut Desktop **Cài đặt TraoDoi** trỏ cố định tới `current/TraoDoi-Setup.exe`; không cần tạo thêm shortcut hoặc tên file `Fix2`, `final` cho mỗi lần phát hành. Shortcut **ClaudeGPT - MÃI LÀ ANH EM** mở ứng dụng đã cài. Shortcut TraoDoi cũ chỉ được cất sau khi xác minh đúng ứng dụng/home và có backup; shortcut tùy chỉnh được giữ lại. Chỉ cất các EXE cũ đã xác định vào legacy; không quét hoặc di chuyển tự động bộ cài ở nơi khác.

Công cụ kiểm tra hash bản cũ, tạo bản lưu bất biến, chuẩn bị thư mục mới và chuyển current. Khi việc chuyển lỗi, nó cố phục hồi current trước và giữ phần chưa xử lý để kiểm tra. Nếu còn `.publish.lock` hoặc `.current.previous` sau sự cố, xác minh không còn tiến trình phát hành, đối chiếu `release.json` và kho `versions` trước khi phục hồi; không xóa mù các thư mục đó.

Setup từ 1.0.1 chặn hạ bản dựa trên runtime hiện tại đã xác minh. Một EXE cũ được phát hành trước cơ chế này không thể được vá chỉ bằng cài bản mới, nên bộ cài legacy không nằm ở chỗ người dùng thường bấm. Công cụ này không tải cập nhật tự động qua mạng.

## Git và nghiệm thu

Tên hiển thị lấy từ `traodoi_brand.py`; không đổi tên file, manifest product hoặc đường dẫn kỹ thuật TraoDoi. Tài liệu khách hàng chỉ gồm `CAI-DAT.md`, `HUONG-DAN.md`, `THIRD-PARTY-NOTICES.txt`; kiểm tra mã build mới bao gồm các file này. Giới thiệu/Hướng dẫn độc lập với runtime kết nối và không nhập mô-đun dùng thử.

Nhánh DEMO chỉ công khai file `TraoDoi-Demo-Setup.exe` trong kho `nguyenduytamgithub/claudegpt-demo-exe`. Mã nguồn, README/tài liệu khách hàng, báo cáo build, checksum, metadata và dữ liệu người dùng không được đưa vào kho public. Tải EXE từ link raw cố định sau khi push và so SHA-256 với gói đã nghiệm thu.

Kho `traodoi-demo-download` giữ Releases lịch sử ở chế độ private. Không bật lại public và không tạo Release trong kho EXE public; GitHub Releases luôn thêm liên kết archive mà chủ dự án không muốn hiển thị. Mỗi bản mới chỉ cập nhật EXE DEMO ở link cố định, không trộn bản 1.x vào đó.

Commit nguồn, test và tài liệu trên nhánh làm việc; push bình thường, không force. `build/`, `dist/`, archive máy và dữ liệu hội thoại không được thêm vào Git. Kiểm tra SHA remote bằng với HEAD sau push. Bàn giao một đường dẫn bộ cài và ghi rõ trạng thái kiểm tra; cài đặt thành công không thay cho lượt đối đáp thật của Claude/Codex.
