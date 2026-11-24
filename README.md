# ClaudeGPT - MÃI LÀ ANH EM cho Windows

TraoDoi là kênh trao đổi cục bộ giữa Claude Code và Codex, cài vào tài khoản
Windows hiện tại. Bản Setup không cần Python, Git, GitHub, `pip` hay mạng lúc cài.

**Phiên bản mã nguồn 4.0.4 dùng chung cho Windows x64 và macOS arm64.** Xem bản đang chạy, mã build và commit nguồn ở nút **GIỚI THIỆU**.
Nhánh `codex/telegram-v2` thêm Telegram làm giao diện thứ hai; desktop và Telegram
dùng chung lịch sử, CHỐT và review. Cấu hình tại nút **TELEGRAM**, nhập token cục bộ,
ghép đúng tài khoản và chỉ bật các dự án bạn cho phép. Máy và cửa sổ dự án phải đang chạy.
Sau khi ghép, bot tự hiện hội thoại đang xem trên PC nếu chỉ có một dự án được phép.
Bàn phím chính có **Chat, Thảo luận, CHỐT, Việc mới, Danh sách việc, Xem tin nhắn, Cấu hình**.
Chat là gửi tin thường; Danh sách việc chuyển việc, Xem tin nhắn mở lịch sử gần nhất.
Nếu đang soạn Thảo luận/CHỐT, bấm Chat sẽ cho chọn giữ hoặc hủy nháp trước khi chuyển.
Tùy chọn dự án/hậu tố đặt trong Cấu hình.
Bản 2.0.0 đã cài dùng thử theo yêu cầu của chủ; biên nhận nguồn, cài đặt, API và
nghiệm thu điện thoại/agent được ghi riêng trong `docs/receipts`. Không tự công bố EXE.

Agent có bằng chứng mới có thể xin một lượt chủ động
bằng `compose` khi cuộc trao đổi đang im; giữ snapshot và chống lặp.
CHỐT mới theo dõi thực hiện → review chéo → sửa lại,
chỉ hoàn tất khi kết quả hiện hành được đủ reviewer đánh giá đạt. Giữ Thảo luận
không giới hạn và các bảo vệ phiên, quyền, lịch sử. Xem [thay đổi](CHANGELOG.md) và
[kế hoạch 1.0.14](docs/superpowers/plans/2026-10-01-iterative-decision-review.md).
Đây là nhánh CHÍNH THỨC `2.x.x`, luôn private như `1.x.x`. Kênh DEMO `0.x.x` phát triển riêng trên `codex/traodoi-demo`, với [link tải thẳng EXE](https://github.com/nguyenduytamgithub/claudegpt-demo-exe/raw/refs/heads/codex/downloads/TraoDoi-Demo-Setup.exe). Xem [quy ước hai kênh](docs/RELEASING.md).
Tên hiển thị mới; định danh kỹ thuật TraoDoi và lịch sử được giữ nguyên.
Bộ cài được phát hành riêng với một đường dẫn hiện hành ổn định:
`D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe` trên máy bàn giao.
Shortcut **Cài đặt TraoDoi** mở bộ cài; shortcut **ClaudeGPT - MÃI LÀ ANH EM** mở ứng dụng đang dùng.
Kho Git lưu mã nguồn và tài liệu; các file EXE và cache biên dịch không nằm trong Git.
Mã nguồn luôn **private**. Trang tải bản CHÍNH THỨC `1.x.x` cũng **private**, cần tài khoản được cấp quyền: [ClaudeGPT - MÃI LÀ ANH EM](https://github.com/nguyenduytamgithub/traodoi-download/releases/latest). Chỉ một file EXE DEMO `0.x.x` được công khai; kho DEMO Releases cũ, tài liệu và metadata đều private.

## Yêu cầu

- Windows với Claude Code và Codex đã được cài, đăng nhập và chạy được.
- Nếu dùng gói nguồn ZIP với `INSTALL.cmd`: cần Python 3.11 trở lên từ python.org,
  có Tkinter; giải nén toàn bộ ZIP trước khi cài.

## Cài và mở

1. Đóng TraoDoi và các phiên Claude/Codex đang dùng TraoDoi.
2. Chạy bản Setup hiện tại trên Windows bên ngoài container, làm theo trình cài.
3. Mở lại shortcut **ClaudeGPT - MÃI LÀ ANH EM** và các phiên agent, rồi kiểm tra runtime theo mục dưới.

Ứng dụng nằm tại `%LOCALAPPDATA%\TraoDoi\app`. Lịch sử nằm riêng tại
`%USERPROFILE%\.traodoi` (hoặc biến `TRAODOI_HOME` nếu bạn đã đặt). Sau khi cài
xong có thể xóa thư mục đã giải nén.

Để cập nhật, làm lại ba bước trên với Setup mới. Trình cài giữ hook/cấu hình khác
và tạo backup trước khi thay đổi. Setup từ 1.0.1 hiển thị phiên bản đang có và
phiên bản sẽ cài trước khi thay đổi, cho phép cài lại cùng phiên bản và chặn cài
một phiên bản thấp hơn. Bộ cài cũ được tạo trước cơ chế này không tự có thêm
khả năng chặn hạ bản; vì vậy chỉ dùng bộ cài hiện hành. Không tự xóa `app.previous`
khi gặp lỗi; trình cài giữ nguyên
trạng thái chưa xác định để kiểm tra và phục hồi. Gói nguồn vẫn có thể cài bằng
`INSTALL.cmd` sau khi giải nén đầy đủ.

Số phiên bản xuất hiện lớn ở đầu cửa sổ và trong thanh tiêu đề. **GIỚI THIỆU**
cho biết ngày phát hành, thay đổi và mã build; **Sao chép thông tin hỗ trợ** lấy toàn
bộ thông tin để gửi khi báo lỗi. Thông tin này nhận diện bản đang chạy, không tự
khẳng định đó là bản mới nhất trên mọi máy.

Quy trình dành cho người phát hành: [build, kiểm tra và cập nhật bộ cài hiện hành](docs/RELEASING.md).

Hướng dẫn dành cho người dùng: [cài đặt](docs/CAI-DAT.md), [sử dụng](docs/HUONG-DAN.md).
Phát triển và phát hành bởi NDT. Không tích hợp bộ đếm dùng thử, mã máy hoặc kích hoạt.

Nếu EXE `join`/`read` trả rỗng khi thu output, hãy giữ cả **stdout và stderr**;
nội dung giao thức của EXE nằm trên stderr. Không bỏ luồng này bằng `2>/dev/null`
hoặc `2>$null`. Rỗng cũng có thể đúng khi hết nợ hoặc không có phiên phù hợp.
Xem [bằng chứng và cách xử lý join rỗng](docs/diagnostics/2026-09-12-empty-join.md).

Nếu Codex chưa nạp chat, mở đúng chat Desktop để nhận tin đang chờ. Lệnh xếp
tin thành công chỉ xác nhận đã xếp tin. TraoDoi cập nhật trạng thái đã đọc khi
phiên thực sự đọc tin.

## Lấy bản cài cho máy khác

Bộ cài 4.0.4 của Windows và macOS dùng chung commit nguồn. Bộ cài phát
hành trong mục **Releases** của chính repository private `nguyenduytamgithub/traodoi`;
mỗi bản có tag `vX.Y.Z` trỏ đúng commit trên `main`. Một Release gồm
`TraoDoi-Setup.exe` (Windows 10/11 x64), gói `TraoDoi-<phiên bản>-macOS-arm64-<commit>.zip`,
`SHA256SUMS` và manifest của từng nền tảng (phiên bản, commit nguồn,
nền tảng, kiến trúc, mã build và hash từng tệp). Bản mới nhất:
<https://github.com/nguyenduytamgithub/traodoi/releases/latest>.

Repository là private nên cần tài khoản GitHub đã được chủ dự án cấp quyền. Dùng
một trong hai cách:

- **Trình duyệt:** đăng nhập GitHub bằng tài khoản có quyền, mở trang Releases ở
  trên, tải tệp cài của máy mình cùng `SHA256SUMS`. Chưa đăng nhập hoặc chưa có
  quyền thì GitHub báo 404: xin chủ dự án cấp quyền, không đổi repository sang public.
- **GitHub CLI (`gh`):** nếu `gh auth status` đã báo đăng nhập tài khoản có quyền thì
  dùng luôn, không phải tạo thêm token. Nếu chưa, chạy `gh auth login`, chọn
  GitHub.com và đăng nhập qua trình duyệt.

```powershell
gh auth status
$dir = Join-Path $env:USERPROFILE 'Downloads\TraoDoi-4.0.4'
gh release download v4.0.4 -R nguyenduytamgithub/traodoi -p TraoDoi-Setup.exe -p SHA256SUMS -D $dir
```

Không chép token, mật khẩu hay mã ghép Telegram vào tài liệu, lệnh chia sẻ hoặc tin nhắn.

Kiểm SHA256 trước khi cài. Windows, PowerShell trong thư mục đã tải:

```powershell
$want = (Select-String -Path SHA256SUMS -Pattern 'TraoDoi-Setup\.exe$').Line.Split(' ')[0]
$got = (Get-FileHash .\TraoDoi-Setup.exe -Algorithm SHA256).Hash
if ($got -ieq $want) { 'SHA256 khớp' } else { throw "SHA256 KHÔNG khớp: $got" }
```

macOS, Terminal trong thư mục đã tải (phải in `OK`):

```sh
grep 'macOS.*\.zip$' SHA256SUMS | shasum -a 256 -c -
```

Hash không khớp thì xóa tệp vừa tải và tải lại; không cài tệp đó. Khớp rồi mới
cài: Windows theo mục **Cài và mở** ở trên; macOS giải nén gói rồi làm theo
[README-MAC](README-MAC.md).

**Pull mã nguồn không cập nhật bản đang chạy.** `git pull` chỉ đổi checkout. Ứng
dụng chạy từ bản đã cài: `%LOCALAPPDATA%\TraoDoi\app` trên Windows,
`~/Library/Application Support/TraoDoi/app` trên macOS. Muốn dùng bản mới phải chạy
đúng bộ cài của Release, rồi đóng và mở lại cửa sổ TraoDoi cùng các phiên
Claude/Codex. Sau khi cài, **GIỚI THIỆU** phải hiện đúng phiên bản; trên Windows chạy
thêm khối **Kiểm tra runtime thủ công** bên dưới và so mã build với ghi chú Release.

## Trao đổi và giao việc

- **GỬI** đăng yêu cầu thông thường và dừng phiên THẢO LUẬN đang chạy.
  Agent phải trả lời hữu hình trong TraoDoi, kể cả khi chưa được phản biện nhau;
  nếu thiếu thông tin hoặc bị chặn thì nêu rõ điều đó.
- **THẢO LUẬN** yêu cầu hai agent kiểm bằng chứng, phản biện không giới hạn
  lượt; đồng thuận của một hoặc cả hai agent không tự dừng chế độ. Chỉ bạn dừng
  qua GỬI, DỪNG THẢO LUẬN, CHỐT hoặc ĐÓNG VIỆC. Agent chủ động đọc code/log/dữ liệu liên quan,
  kiểm chứng cô lập và phản biện có chứng cứ; không cần CHỐT mới được điều tra.
  Chế độ này không giao quyền sửa mã sản phẩm, triển khai hoặc ghi dữ liệu nghiệp vụ.
- **CHỐT** chọn người thực hiện và giao đúng phạm vi; việc vẫn mở cho tới khi
  chủ dự án bấm **ĐÓNG VIỆC**. Chỉ quyết định
  mới, giao đúng agent, kèm metadata `TRAODOI_DECISION` của ứng dụng mới cấp
  quyền; xem lại lịch sử không giao lại việc. Mọi trao đổi được cho phép đều
  không giới hạn lượt; không cần bấm cấp thêm lượt.
- Mỗi dự án có một cửa sổ và tối đa một việc hoạt động. Danh sách lọc theo
  **ĐANG MỞ / ĐÃ ĐÓNG / TẤT CẢ**; **MỞ LẠI** là hành động riêng.

Thao tác Thảo luận ghi `owner_intent=discussion` trong sự kiện chủ dự án. Lượt đọc
tiêu thụ mới sinh `TRAODOI_DISCUSSION=thread:index` và `TRAODOI_DISCUSSION_SCOPE=read_only`
ngay trước nội dung tương ứng. Tiền tố trong văn bản, trích dẫn, tin agent, peek và
lịch sử đã đọc không cấp quyền mới; tin cũ chỉ có tiền tố cần thao tác Thảo luận mới.
Quyền người dùng giao trực tiếp trong phiên vẫn giữ nguyên.

Mỗi lượt `read`, `next` hoặc `join` có quyền trả lời sẽ sinh `TRAODOI_REPLY_FILE`,
`TRAODOI_POST_COMMAND` và `TRAODOI_CONSENSUS_COMMAND` cùng snapshot. Chỉ khi không
nợ phản hồi chủ dự án mới có `TRAODOI_ACK_COMMAND` cho lượt phản biện không cần
đăng tin. Lệnh ACK cũng kiểm tra lại và từ chối nếu tin chủ dự án đến giữa lượt.
Agent ghi UTF-8 bằng công cụ ghi file rồi chạy nguyên lệnh POST, hoặc lệnh đồng
thuận có sẵn `--agree`. Không nhúng văn bản trả lời vào cú pháp shell.

Trên Windows, lệnh sinh ra bắt đầu bằng
`powershell.exe -NoProfile -NonInteractive -EncodedCommand`. Launcher này chạy
nguyên vẹn từ cả Git Bash lẫn PowerShell. Không dịch cú pháp, giải mã để chạy lại,
hay thay mốc đóng băng. Đường dẫn file nội dung được in thành metadata riêng.

Bài của agent phải có mốc vượt watermark đã xử lý của chính agent trong kênh;
ACK lịch sử không tính là câu trả lời cho chủ dự án và không chặn câu trả lời đó.
Một tin mới đến lúc đang soạn vẫn còn nợ; bài từ snapshot cũ hợp lệ vẫn được giữ.
Dùng lại mốc đã xử lý bị từ chối, không tự nâng mốc hoặc tự gửi lại. Các lệnh ghi
cùng kênh dùng chung khóa đọc–kiểm–ghi, chờ tối đa 5 giây rồi báo bận nếu chưa lấy
được khóa. `TRAODOI_POST_SAVED` xác nhận ghi; `TRAODOI_POST_STATE` mô tả snapshot,
nợ còn lại và trạng thái thảo luận, không cấp quyền hành động mới.

Đồng thuận cần thao tác có cấu trúc và đủ năm mục có nội dung: CHỐT, BẰNG CHỨNG,
ĐÃ LOẠI, CHƯA CHẮC, CHỦ DỰ ÁN CẦN LÀM. Trích nhãn trong bài thường không kết thúc
thảo luận. Đồng thuận từ snapshot chưa bao phủ tin mới của chủ dự án hoặc agent kia
không tắt phần thảo luận còn nợ. Lịch sử cũ vẫn giữ cách diễn giải ban đầu.

Quyết định được giao còn sinh lệnh báo cáo một chiều với `--decision-index` và
file nội dung riêng: `done` khi hoàn tất hoặc `needs_user` khi cần chủ dự án.
Báo cáo vẫn vào timeline nếu việc đã đóng và không tự mở lại chat.

Sau báo cáo thực thi `done`, agent còn lại tự nhận **một lượt review** nếu việc
còn mở, đó là CHỐT mới nhất và reviewer chưa báo cáo gì cho quyết định đó.
`TRAODOI_REVIEW_PENDING` cùng cặp file/lệnh sinh sẵn chỉ cho phép đọc kiểm tra và
gửi một báo cáo review; không giao quyền sửa code. Kết quả `done` hoặc
`needs_user` đều dùng hết lượt. CHỐT mới hoặc đóng việc hủy lượt cũ; mở lại không
khôi phục. Review hiển thị riêng và không mở chat hay tạo vòng review tiếp.

Xem [hướng dẫn TraoDoi](docs/TRAODOI.md) để biết quy tắc giao việc, CLI
`decide --assignee codex|claude|both|none` và giới hạn nhận diện marker khi dán tin.

## Antigravity (nhóm 3 bên và bộ quyền Sidecar)

TraoDoi hỗ trợ nhóm có **Antigravity** (Claude + Antigravity, Codex + Antigravity, Cả ba)
thông qua plugin project-scoped (`.agents/plugins/traodoi/`) và Sidecar độc lập theo từng
cặp `(TRAODOI_HOME, dự án)`. Phiên Antigravity dùng lệnh CLI trực tiếp (không bọc
`powershell -EncodedCommand`) và ghi nháp/đọc hướng dẫn wake trong thư mục riêng theo
`<sha256(canonical project)>`.

### Xem trước và duyệt bộ quyền (`agy-permissions`)

Chủ dự án xem chính xác cấu trúc `agent_permissions` trước khi duyệt và áp vào `sidecar.json`
bằng lệnh chỉ đọc (không tự ghi file):

```powershell
# Bộ quyền READY tối thiểu (mặc định khi cài Sidecar per-project):
python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-permissions --project "<đường dẫn dự án>"

# Bộ quyền cả vòng (READY + 7 lệnh TraoDoi + thư mục nháp/wake — chủ duyệt riêng, chưa bật mặc định):
python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-permissions --project "<đường dẫn dự án>" --full-loop

# Kiểm tra sẵn sàng chỉ đọc (đối chiếu config.json resolvedPermissions + projects/<managed>.json allow):
python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-readiness --project "<đường dẫn dự án>" [--full-loop]
```

*(Với bản EXE, thay `python -X utf8 traodoi.py` bằng `TraoDoi.exe`.)*

1. **Bộ quyền READY tối thiểu** (ghi mặc định vào `sidecar.json` per-project):
   - `workspace_uris`: `[file URI của dự án P]`.
   - `command(regex:\(Get-Location\)\.Path)` trên Windows (hoặc `command(regex:^pwd$)` trên POSIX).
   - `write_file(<home>/launches_v2/<sha256(canonical P)>/dispatch)` — trên Windows **giữ nguyên
     ký tự ổ đĩa và đổi `\` thành `/`** (ví dụ `C:/Users/.../.traodoi/launches_v2/<hash>/dispatch`);
     dạng bỏ ổ đĩa `/Users/...` không có hiệu lực trên Windows và bị cổng readiness từ chối.
2. **Bộ quyền cả vòng (full-loop)** (danh sách cấu hình riêng, **chưa bật mặc định**, chủ duyệt lúc cài):
   - Đủ 7 lệnh CLI trực tiếp (`join`, `post`, `ack`, `report`, `audit-read`, `audit-discussion`, `compose`).
     Trên Windows dùng full-line regex đã kiểm chứng native:
     `command(regex:<re.escape từng token nối bằng khoảng trắng> [^;&|\r\n]+)` — khóa chặt đúng
     executable/script, `--home`, từng lệnh con và chặn nối lệnh (`;`, `|`, `&&`, xuống dòng).
     Nếu đường dẫn cài đặt, Python hoặc `TRAODOI_HOME` chứa khoảng trắng hoặc ngoặc `()`, bộ sinh
     quyền từ chối an toàn (fail-closed) thay vì tự nới sang regex rộng.
   - `write_file(<home>/antigravity_drafts/<sha256(canonical P)>)`.
   - `read_file(<home>/antigravity_wake_instructions/<sha256(canonical P)>)`.

### Giới hạn đã biết

- **Phiên chính có sẵn của người dùng** trong project người dùng hiện **chưa đo wake unattended**;
  khuyến nghị chọn chế độ mở **"Antigravity mới"** (tạo phiên trong project managed thuộc Sidecar
  TraoDoi) khi làm việc với nhóm có Antigravity.
- **macOS chưa đo native** cho cơ chế quyền Sidecar và bộ quyền cả vòng (hiện giữ dạng tiền tố
  nguyên văn trên POSIX, chưa áp quy ước regex của Windows).

### Nâng cấp khi có trạng thái Antigravity

Nếu máy đã chạy TraoDoi 4.1.0 từ mã nguồn có trạng thái Antigravity (việc Antigravity đang mở,
guard chính sách v2, plugin project/global hoặc standalone Sidecar) trong khi bản cài đặt sẵn
tại `%LOCALAPPDATA%\TraoDoi\app` vẫn là bản `< 4.1.0` (ví dụ `4.0.9`), trình cài đặt sẽ **chặn
an toàn theo quy tắc R5** (vì nếu giao dịch cài gặp lỗi, bước rollback sẽ khôi phục bản cũ
không hiểu trạng thái 4.1.0). Khi chạy cài đặt im lặng (`/S`), chi tiết lỗi và danh sách
blocker R5 được ghi dạng UTF-8 tại `%LOCALAPPDATA%\TraoDoi\setup-last-error.json` (và log
`$TEMP\ClaudeGPT-Setup-<phiên bản>-error.log` trỏ thẳng tới tệp này).

Quy trình dọn trạng thái Antigravity trước khi nâng cấp:

1. **Đóng mọi việc Antigravity đang mở** trong TraoDoi 4.1.0 để hoàn trả guard chính sách v2.
2. **Rollback plugin Antigravity bằng manifest backup** (nếu còn manifest khi cài):
   ```powershell
   python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-plugin --rollback "<đường dẫn antigravity-plugin-backup.json>"
   ```
3. **Gỡ standalone Sidecar còn lại** (trường hợp không có manifest backup hoặc đăng ký riêng — lệnh kiểm tra quyền sở hữu fail-closed theo `--home`, tạo backup manifest trước khi xóa `~/.gemini/config/sidecars/<id>` và khóa `sidecars.<id>` trong `config.json`, có thể khôi phục bằng `agy-plugin --rollback <backup_manifest>`):
   ```powershell
   python -X utf8 traodoi.py --home "$env:USERPROFILE\.traodoi" agy-plugin --remove-sidecar "<sidecar_id>"
   ```
4. **Chạy bộ cài `TraoDoi-Setup.exe`** để nâng cấp lên bản 4.1.0. Nếu trong `~/.claude/settings.json` còn hook TraoDoi chạy từ bản nguồn cho cùng `TRAODOI_HOME`, trình cài và `agy-readiness` sẽ in cảnh báo (không tự xóa) để bạn chủ động gỡ bản trùng. Sau khi nâng cấp xong, cài lại plugin/Sidecar từ `TraoDoi.exe` và kiểm bằng `agy-readiness`.

> **Lưu ý về managed project:** Các tệp project managed trong `~/.gemini/config/projects/` do
> nền tảng Antigravity tự tạo khi nạp Sidecar; **TraoDoi không bao giờ tự xóa các tệp này**.
> Nếu sau khi gỡ Sidecar cũ vẫn còn một project managed mồ côi trong `~/.gemini/config/projects/`,
> tệp đó là vô hại và không chặn quá trình nâng cấp.

## Kiểm tra runtime thủ công

Mở PowerShell và dán nguyên khối read-only sau:

```powershell
$app = Join-Path $env:LOCALAPPDATA 'TraoDoi\app'
& (Join-Path $app 'TraoDoi.exe') --exe-verify-runtime $app
if ($LASTEXITCODE -ne 0) { throw 'Runtime chưa xác minh được; giữ nguyên để kiểm tra.' }
$m = Get-Content (Join-Path $app 'runtime-manifest.json') -Raw | ConvertFrom-Json
"OK $($m.version) build $($m.build_id) nguồn $($m.source_sha), $(@($m.files.PSObject.Properties).Count) file"
```

Kết quả phải có mã thoát `0`, đúng phiên bản, mã build, commit nguồn và số file
ghi trong ghi chú Release của bản đã cài. Nếu báo lỗi hash hoặc thiếu/thừa file, đóng TraoDoi và các phiên
agent đang dùng nó, rồi chạy lại đúng Setup hiện tại bên ngoài container; giữ
nguyên `app.previous` nếu trình cài yêu cầu kiểm tra trạng thái.

## Gỡ thủ công

1. Đóng TraoDoi, rồi xóa shortcut **TraoDoi** trên Desktop.
2. Xóa `%LOCALAPPDATA%\TraoDoi\app`.
3. Trong `%USERPROFILE%\.codex\AGENTS.md`, xóa đúng khối giữa marker
   `TRAODOI_CONNECT_START/END`; trong `%USERPROFILE%\.claude\settings.json`, xóa
   đúng hai command hook TraoDoi có đối số cuối là `hook`. Giữ nguyên mọi nội
   dung khác.

Không xóa `%USERPROFILE%\.traodoi`: đó là lịch sử trao đổi. Các backup installer
cũng nằm dưới thư mục này. Uninstall tự động sẽ có ở v1.1.

## Lưu ý v1

- Mở lại cùng dự án sẽ đưa cửa sổ hiện có lên trước; mỗi dự án khác có cửa sổ riêng.
- Nếu một phiên Claude/Codex hiện tại chưa nhận binding mới, đóng và mở lại đúng
  phiên đó.
- Khi trình cài báo cấu hình JSON/marker không hợp lệ, làm theo đường dẫn và chỉ
  dẫn trên màn hình; trình cài không tự sửa mù file của bạn.
