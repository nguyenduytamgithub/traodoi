# ClaudeGPT - MÃI LÀ ANH EM cho macOS (4.0.9)

Bản 4.0.9 dùng chung nguồn với máy chính Windows (CHỐT #360, trên nền 4.0.8 của CHỐT #327). Bản này
tra cứu thao tác Trợ năng trước lần kiểm cuối rồi mới bấm, và rút gọn lịch sử in ra khi một phiên mới
kết nối (xem CHANGELOG.md). Tự Start trên Mac
xác định app đang ở trước bằng LaunchServices cộng Trợ năng của chính app đó và tạm bật
chế độ Trợ năng web của Claude (AXManualAccessibility) cho đúng một lần bấm rồi trả
lại, nên bấm được trên macOS 26; launcher chạy view arm64 trên Apple Silicon để kéo thả hoạt
động. Ô **Bấm ngay** (mặc định bật) cho phép bấm Start lời mời rà độc lập cả khi bạn
đang dùng máy, với cùng rủi ro phím gõ như mô tả trong docs/HUONG-DAN.md. Mac dùng thẻ Claude Desktop native. Phiên Claude chính phải ở thư mục dự án
gốc, This computer, tắt Worktree. Phiên chính đang nằm trong Worktree cần được
thay bằng phiên tại thư mục gốc trước khi mở phiên con cho cùng dự án.

Việc mới và rà độc lập có ô **Tự Start**, mặc định bật. Quyền chỉ áp dụng cho
yêu cầu đã xác nhận: khi máy rảnh ít nhất 120 giây (hoặc, với lời mời rà có ô Bấm
ngay, sau tối đa 20 giây chờ yên tay), TraoDoi có thể mở đúng chat, bấm đúng một
Start rồi trả lại màn hình nếu bạn chưa thao tác lại. Trợ năng phải được cấp
cho Python đang chạy TraoDoi; quyền của Claude không thay thế quyền này.
Giao diện lạ, khóa màn hình, lời nhắc bảo mật, thẻ trùng hoặc kết quả chưa rõ
đều dừng; không tự gõ, Send hay thử lại một intent đã tạo.

Phiên con phải có nguồn native, SID/cwd, bootstrap và READY khớp trước khi đổi
kết nối. Hết quota Claude vẫn chặn phiên chạy. Không coi trạng thái đã gửi hoặc
test cô lập là bằng chứng phiên đã đọc, trả lời hay sẵn sàng.

Mở lại đúng phiên Claude đã nối, khi quyền dự án đang bật, có thể tạo một worker
có thời hạn nghe tin qua inbox riêng của phiên. Worker thoát khi backend đóng,
quyền/binding đổi hoặc Stop tiếp quản. Inbox thiếu hay bị native inbound policy
chặn thì không có bảo đảm đánh thức; không tự đổi chính sách hoặc nâng quyền.

Tải gói Mac từ Release private `nguyenduytamgithub/traodoi` bằng trình duyệt
hoặc `gh` đã đăng nhập có quyền repo; không cần tạo token mới. Kiểm SHA256 theo
SHA256SUMS của cùng Release rồi giải nén và chạy INSTALL-MAC.command. Pull nguồn
không cập nhật runtime đã cài. Không reset/pull đè checkout hoặc dữ liệu cũ.

Gói ứng viên được tạo bằng `python build_mac.py --repo <checkout-sạch>
--commit <SHA-đầy-đủ> --version 4.0.9 --output <thư-mục-mới>`. Gói chứa build-manifest.json với
version/source_sha/platform/architecture/build_id và hash mọi tệp, gồm toàn bộ
TkDND đã ghim. Bộ cài xác minh gói trước khi ghi cấu hình, giữ định danh này trong
`~/Library/Application Support/TraoDoi/app/install-manifest.json`. Đối chiếu
version/source_sha/build_id và các hash với biên nhận nghiệm thu của chính gói
đã cài. Cài trực tiếp từ nguồn phát triển không có build-manifest.json vẫn được
hỗ trợ, nhưng không thay bằng chứng cài đúng gói release.

Lịch sử trước 3.2.8: nguồn Windows được nhập vào `upstream/windows`, rồi merge sang `macos/3.x`.
Bản 2.2.6 lấy từ snapshot build `official-2.2.6-notice-codex-20261021` (commit
`74813e3`). Commit Mac `e2785e8` đã được hợp nhất trở lại nguồn chung cho 3.2.8.
Repository là private: tải Release bằng trình duyệt đã đăng nhập tài khoản có quyền
hoặc `gh` đã đăng nhập; không cần tạo token mới nếu đã có quyền. Kiểm SHA256 của
gói tải về theo tệp hashes của Release trước khi cài, không chép bí mật vào lệnh/tài liệu.

Khi bảo trì wake/Codex, đọc [hồ sơ lỗi cuộn và quy tắc chống tái phạm](docs/diagnostics/2026-10-21-codex-wake-scroll.md).
Tin đánh thức phải ngắn; hướng dẫn đầy đủ nằm trong tệp cục bộ, không nhúng lại
toàn bộ vào nội dung hiển thị của Codex.

## Yêu cầu

- Mac Apple Silicon. Đã kiểm trên macOS 26.6.2, M1.
- Python bản python.org 3.14 có Tk 9 tại
  `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`.
  Python 3.9 của hệ thống và Python Homebrew (thiếu `_tkinter`) không dùng được.
- Claude.app (Claude Code) và ChatGPT.app (Codex) đã cài và đăng nhập. Codex CLI
  được tìm thấy trong `ChatGPT.app/Contents/Resources/codex-cli/bin/codex`. TraoDoi 4.0.4
  không dùng `queue --resume`. Nếu chat Codex chưa được nạp, mở đúng chat trước khi nhận tin.

## Cài và cập nhật

Cài từ gói ZIP (Mac Apple Silicon), một lệnh sau khi kiểm SHA256:

```sh
shasum -a 256 TraoDoi-4.0.9-macOS-arm64-<sha7>.zip   # phải khớp SHA256 được bàn giao
ditto -x -k TraoDoi-4.0.9-macOS-arm64-<sha7>.zip ~/Downloads/TraoDoi-4.0.9 && ~/Downloads/TraoDoi-4.0.9/TraoDoi-4.0.9-macOS-arm64/INSTALL-MAC.command
```

Hoặc chạy trong thư mục nguồn: `./INSTALL-MAC.command`.

Lỗi điều kiện thường gặp (bộ cài dừng, không ghi gì và in cách sửa):

- `Python ... thiếu Tk hoặc thấp hơn 3.11` hoặc không chạy được Python: cài Python 3.14 bản python.org.
- `Không tìm thấy Codex CLI (ChatGPT.app)`: cài hoặc mở ChatGPT/Codex.
- `Đã có ứng dụng khác tại ...`: đổi tên ứng dụng trùng tên trong `~/Applications`.
- `Không có quyền ghi tại ...`: chạy bằng đúng tài khoản người dùng.
- Gói sai hash hoặc thiếu tệp: tải lại gói và kiểm lại SHA256.

Việc một lần sau khi cài: mở phiên Claude chính của dự án tại thư mục gốc
(This computer, tắt Worktree) rồi gõ "kết nối"; nếu macOS hỏi Trợ năng cho
Python đang chạy TraoDoi thì cho phép để Tự Start hoạt động.

Quay lại bản trước: chạy `INSTALL-MAC.command` của gói (hoặc nguồn sạch) bản
trước. Bộ cài thay toàn bộ runtime trong một bước và ghép lại hook/khối Codex
với cùng đường dẫn; dữ liệu `~/.traodoi` không bị đổi. Bản sao cấu hình trước
mỗi lần cài nằm trong `~/.traodoi/backups/`.

Bộ cài làm các bước sau:

- Kiểm Python/Tk, Codex CLI và cấu hình hiện có.
- Sao lưu `~/.claude/settings.json` và `~/.codex/AGENTS.md` vào `~/.traodoi/backups/`.
- Cài runtime vào `~/Library/Application Support/TraoDoi/app`.
- Ghép hook Claude và khối hướng dẫn Codex. Cấu hình khác của bạn được giữ nguyên.
- Tạo ứng dụng mở `~/Applications/ClaudeGPT - MÃI LÀ ANH EM.app` và một liên kết
  trên Desktop.

Chạy lại lệnh trên để cập nhật. Chạy lại nhiều lần không tạo hook trùng.
Sau khi cập nhật, đóng rồi mở lại các cửa sổ TraoDoi đang chạy để dùng mã mới.

## Mở nhiều dự án

- Mỗi dự án có một cửa sổ riêng. Trong cửa sổ đang mở, bấm **MỞ DỰ ÁN KHÁC...**
  để mở thêm cửa sổ cho dự án khác.
- Bấm lại ứng dụng trên Desktop hoặc Dock chỉ đưa cửa sổ đang chạy lên trước
  (macOS không mở thêm bản thứ hai). Mở lại đúng dự án đã có cửa sổ cũng chỉ đưa
  cửa sổ đó lên, không tạo cửa sổ trùng.
- Trong Claude.app và ChatGPT.app, mở một phiên mới đúng thư mục của từng dự án.
  Phiên ở thư mục con không có Git được gắn về dự án cha gần nhất đang có cửa sổ.
- Agent chỉ nhận tin của việc đang được chọn trong cửa sổ của dự án đó.

Lịch sử trao đổi nằm ở `~/.traodoi` (hoặc `TRAODOI_HOME`). Trên Mac, đây là lịch sử
riêng; không lấy binding hay cursor từ máy Windows.

## Gỡ tích hợp

```sh
./INSTALL-MAC.command --uninstall
```

Lệnh này gỡ hook, khối Codex, ứng dụng mở và runtime. Dữ liệu `~/.traodoi` được giữ.

## Khác biệt so với Windows

- Dán ảnh hoặc tệp từ clipboard bằng **Command+V**.
- Token Telegram lưu trong **Keychain** của người dùng. File chỉ ghi tên mục Keychain.
- Lệnh sinh sẵn cho agent là lệnh **POSIX shell**. Agent chạy nguyên văn một lần, không sửa.
- Định danh dự án theo đúng tên lưu trên đĩa, nên `Desktop/code` và `Desktop/CODE`
  là một kênh.
- Cửa sổ chạy bằng Python.org, nên Dock và thanh menu có thể hiện chữ "Python".

## Kiểm thử

```sh
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py
```

Runner đóng stdin của test và có watchdog cho từng test (`TRAODOI_TEST_TIMEOUT`,
mặc định 120 giây): test chạy quá giờ thì in stack và trả mã thoát 3. Unit test
không ghi vào Keychain thật. Hai phép thử thật phải bật riêng:

- `TRAODOI_TEST_CASE_SENSITIVE_VOLUME=1`: tạo và gắn tạm một ảnh đĩa APFS phân
  biệt hoa thường, sau đó tháo ra.
- `TRAODOI_TEST_KEYCHAIN=1`: ghi, đọc rồi xóa mục `TraoDoi Telegram Test`. Phải
  chạy trong phiên đăng nhập GUI; phiên SSH bị macOS chặn (-25308).
