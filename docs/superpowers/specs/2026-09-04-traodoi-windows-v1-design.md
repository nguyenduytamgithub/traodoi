# TraoDoi Windows v1 — thiết kế đã khóa

Ngày: 2026-09-04
Trạng thái: chủ dự án đã chốt phạm vi; chờ duyệt lại văn bản này trước khi lập kế hoạch triển khai
Người quyết định cuối: chủ dự án

## 1. Mục tiêu

TraoDoi phải là một công cụ Windows độc lập, không thuộc Salework và không ghi dữ liệu vào bất kỳ project nào. Bản v1 giải quyết đúng bốn việc:

1. Mở lại app không làm Codex mất kết nối chỉ vì PID đổi.
2. Đổi project bằng một nút, mỗi lần chỉ hoạt động trong một project và không lộ/wake chéo thread.
3. Dọn toàn bộ mã và dữ liệu TraoDoi cũ ra khỏi Salework mà không làm mất lịch sử.
4. Cho người dùng Windows có Python 3.11+ cài, kiểm tra và gỡ bằng một quy trình ngắn, an toàn.

Ưu tiên cao nhất là ít trạng thái, trạng thái hiển thị phải trung thực và lỗi không được xảy ra âm thầm.

## 2. Ngoài phạm vi

Bản v1 không có:

- daemon, service, scheduler hoặc poller nền mới;
- nhiều project hoạt động đồng thời;
- danh sách project gần đây riêng;
- workspace manager, tài khoản hoặc đồng bộ cloud;
- Firebase hoặc truy cập mạng trong app/installer;
- EXE, PyInstaller, winget hoặc tự cập nhật;
- macOS/Linux;
- thư viện Python ngoài standard library;
- tự dò Codex/Claude session ngoài session do chính agent bind;
- thay đổi campaign, Firebase hoặc mã nghiệp vụ Salework.

Các mục này chỉ được mở bằng một thiết kế mới do chủ dự án duyệt.

## 3. Kiến trúc và nơi lưu

### 3.1 Mã nguồn và dữ liệu

- Repo nội bộ TraoDoi tiếp tục là repo Git riêng.
- Runtime nằm tại `%USERPROFILE%\.traodoi`.
- Bản public đã cài nằm tại `%LOCALAPPDATA%\TraoDoi\app`.
- Project đích không nhận file TraoDoi, config, cache, thread hoặc launcher.
- Một shortcut `TraoDoi` duy nhất mở bản đã cài.

### 3.2 Trạng thái app đang chạy

`app.json` tiếp tục mô tả đúng một cửa sổ đang sống:

- PID và heartbeat;
- canonical active project;
- selected channel;
- Claude/Codex session đang được dùng cho active project.

PID chỉ chứng minh cửa sổ app hiện tại. PID không còn là căn cứ xóa binding khi project không đổi.

### 3.3 Binding bền vững theo project

Thêm runtime file `%USERPROFILE%\.traodoi\bindings.json` với một schema duy nhất:

```json
{
  "version": 1,
  "last_project": "C:\\duong-dan-canonical",
  "projects": {
    "C:\\duong-dan-canonical": {
      "claude_session": null,
      "codex_session": null
    }
  }
}
```

Quy tắc:

- Khóa project luôn là đường dẫn thư mục tồn tại đã được resolve và `normcase` trên Windows.
- `bind_session` cập nhật binding của đúng project và state app đang sống.
- App restart cùng project giữ session dù PID đổi.
- Đổi project chỉ nạp session đã lưu cho project mới; không mang session của project cũ sang.
- File chưa tồn tại được khởi tạo bằng schema v1. File đã tồn tại nhưng sai schema không được biến thành mapping rỗng rồi tiếp tục wake. App báo lỗi cùng đường dẫn file, không tự sửa và không gửi wake cho tới khi người vận hành sửa hoặc chủ động reset file.
- Trạng thái xác nhận nghe không ghi vào file; nó chỉ sống trong GUI process hiện tại.

## 4. Trạng thái kết nối trung thực

GUI dùng đúng năm trạng thái:

1. `CHƯA KẾT NỐI`: project không có session đã lưu.
2. `ĐÃ NHỚ, CHƯA KIỂM TRA`: có session từ lần trước nhưng chưa có bằng chứng trong app process hiện tại.
3. `ĐANG GỌI`: app đã phát wake cho một message sequence cụ thể.
4. `ĐÃ ĐỌC`: cursor của đúng agent đã tiến tới sequence vừa gọi.
5. `KHÔNG PHẢN HỒI`: đã có tin chờ ít nhất 45 giây mà cursor chưa đạt sequence.

`Popen` khởi động thành công không phải bằng chứng agent đã đọc. App chỉ đổi sang `ĐÃ ĐỌC` bằng cursor acknowledgement. Lỗi không tìm thấy executable hoặc không tạo được process hiện ngay `KHÔNG PHẢN HỒI (WAKE_ERROR)`; `WAKE_ERROR` là chi tiết lỗi, không phải trạng thái thứ sáu.

`KHÔNG PHẢN HỒI` chỉ khẳng định chưa có acknowledgement, không đoán nguyên nhân. GUI kèm hướng dẫn có điều kiện theo agent:

- Claude: `Nếu Claude chưa được mở/resume, hãy gõ một câu trong ô Claude để nó bắt đầu nghe.`
- Codex: `Mở task Codex đúng project và gửi “đọc TraoDoi” để task chạy join.`

Claude vẫn phụ thuộc `SessionStart`/`Stop` hook để có lượt chờ. Bản v1 không dựng daemon để giả vờ loại bỏ giới hạn này.

## 5. Project và thread

### 5.1 Metadata

Mọi thread mới lưu canonical `project` trong meta. `fold` đọc được `project` từ meta và meta update để hỗ trợ di trú.

`_repo_context(project)` chạy Git trong project của thread, không chạy trong thư mục chứa TraoDoi. Message mới lấy HEAD từ project đã lưu trong thread.

Banner chỉ nói trung tính:

> Phải đọc hướng dẫn của project hiện tại, gồm AGENTS.md và CLAUDE.md nếu có.

Nó không được nhắc “luật vàng”, “3 tầng lỗi”, Salework, campaign hoặc quy ước riêng của chủ dự án.

### 5.2 Một bộ lọc bắt buộc

Mọi đường tự động liệt kê thread cho GUI hoặc agent phải đi qua một helper duy nhất tương đương `thread_ids_for_project(project)`. Không gọi `_all_thread_ids()` trực tiếp trong các đường đó.

Blast radius phải được chuyển sang helper gồm:

- cảnh báo `pending_for`;
- `cmd_read` khi không truyền một thread cụ thể;
- backlog của `cmd_join --bind`;
- `cmd_list`;
- `cmd_watch`;
- `cmd_next`;
- danh sách thread trong GUI.

`show <thread_id>` là thao tác quản trị tường minh nên có thể đọc đúng ID người dùng yêu cầu. Tất cả wake và lựa chọn tự động vẫn phải khớp project.

Chỉ lệnh `view` dành cho người vận hành được fallback sang `last_project`. Các lệnh CLI `new`, `read`, `list`, `watch` và `next` bắt buộc nhận `--project`; thiếu project thì báo lỗi thay vì dùng state toàn cục hoặc quét mọi project. GUI truyền active project tường minh khi gọi các lệnh này. `cmd_join` đã có project bắt buộc và chỉ được đọc channel đã được `active_channel` xác nhận cho project đó. `cmd_post` lấy project từ metadata của thread.

### 5.3 Đổi project

- Shortcut mở app mà không hardcode project cá nhân.
- Nếu chưa có `last_project`, app mở folder picker.
- Nút `ĐỔI DỰ ÁN...` dùng folder picker Windows.
- Đường dẫn không hợp lệ hoặc người dùng hủy không làm thay đổi active project.
- Khi đổi thành công, app xóa selection và presence cũ trước, lưu `last_project`, nạp binding và thread đúng project rồi mới cho phép wake.
- Thanh đầu luôn hiện tên và canonical path của active project.
- Không có recent-project list riêng.
- Project chưa có thread hiện rõ: `Chưa có việc nào cho dự án này. Việc của dự án khác vẫn còn; đổi dự án để xem.`

### 5.4 Thread legacy

App không tự gán thread thiếu `project` cho mọi project. Thread chưa phân loại không được đưa vào danh sách/wake của agent.

Khi nâng cấp máy hiện tại:

1. sao lưu thread runtime trước;
2. gắn các thread hiện tại vào canonical Salework bằng một bước di trú duy nhất đã nhận project tường minh;
3. ghi manifest để kiểm số file/hash;
4. nếu sao lưu hoặc ghi di trú lỗi thì giữ nguyên dữ liệu cũ và dừng di trú.

Bản public mới không mang theo legacy data. Một runtime legacy không xác định được project nguồn phải nằm trong nhóm chưa phân loại, không được đoán.

## 6. Dọn Salework

Gói dọn chỉ làm các việc sau:

1. Chuyển nguyên trạng:
   - `salework-auto/agent_bus/`;
   - `salework-auto/agent_bus_backup_20260903-2210/`;
   sang một thư mục có timestamp dưới `%USERPROFILE%\.traodoi\legacy`.
2. Ghi manifest gồm nguồn, đích, số file, tổng byte và SHA-256 từng file.
3. Xác minh đích đủ trước khi bỏ nguồn. Không merge JSONL vào runtime đang chạy.
4. Xóa đúng bốn file tracked khỏi Salework:
   - `traodoi.py`;
   - `test_traodoi.py`;
   - `MO_TRAODOI.vbs`;
   - `docs/TRAODOI.md`.
5. Chỉ sau khi đã xác minh cả hai thư mục nguồn không còn trong Salework, xóa đúng rule `agent_bus/` khỏi `.gitignore` như bước cuối cùng.

Không file Salework nào khác được thay đổi. Đây là một commit chỉ dọn; phần archive ngoài Git phải được xác minh trước commit.

## 7. Installer Windows source-only

### 7.1 Hợp đồng

- Bản v1 được phát hành trước dưới dạng ZIP gửi riêng. Người nhận giải nén, bấm đúp `INSTALL.cmd`, rồi mở shortcut TraoDoi; không cần Git, GitHub, `pip` hoặc mạng trong lúc cài.
- Yêu cầu Windows, Python 3.11+ và Tkinter.
- `INSTALL.cmd` tối đa 20 dòng, lưu UTF-8 không BOM, đặt console về code page 65001 và chọn Python theo thứ tự fail-safe sau:
  1. chạy `py -0p` chỉ để kiểm kê; chỉ khi đầu ra có literal `-V:3.` mới gọi `py -V:PythonCore/3`;
  2. chấp nhận launcher runtime khi `sys.version_info >= (3, 11)`; nếu runtime cao nhất vẫn quá cũ thì tiếp tục fallback thay vì dừng sớm;
  3. fallback qua các `python.exe` thật trên `PATH`; bộ lọc dùng literal `\WindowsApps` không có dấu gạch ngược cuối, mỗi ứng viên được truyền có quote vào subroutine và kiểm bằng `%~1`, chỉ dựa vào exit code, đồng thời nuốt `stderr`;
  4. nếu không có ứng viên đạt yêu cầu thì báo rõ bằng tiếng Việt rằng không có Python 3.11+ hợp lệ, Python hiện có có thể quá cũ và người dùng cần làm gì; không mở Microsoft Store, không tự tải runtime.
- `install.py` dùng standard library và cung cấp install/update qua CLI mặc định. Doctor đầy đủ và uninstall tự động được hoãn sang v1.1 theo quyết định chủ dự án ngày 05/09/2026.
- Không tải hoặc tự cài dependency.

### 7.2 Install

Installer:

1. từ chối nếu source chính là `%LOCALAPPDATA%\TraoDoi\app`;
2. đọc và parse toàn bộ file cấu hình Claude/Codex cần chạm trước mutation đầu tiên; file vắng có thể được tạo, nhưng file tồn tại mà sai định dạng phải dừng với vị trí lỗi và không tự sửa;
3. kiểm Python, Tkinter và Codex executable;
4. backup các file global sắp sửa dưới TraoDoi home và in đường dẫn backup;
5. copy `traodoi.py`, `traodoi_bridge.py` và `install.py` vào một staging directory rồi thay bản installed tại `%LOCALAPPDATA%\TraoDoi\app`; runtime phải được promote và xác minh xong trước khi ghi bất kỳ cấu hình nào, để trạng thái dở dang không bao giờ có hook trỏ vào app rỗng;
6. merge đúng TraoDoi hooks vào `~/.claude/settings.json`, giữ mọi hook khác;
7. thêm/thay đúng marker block TraoDoi trong `~/.codex/AGENTS.md`;
8. tạo một shortcut trỏ bản installed;
9. in installed path, version/hash và vị trí backup.

Hook và shortcut không bao giờ trỏ source tải về. Sau cài, người dùng có thể xóa source. Chạy installer từ source phiên bản mới là cách cập nhật thủ công của v1. Installer từ chối tự cài khi chạy bằng bản `install.py` trong thư mục installed.

Nếu lỗi giữa chừng, installer giữ backup, báo đúng bước hỏng và hướng dẫn chạy lại `INSTALL.cmd`. Mỗi file được ghi nguyên tử; mọi transform đều lũy đẳng. Ngay trước khi ghi config hoặc shortcut, installer so lại bytes hiện tại với ảnh đã đọc ở preflight và dừng nếu người dùng/tiến trình khác vừa sửa. Lần chạy sau dọn staging cũ và xử lý đủ ba trạng thái recovery: chỉ có app; app hợp lệ cùng previous; hoặc app mất nhưng previous còn. Không tự rollback hay ghi đè thay đổi mới của người dùng.

Mọi lỗi cài đặt phải in thông báo tiếng Việt có dấu, nêu điều kiện nào hỏng, vị trí liên quan và việc người dùng cần làm tiếp. Mã thoát không được là dấu hiệu duy nhất.

### 7.3 Chẩn đoán và gỡ cài đặt v1

Để giữ bản cài private v1 nhỏ và chạy được dưới hard cap đã chốt, doctor đầy đủ và uninstall tự động chuyển sang v1.1. README v1 cung cấp lệnh read-only đối chiếu `install-manifest.json` cùng ba bước gỡ tay. Gỡ tay không xóa lịch sử/runtime trong `~/.traodoi` mặc định.

## 8. Public snapshot

Bản public không đẩy nguyên lịch sử nội bộ. Tại cổng Gói D sẽ tạo snapshot Git sạch chỉ gồm source, test, installer, README và LICENSE đã được duyệt.

Trước khi publish phải chứng minh snapshot không có:

- `salework-auto`;
- `C:\Users\Admin`;
- runtime, session, thread hoặc backup cá nhân;
- plan nội bộ;
- lệnh mang quy ước riêng của Salework.

Không tạo remote hoặc publish trước khi chủ dự án chốt tên repo đích và giấy phép. Nếu chọn MIT thì mới thêm `LICENSE` MIT.

## 9. File được phép chạm

Repo TraoDoi:

- `traodoi.py`;
- `traodoi_bridge.py`;
- `test_traodoi.py`;
- `test_traodoi_bridge.py`;
- `install.py` mới, chỉ Gói D;
- `INSTALL.cmd` mới, chỉ Gói D;
- `README.md`, chỉ Gói D;
- `LICENSE`, chỉ sau quyết định giấy phép;
- spec này và một implementation plan nội bộ bắt buộc trước code.

Cấm tạo module Python runtime/test khác.

Repo Salework chỉ được chạm năm path đã nêu ở Mục 6: bốn file bị xóa và `.gitignore`.

## 10. Trần cứng

Đo bằng `git diff --numstat` từ SHA đầu mỗi gói. Production của Gói A/B chỉ tính `traodoi.py` và `traodoi_bridge.py`. Không minify, gộp statement hoặc bỏ validation/comment để lách trần.

| Gói | Mục tiêu production | Hard stop | Tối đa test case mới |
|---|---:|---:|---:|
| A | 70 insertions | 100 insertions | 8 |
| B | 130 insertions | 170 insertions | 14 |
| C | 0 | 0 | 0 |
| D | 380 dòng `install.py` | 460 dòng `install.py` | 12 |

`INSTALL.cmd` tối đa 20 dòng. README public v1 tối đa 120 dòng. LICENSE không tính vào trần.

Chạm hard stop phải dừng trước khi thêm dòng tiếp theo và báo diff thật cho chủ dự án. Không được dùng phần dư của gói này để thêm hành vi cho gói khác.

## 11. Kiểm thử và nghiệm thu

### 11.1 Gói A — tối đa 8 case

Các hành vi phải được phủ gồm:

- PID đổi nhưng cùng project vẫn giữ binding;
- project đổi không dùng binding project cũ;
- binding canonical được đọc/ghi đúng project;
- restored binding hiện chưa xác nhận;
- cursor acknowledgement chuyển sang đã đọc;
- quá 45 giây thành không phản hồi;
- lỗi queue không báo thành công;
- bindings sai schema không wake chéo.

### 11.2 Gói B — tối đa 14 case

Các hành vi phải được phủ gồm:

- thread mới lưu project và `fold` đọc project;
- context/HEAD lấy từ project;
- banner trung tính;
- helper lọc đúng ở GUI, join backlog, list/read/watch/next/pending;
- CLI hướng agent thiếu project bị từ chối, không fallback sang `last_project`;
- đổi project reset selection/presence;
- cancel/invalid folder không đổi state;
- app dùng last project hoặc mở picker lần đầu;
- legacy migration có backup và fail-closed khi không xác định;
- project chưa có thread hiện thông báo giải thích, không để danh sách trống khó hiểu.

### 11.3 Gói C

Không thêm test code. Nghiệm thu bằng inventory/hash trước-sau, xác nhận hai thư mục nguồn đã vắng trước khi bỏ rule `.gitignore`, Git search chứng minh không còn import/reference runtime cũ và full Salework unit tests.

### 11.4 Gói D — tối đa 12 case

Các hành vi phải được phủ gồm:

- copy vào installed path và từ chối self-copy;
- merge Claude settings không phá hook khác;
- Codex marker idempotent;
- shortcut trỏ đúng installed path;
- rerun installer cập nhật đúng bản installed;
- rollback khi lỗi giữa chừng;
- doctor phát hiện cả trạng thái tốt và path hỏng;
- uninstall chỉ gỡ tài sản do TraoDoi sở hữu;
- path có khoảng trắng/Unicode;
- source bị xóa nhưng installed runtime vẫn chạy;
- `INSTALL.cmd` không có BOM, bật code page 65001 và loại được Windows Store stub trước khi thực thi.

Mọi test phải dùng temporary `TRAODOI_HOME`, không được chạm runtime thật.

Nghiệm thu thủ công trên Windows sạch phải nhìn trực tiếp console để xác nhận tiếng Việt có dấu hiển thị đúng; kiểm tra byte hoặc output capture không thay thế bước nhìn bằng mắt này.

## 12. Trình tự và cổng dừng

Thứ tự cố định: **A → C → B → D**.

Cho mỗi gói:

1. Ghi SHA đầu gói.
2. Viết focused test đỏ và lưu output chứng minh lỗi đúng.
3. Implement trong working tree, chưa commit.
4. Chạy focused test và toàn bộ test.
5. Claude review working tree trước commit.
6. Nếu cùng một root cause cần vòng sửa thứ hai, dừng và quay lại thiết kế; không vá tiếp.
7. Khi review sạch và test xanh, tạo đúng một implementation commit cho gói.
8. Dừng thật để chủ dự án kiểm nghiệm và gật trước gói kế tiếp.

Gói A phải được chủ dự án xác nhận không còn phải nhắc Codex. Gói C phải được xác nhận Salework sạch và archive đủ. Chủ dự án đã hoãn thử đổi project thật của Gói B tới lúc sử dụng thực tế/phát hiện lỗi; đây là rủi ro nghiệm thu còn mở nhưng không chặn bắt đầu Gói D. Gói D phải được thử trên một môi trường Windows sạch phù hợp yêu cầu.

Spec commit và implementation-plan commit là tài liệu quy trình riêng, không tính là implementation commit của bốn gói.
