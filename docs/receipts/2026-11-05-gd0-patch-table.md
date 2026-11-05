# GĐ0 — Bảng vá hợp nhất nguồn (CHỐT 20261105-2045-chao-nhe:29)

Mốc nguồn Windows: nhánh `claude/gd0-windows-328` (worktree riêng `.worktrees/gd0-windows` trên máy chính). Phần Mac (dòng `e2785e8`) do Codex nhập ở checkout riêng của Codex rồi bổ sung bảng này.

## Vá đưa vào

| Commit | Cha | Nguồn | Nội dung | Quyết định | Bằng chứng |
|---|---|---|---|---|---|
| `92d2597` | `dd4f56a` | máy phụ 1 | Nhập nguồn 2.2.6 chưa commit của máy chính | GIỮ, làm mốc | 232/232 tệp của `.worktrees/claude-226` khớp nội dung với `92d2597` (73 trùng byte, 159 chỉ khác CRLF/LF, 0 lệch nội dung, 0 tệp thừa/thiếu); 110 tệp `.py`. Blob trong repo đều LF (`crlf_blobs=0`), `dd4f56a..92d2597` = 39 tệp đổi thật. |
| `a7e14d7` | `92d2597` | máy phụ 1 | TraoDoi bỏ listener SessionStart; `--listen` cũ vẫn được nhận là owned nên cài lại sẽ gỡ; SessionStart `--listen` còn sót chỉ kiểm một lần (timeout 0); Stop giữ asyncRewake | GIỮ (một lần) | Nhánh tách từ `a7e14d7`; `install.py:178-184`, `traodoi.py:2673-2678` |
| `adbd81f` | `dd4f56a` | máy chính | Ngân sách khởi động worker Telegram hết hạn sau cooldown | GIỮ | Merge `e835a78`; chỉ đổi `traodoi_telegram_ui.py`, `test_telegram_setup.py` |
| `142192e`…`b1cd3a0` | `cfb370b` | máy chính, GitHub `claude/telegram-mirror` | Toàn bộ dòng ClaudeTele | GIỮ đầy đủ | Từ `cfb370b` dòng này chỉ thêm `claude_tele/` (3 tệp), không đổi tệp TraoDoi nào |
| `db59c6f` | `b1cd3a0` | máy phụ 1 | ClaudeTele bỏ listener SessionStart | GIỮ | Merge `ClaudeTele line` cùng `b1cd3a0`; test ClaudeTele 57/57 |

## Vá loại hoặc đã được thay thế

| Đối tượng | Quyết định | Lý do / bằng chứng |
|---|---|---|
| `2a229e3` (máy phụ 1, cha `dd4f56a`) | LOẠI — trùng | Cùng hướng vá với `a7e14d7` nhưng trên nền cũ; `git merge-base --is-ancestor 2a229e3 HEAD` = NO |
| Worktree Codex máy chính `codex/traodoi-review-compose-fix` (28 tệp dirty) | THAY THẾ bởi 2.2.6 | `VERSION = "2.2.4"`, sửa lúc 2026-10-19; 18 tệp trùng `92d2597`, 10 tệp là bản 2.2.4 cũ hơn; mục `## 2.2.4` của CHANGELOG có nguyên văn trong CHANGELOG 2.2.6. Giữ nguyên dirty, không sửa. |
| `.worktrees/multiproject-225` (106 tệp dirty) | THAY THẾ bởi 2.2.6 | `VERSION = "2.2.5"`; 101 tệp trùng `92d2597`, 5 tệp là bản 2.2.5; mục `## 2.2.5` có nguyên văn trong CHANGELOG 2.2.6. Giữ nguyên dirty. |
| Checkout chính máy phụ 1 (97 tệp dirty) | THAY THẾ bởi 2.2.6 | `VERSION = "2.2.4"`; `traodoi.py` cùng SHA256 (LF) `1854bc2d…` với bản 2.2.4 WIP ở worktree Codex máy chính; 86 tệp trùng `92d2597`. Giữ nguyên dirty. |
| `.worktrees/claude-226` (107 tệp dirty) | ĐÃ NHẬP qua `92d2597` | Xem dòng `92d2597` ở trên. Giữ nguyên dirty. |
| Checkout chính máy chính (`claude/telegram-mirror`): `docs/TECHNICAL-VERSIONING.md`, `docs/superpowers/plans/2026-10-02-telegram-v2.md` chưa track | NGOÀI PHẠM VI vá | Tài liệu, không phải vá runtime; giữ nguyên. |

## Kiểm thử trên mốc Windows

Chạy trên mốc mã `010b45a4b81689f880692250cc385076cd1b6aa8`, Python 3.14.5 của toolchain build (`D:\TraoDoi-Build-20260911\tools\py314`). Commit sau mốc này chỉ thêm tệp tài liệu này; không test nào đọc `docs/receipts`.

- `claude_tele/test_claude_tele.py`: 57 test, OK (55 cũ + 2 của `db59c6f`).
- Full suite TraoDoi `python -B -m unittest discover -p 'test_*.py'`: **927 test / 786,8 giây, OK, 5 skip** (symlink không được Windows cấp quyền, như các lần trước), exit 0.

Đây là mức kiểm nguồn trên Windows. Chưa build, chưa cài; phần Mac và bản 3.2.8 kiểm sau khi Codex hợp nhất.
