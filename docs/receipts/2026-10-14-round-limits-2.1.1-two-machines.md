# TraoDoi 2.1.1 — bỏ trần lượt và cài hai máy

Hoàn tất 14/10/2026, giờ Việt Nam. Chủ yêu cầu trực tiếp bỏ hẳn logic ba lượt, rà các chỗ chặn liên quan, test/build và cài máy chính cùng Máy phụ 1. Không push/phát hành công khai; không sửa lịch sử thật hoặc dùng `--bind` trên dữ liệu thật.

## Nguyên nhân và bản sửa

Baseline `d214ce739c445185aafbbf428dd9f8ee0a2fe99b` đã bỏ trần riêng trong Discussion, nhưng luồng cho phép phản biện cũ vẫn kiểm `max_rounds` trong `reply_status`, compose và POST. POST còn tự ghi `awaiting_decision` khi cả hai bên chạm trần; GUI/Telegram và tài liệu vẫn có nút/lệnh thêm ba lượt.

Source bản cài: **`d7cf4802ccfb4861030ab4c62dbd2c6d2405f1d0`**, nhánh `codex/remove-round-limit`.

- `traodoi.py:768`, `:879`, `:1205`: bỏ toàn bộ so sánh lượt với trần và chuyển tự động sang chờ CHỐT. Chủ cho phép trao đổi thì không có trần số lượt, kể cả luồng legacy.
- `traodoi.py:680`: đọc tiếp lịch sử cũ bằng cách bỏ qua riêng sự kiện auto-limit có reason chính xác `het vong phan bien`. Không viết lại log. Các trường `max_rounds` cũ chỉ là dữ liệu lịch sử, kể cả giá trị không còn hợp lệ cũng không chặn đọc/gửi.
- `traodoi.py:716`: đóng việc và CHỐT của chủ thu hồi quyền phản biện legacy; mở lại không hồi sinh quyền cũ. Review độc lập phát hiện hai trường hợp này trước khi phát hành; đã có test RED/GREEN riêng. Lệnh cho phép mới vẫn mở lại trao đổi.
- `traodoi.py:312`, `:2466`, `traodoi_telegram.py:148`, `traodoi_owner.py:141`: bỏ nút thêm lượt trên desktop/Telegram và thông báo hết vòng. Lệnh/tham số CLI cũ được giữ làm tương thích không có tác dụng giới hạn; extend không ghi sự kiện. Callback Telegram cũ bị từ chối bằng thông báo không còn cần thêm lượt.
- Đồng thuận không tự kết thúc Discussion. Giữ nguyên CHỐT, phân công, review/rework, chủ dừng/đóng, snapshot và chống gửi trùng. Một lượt compose chủ động được làm mới bởi tin ngoài vẫn là quy tắc chống tự lặp, không phải trần thảo luận.

Rà lịch sử thật chỉ đọc: máy chính 17 thread, 41 trường giới hạn lịch sử, một auto-limit; máy phụ một thread, một trường giới hạn, không có auto-limit. Không chỉnh các tệp này để áp dụng policy mới.

## Bằng chứng test và build

| Kiểm tra | Kết quả |
|---|---|
| Baseline Discussion/compose | 23 test đạt |
| RED | Các ca mới thất bại đúng ở cap/auto-await/nhãn và nút Telegram; close/reopen và compose mới sau CHỐT cũng có RED riêng |
| Targeted cuối | 50 + 99 test đạt |
| Review độc lập | Hai finding đã sửa; 4 regression kiểm lại đạt; không còn finding trọng yếu trong diff đã rà |
| Full suite | `python -B -m unittest discover -v`: **812 test / 464,828 giây**, 807 đạt, 5 skip vì Windows không cấp quyền tạo symlink, exit 0 |
| EXE trao đổi | `accept_unlimited_exe.py`: **17 test / 32,601 giây**, đạt; có 8 lượt mỗi bên, join/generated POST, compose, lịch sử cũ, owner boundaries và chống replay |
| EXE hook | `accept_missed_claude_exe.py`: **10/10 ca đạt**, gồm app tắt/bật, delayed human, scheduled/identity guard và worktree diagnostics |
| EXE đính kèm/GUI | `accept_attachments_exe.py`: đạt; Claude/Codex nhận path/hash, bản sao độc lập, GUI thật refresh lịch sử và heartbeat; `source_dirty=false`, SHA đúng source trên |

Build bằng Python 3.14.5, Nuitka 4.2.1, Zig 0.16.0, NSIS 3.12 hiện có. Hai lần khởi động build đầu thiếu biến cache/PATH của toolchain; đã xác định đúng tài nguyên trên D rồi build thành công, không sửa source hoặc nâng công cụ. Khi build lại, đặt biến chỉ trong tiến trình:

```powershell
$env:NUITKA_CACHE_DIR='D:\TraoDoi-Build-20260911\nuitka-cache'
$env:PATH='D:\TraoDoi-Build-20260911\tools\py314\Lib\site-packages\ziglang;D:\TraoDoi-Build-20260911\tools\py314\Scripts;'+$env:PATH
& 'D:\TraoDoi-Build-20260911\tools\py314\Scripts\python.exe' -B build_exe.py --makensis 'D:\TraoDoi-Build-20260911\tools\nsis-3.12-portable\nsis-3.12\makensis.exe'
```

- Build ID: **`f2374aeeeccb198e9c0cfdab`**.
- Setup: `dist/exe/TraoDoi-Setup.exe`, 11.802.218 byte.
- Setup SHA-256: **`1196f3b01cc750bd90bb3597dc085b1eeff7ea91c28cc9abcd974dd6658eaca3`**.
- Receipt đóng gói: `dist/exe/TraoDoi-Setup.build.json`; log cuối `.local-test/round-limit-build-ready.log`.

## Cài đặt và xác minh

Cả hai máy nâng từ 2.1.0 / `7900d16f542c6897e980a7e9` lên cùng 2.1.1/build/SHA trên. Runtime: `C:\Users\Admin\AppData\Local\TraoDoi\app`.

| Chỉ tiêu | Máy chính | Máy phụ 1 |
|---|---|---|
| Host | DESKTOP-KGCHMET | DESKTOP-TJU00GG / SSH may-phu-1 |
| Setup và verify CLI/GUI | cả ba exit 0 | cả ba exit 0 |
| Manifest | 954 tệp | 954 tệp |
| GUI mới | PID 45588, session 1 | PID 26544, session 5 |
| Dự án | salework-auto | tangthunhap |
| Xác minh lúc | 20:09:53 | 20:11:19 |
| Heartbeat khi kiểm | 1,22 giây | 1,44 giây |
| Dữ liệu được đối chiếu | 22 tệp nguyên vẹn | 5 tệp nguyên vẹn |
| Lỗi GUI mới | không | không |
| Backup dưới staging | backup-20261014-200913 | backup-20261014-201029 |

Staging trên mỗi máy: `C:\Users\Admin\Downloads\TraoDoi-2.1.1-20261014`. Có Setup, release.json, installed.json, verification.json, helper và backup runtime/dữ liệu. SHA được đối chiếu trước khi chạy trên mỗi host. Chỉ đóng GUI bình thường và dừng worker Telegram thuộc đúng app; mở lại đúng dự án/kênh. Không đóng Claude/Codex.

Lịch sử, attachment, cấu hình, binding và preferences được đối chiếu; lần này không có append đồng thời. Claude settings ngoài TraoDoi và Codex AGENTS ngoài bridge giữ nguyên. Hash `.codex/config.toml`, `.claude/CLAUDE.md` và cấu hình MCP user Claude giữ nguyên, bao gồm tích hợp CodeGraph/Superpowers. Có đúng một Codex bridge và bốn nhóm hook Claude (SessionStart 2, Stop/UserPromptSubmit/PreToolUse mỗi nhóm 1).

Máy phụ dùng tác vụ tạm Interactive/Limited trong phiên Admin đã đăng nhập, exit 0; `TraoDoi-Upgrade-2.1.1-20261014` đã xóa lúc 20:12:23. Receipt sao về `.local-test/install-2.1.1/{main,may-phu-1}`; backup dữ liệu riêng không chuyển khỏi host.

Hook cũ PID 29688 trên máy phụ được giữ. Review source xác minh đường wake không chứa cap, các hàm không đổi từ baseline; join/read/post tiếp theo mở launcher mới cùng đường dẫn. Không tạo prompt giả hoặc rebind để ép thay hook.

## Giới hạn nghiệm thu

Đã xác minh source, EXE, runtime đã cài, GUI và heartbeat trên hai máy. Các test hội thoại dùng home cô lập; không gửi tin thật vào kênh người dùng, không tuyên bố đã chứng kiến một cuộc đối thoại Claude/Codex thật vượt ba lượt sau cài. Không cần cài lại: hai máy hiện đã chạy bản mới. Nếu cần phục hồi, giữ nguyên backup tại staging và dùng quy trình rollback có kiểm tra; không chép đè dữ liệu hiện tại từ bản cũ.
