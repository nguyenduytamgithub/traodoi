# Hồ sơ 7 bản vá macOS và đồng bộ idle-loop (2026-11-28)

Tài liệu này ghi nhận đầy đủ **7 bản vá lỗi thực tế trên macOS** và **bản đồng bộ `06388ca` (idle-loop)** đã được vá trực tiếp trên máy MacBook mới (`MacBook-Air-cua-Tam`, `macOS 27.0.1` arm64, user `ndt`) vào lúc `2026-11-28 19:27:08`–`19:29:05`, nhằm **chống ghi đè làm mất bản vá** trong các lần build/cài đặt hoặc cắt nhánh kế tiếp cho cả Windows và MacBook.

---

## 1. Tình trạng hợp nhất và đồng bộ hiện tại (2026-11-28)

| Môi trường / Nhánh | Nội dung | Trạng thái 7 bản vá Mac | Trạng thái `06388ca` (idle-loop) |
|---|---|---|---|
| **Git đã hợp nhất** (`main`, `antigravity/traodoi-4.1.1`, `antigravity/fix-traodoi-idle-loops`, `antigravity/fix-macos-4.1.1`) | **`13c4988` + `06388ca` + 7 bản vá Mac + test (`test_macos_411_fixes.py`, `test_antigravity_three_agent.py`)** | **Đã hợp nhất + có test** | **Đã hợp nhất** |
| **MacBook đang chạy** (`/Users/ndt/Library/Application Support/TraoDoi/app`) | **`13c4988` + toàn bộ `06388ca` + 7 bản vá MacBook** (13 file khớp byte với nhánh hợp nhất) | **Đã vá live** | **Đã đồng bộ khớp byte `06388ca`** |
| **Windows đã cài** (`C:\Users\Admin\AppData\Local\TraoDoi\app\TraoDoi.exe`) | Bản EXE build từ commit `13c4988` | Chưa rebuild từ commit hợp nhất | Chưa rebuild từ commit hợp nhất |

- **Backup trước khi vá trên MacBook**: `/Users/ndt/.traodoi/backups/pre-mac-audit-patch-20261128-192708/app`
- **Lưu ý manifest trên MacBook**: `/Users/ndt/Library/Application Support/TraoDoi/app/install-manifest.json` đã cập nhật SHA-256 cho cả **13 file** sửa đổi (`install_mac.verify_installed(...)` trả `None` / hợp lệ), nhưng trường `source_sha` vẫn giữ nguyên `13c498837e4f47902f0353ffb68a8c2e99f25af3` và `build_id` giữ `13c498837e4f-macos-arm64-source` cho tới lần đóng gói/cài kế tiếp từ nhánh đã hợp nhất.

---

## 2. Chi tiết 7 bản vá MacBook (đã kiểm chứng thực tế trên `macOS 27.0.1` + Python `3.14.10`)

### Lỗi 1 — `install.py`: cấp quyền Antigravity full-loop fail vì dấu cách trong `Application Support`
- **Vị trí**: `install.py` (`antigravity_full_loop_access_grants`, L1011–1043 trên bản đã vá).
- **Lỗi cũ**: từ chối mọi đường dẫn có khoảng trắng (`any(ch.isspace() for ch in tok)`), khiến đường dẫn cài mặc định trên macOS (`/Users/ndt/Library/Application Support/TraoDoi/app/traodoi.py`) luôn thất bại khi sinh grant full-loop.
- **Cách vá**:
  - Windows giữ nguyên nguyên tắc fail-closed với khoảng trắng/ngoặc đơn.
  - POSIX không có khoảng trắng/ngoặc vẫn sinh `command(<rendered>)` như cũ.
  - POSIX có khoảng trắng nhưng không chứa ký tự cấm `_posix_forbidden = set("()'\"|;&`$\r\n\t\x0b\x0c")`: chỉ escape regex metacharacters (`re.sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", rendered)`, **không** thêm `\ ` trước khoảng trắng vì không hợp lệ với Go RE2) và sinh `command(regex:^<escaped> [^;&|`$\r\n]+$)`.
- **Kiểm tra live trên MacBook**: `install.antigravity_full_loop_access_grants(spec, "/tmp", platform_name="posix")` sinh đủ `9` grants, grant đầu là:
  `command(regex:^/Library/Frameworks/Python\.framework/Versions/3\.14/bin/python3 -X utf8 '/Users/ndt/Library/Application Support/TraoDoi/app/traodoi\.py' --home /Users/ndt/\.traodoi join [^;&|`$\r\n]+$)`
- **Lưu ý bắt buộc khi gộp vào Git**:
  1. `test_antigravity_three_agent.py` (quanh `L4572`, subtest `posix_home_space`) hiện đang `assertRaises(InstallError)` đối với đường dẫn POSIX có khoảng trắng — phải cập nhật test này để kiểm tra nhánh `command(regex:...)` mới đối với khoảng trắng hợp lệ và giữ `assertRaises` cho ký tự cấm trong `_posix_forbidden`.
  2. Cần đo thực tế trên Antigravity macOS xem `language_server` có match đúng regex chứa dấu nháy đơn `'...'` quanh `Application Support` khi thực thi lệnh shell hay không; đồng thời cân nhắc chặn thêm `<`, `>` trong character class đuôi `[^;&|`$\r\n]+` nếu CLI không cần chuyển hướng.

### Lỗi 2 — `traodoi.py`: 2 luồng desktop bật Antigravity ghi nhầm `WINDOWS_COMMAND_NOTE` trên macOS
- **Vị trí**: `traodoi.py` (`_antigravity_command_note` L7164–7175; các điểm gọi trong `cmd_view` L6513, `_ensure_antigravity_auto_enabled_desktop` L7209, `cmd_antigravity` L7273).
- **Lỗi cũ**: 2 luồng gọi từ giao diện desktop không truyền `command_note`, khiến `enable_antigravity_for_project` dùng mặc định `WINDOWS_COMMAND_NOTE` (nhắc `powershell.exe -EncodedCommand`) và ghi nhầm vào rule `.agents/plugins/traodoi/rules/AGENTS.md` trên macOS.
- **Cách vá**: thêm `_antigravity_command_note(installer)` trả về `installer.WINDOWS_COMMAND_NOTE` trên Windows và `install_mac.POSIX_COMMAND_NOTE` (kèm chuỗi POSIX dự phòng nếu thiếu `install_mac`) trên macOS/POSIX, truyền vào cả 3 điểm gọi `enable_antigravity_for_project`.

### Lỗi 3 — `traodoi.py`: `Cmd+Q` trên bản cài nguồn macOS bỏ qua bước dọn dẹp `close_view`
- **Vị trí**: `traodoi.py` (`cmd_view`, L5120–5126 và L7040–7041).
- **Lỗi cũ**: trước đó khối `root.protocol('WM_DELETE_WINDOW', ...)` và `root.createcommand('tk::mac::Quit', ...)` bị bó trong `if sys.platform == 'darwin' and (globals().get('__compiled__') or getattr(sys, 'frozen', False))`, và sau khi định nghĩa `close_view` cũng chỉ gắn `WM_DELETE_WINDOW` mà không gắn lại `tk::mac::Quit`. Trên bản cài nguồn Mac, bấm `Cmd+Q` hoặc Quit trên menu Dock đóng thẳng Tk mà không dọn `telegram_bridge`, `touch_app(..., now=0)`, `clear_project_window_owner`, `window_lock`.
- **Cách vá**: mở đăng ký ban đầu cho mọi `sys.platform == 'darwin'`, chỉ giữ `attach_close_handler` cho bản đóng gói/frozen, và gắn `root.createcommand("tk::mac::Quit", close_view)` ngay sau `root.protocol("WM_DELETE_WINDOW", close_view)`.

### Lỗi 4 — `traodoi_mac_autostart.py`: `/usr/bin/lsappinfo info -only pid` đổi định dạng trên `macOS 27.0.1`
- **Vị trí**: `traodoi_mac_autostart.py` (`_front_pid`, L896–905).
- **Lỗi cũ**: chỉ match `re.fullmatch(r'"pid"=([1-9][0-9]*)', text.strip())`. Trên `macOS 27.0.1`, lệnh `/usr/bin/lsappinfo info -only pid ASN:...` trả về block nhiều dòng có dạng `    pid = 3641 !cgsConnection ...`, khiến `_front_pid()` luôn trả `None` và làm hỏng lưu/khôi phục tiêu điểm `Tự Start`.
- **Cách vá**: giữ match cũ làm đường nhanh, thêm fallback `re.findall(r'(?m)^\s*pid\s*=\s*([1-9][0-9]*)(?:\s|$)', text)` và chỉ trả PID khi `len(matches) == 1`.
- **Kiểm tra live trên MacBook**: `/usr/bin/lsappinfo front` -> `'ASN:0x0-0x16b16b:'`; `lsappinfo info -only pid` trả block nhiều dòng với `pid = 3641 !cgsConnection ...`; parser cũ `m1=False`, parser mới `m2=['3641']`.

### Lỗi 5 — `traodoi_autonomy.py`: đọc argv tiến trình trên macOS bằng `ps` + `shlex.split` làm đứt đường dẫn chứa dấu cách
- **Vị trí**: `traodoi_autonomy.py` (`_read_process_command`, L659–666).
- **Lỗi cũ**: trên macOS chạy `/bin/ps -ww -o command= -p <pid>` rồi `shlex.split()`. Vì `ps` in argv thô không quote dấu cách, `/Users/ndt/Library/Application Support/TraoDoi/app/traodoi.py` bị tách đôi thành `.../Application` và `Support/TraoDoi/...`, làm sai bước đối chiếu tiến trình listener/app.
- **Cách vá**: trên `sys.platform == "darwin"`, ưu tiên đọc trực tiếp vector argv nguyên vẹn từ kernel qua `MacBackend(Path.home() / ".traodoi").raw_command(int(pid))` (`sysctl CTL_KERN / KERN_PROCARGS2`), chỉ fallback sang `/bin/ps` nếu lỗi.

### Lỗi 6 — `install_mac_app.py`: ngưỡng phiên bản cũ `> (4, 0, 9)` chặn nâng cấp nguồn `4.1.1` lên `.app` bundle
- **Vị trí**: `install_mac_app.py` (`_legacy_current`, L155).
- **Lỗi cũ**: kiểm tra `if version_tuple(metadata['version']) > (4, 0, 9): raise ValueError('source version')`. Khi cài nguồn `4.1.1` trước, trình cài `.app` bundle sau này sẽ từ chối nâng cấp in-place.
- **Cách vá**: đổi sang `if version_tuple(metadata['version']) > version_tuple(VERSION):`.

### Lỗi 7 — 5 file gọi `plistlib.load` / `plistlib.loads` thiếu bắt `xml.parsers.expat.ExpatError` (và `InvalidFileException`)
- **Vị trí**:
  - `install_mac.py`: L14 (import `ExpatError`), L153 (`except (..., ExpatError)`).
  - `install_mac_app.py`: L8 (import `ExpatError`), L180 (`except (..., ExpatError)`).
  - `traodoi_codex_queue.py`: L18 (import `ExpatError`), L44 (`except (..., ExpatError)`).
  - `traodoi_mac_autostart.py`: `_console()` (L248 import, L253 thêm `plistlib.InvalidFileException, ExpatError`), `AX.__init__()` (L825 import, L829 thêm `plistlib.InvalidFileException, ExpatError`).
  - `traodoi_mac_bundle.py`: L7 (import `ExpatError`), L139 (`except (..., ExpatError)`).
- **Kiểm tra live trên Python 3.14.10 Mac**: `plistlib.loads(b"<plist><broken")` ném `xml.parsers.expat.ExpatError` (`isinstance(..., ValueError) == False`, `isinstance(..., plistlib.InvalidFileException) == False`), nên nếu plist XML hỏng, app có thể crash thay vì fail-closed có kiểm soát.

---

## 3. Bảng hash SHA-256 của 13 file đã sửa trong `install-manifest.json` trên MacBook

| File | SHA-256 trước khi vá (`13c4988`) | SHA-256 sau khi vá trên MacBook (`19:29`) | Nguồn trên MacBook |
|---|---|---|---|
| `traodoi.py` | `9808becaeb8d8f80d7b0cd27aff0fb531788109a563486de1dba214ec009ab53` | `2a2afab3bec6d47e1b048155b842a32273519e093c2b2b23fb158b4f9b8234b9` | `06388ca` + Lỗi 2 + Lỗi 3 |
| `traodoi_antigravity.py` | `9672ff452c8e3e07a8f89bb0c0828abdc28bdd6b19a20bf5d1b61cdb26099ab2` | `d653aab350771236a64de7d207c19424ce16a16a8a5d0caed6b417261c171d60` | Khớp byte `06388ca` |
| `traodoi_audit_dispatch.py` | `f21edfde9f3b5a5e2a48aeb2748853f4dddfb0b4656ff81855fc4203fc3567b5` | `24e4977b2d0d76ceadf63211f0ab88d31e1fd370a028dc35f20d3241999439c2` | Khớp byte `06388ca` |
| `traodoi_bridge.py` | `cf32a20a78c5fee6cf72cc3fc7dcb0700ea518b9c1b3ef0044bda8e46966d911` | `2e2e6355650e4feaff0cb89487a11b597a72967e4ce658e94d3f1e611caed165` | Khớp byte `06388ca` |
| `traodoi_telegram.py` | `1a1ed2826aefe4b70170354bb3a5a0ea90b134e5b0cd4188426c3276b04c0926` | `8601e2af78fc835f6662bb30b86a4ad8e617dcbe8b7bf15f50061bd64326f5fc` | Khớp byte `06388ca` |
| `traodoi_telegram_ui.py` | `f57f263ae4b9eb99a3ee7a14e0a461541a35a5d2774f66c5acc78c2de44e1724` | `fadfd370f9dcada8d56914dcb5b729abef4a8f4a013d8c185954893e4379301c` | Khớp byte `06388ca` |
| `install.py` | `adf45bb4c70f18809774f121cafbca66768d4f48abdd05d61172889749e75489` | `cb57ab2773636bcddb6d9e6f2e2d04444d893fecdd0d21826150bb2b46720930` | Lỗi 1 |
| `traodoi_autonomy.py` | `ccacfaba002c73ce36a0bceab773794c43694c6bd5e6ce7aeee161901893644e` | `71f4c293ffc2fd69d3df62e86250d45539f06d12a696df64ab3648615cfdc431` | Lỗi 5 |
| `traodoi_mac_autostart.py` | `21d68bf2bf21894cb4b7fbf774540a7137893936f401ccebe5ec9989647f9efb` | `6ba96e150157eb30657b5f47dcf607de76a413a8056aa41cdb461eaadcfa5637` | Lỗi 4 + Lỗi 7 |
| `install_mac.py` | `9bed947b9a6d2d6a751f382882335a7c03321bc46b2f959d45b189824e058911` | `cc7eba1b24944b85fdd8136051b638e252c1e057ffebaa65742dda86efe0a884` | Lỗi 7 |
| `install_mac_app.py` | `0d808a6501e19d3c4802131adb7271405dc3f7b2a1ae37a38a4edd60bdfc211f` | `da5a0c9fdd6dcc0deeab3df4340ef5abad6949019653c3a46daa634f2b115917` | Lỗi 6 + Lỗi 7 |
| `traodoi_codex_queue.py` | `bc47604057c46ed5395c0d7da06b6ea833a028e80f7f4a3e659ec5753dce9e52` | `e55f4ed54927a5a36648826d83c0c359e8a96ec5deec531b24754b3097035343` | Lỗi 7 |
| `traodoi_mac_bundle.py` | `5455d82e853ced055d13d3815c4dc58206a3660c2cfb29adafe7a512b25b1016` | `dd059401c53d4aa81feee682d135bff3b16c4764ffc105ef1f544fa60099fe4f` | Lỗi 7 |

---

## 4. Toàn bộ Unified Diff của 7 bản vá MacBook (so với `06388ca`)

```diff
--- 06388ca/traodoi.py
+++ mac/traodoi.py
@@ -5117,12 +5117,13 @@
                  "window_executable": None,
                  "last_owner_touch_at": -1e9, "last_owner_project": None,
                  "last_app_touch_at": -1e9, "last_app_project": None}
-    if sys.platform == 'darwin' and (globals().get('__compiled__') or getattr(sys, 'frozen', False)):
-        from traodoi_mac_install_session import attach_close_handler
+    if sys.platform == 'darwin':
         root.protocol('WM_DELETE_WINDOW', root.destroy)
         root.createcommand('tk::mac::Quit', lambda: root.tk.call(root.protocol('WM_DELETE_WINDOW')))
-        attach_close_handler(root, BUS, lambda: read_project_window_owner(
-            bridge_paths, state_ref['project']) if state_ref.get('project') else None)
+        if globals().get('__compiled__') or getattr(sys, 'frozen', False):
+            from traodoi_mac_install_session import attach_close_handler
+            attach_close_handler(root, BUS, lambda: read_project_window_owner(
+                bridge_paths, state_ref['project']) if state_ref.get('project') else None)
     try:
         project = resolve_view_project(bridge_paths, args.project, lambda:
             filedialog.askdirectory(parent=root, title="Chọn dự án"))
@@ -6509,6 +6510,7 @@
                         wait_timeout=30.0,
                         cancel_event=cancel_ev,
                         source='desktop',
+                        command_note=_antigravity_command_note(installer),
                     )
                     err = None
                 except Exception as exc:
@@ -7035,6 +7037,8 @@
         root.destroy()
 
     root.protocol("WM_DELETE_WINDOW", close_view)
+    if sys.platform == "darwin":
+        root.createcommand("tk::mac::Quit", close_view)
     # Áp nền tối sau khi mọi widget (kể cả Telegram ở đầu cửa sổ) đã được tạo.
     if resolve_theme(view_prefs["value"]["theme"], system_dark=system_dark) == "dark":
         set_theme("dark", save=False)
@@ -7157,6 +7161,20 @@
     )
 
 
+def _antigravity_command_note(installer):
+    if os.name == "nt":
+        return installer.WINDOWS_COMMAND_NOTE
+    try:
+        import install_mac
+        return install_mac.POSIX_COMMAND_NOTE
+    except ImportError:
+        return (
+            "On macOS/POSIX, every generated action is one POSIX shell command whose paths are "
+            "already quoted. Run it unchanged once in your shell. Do not re-quote it, edit paths "
+            "or flags, or insert message text into shell source."
+        )
+
+
 def _ensure_antigravity_auto_enabled_desktop(args, project, *, config_dir=None, wait_timeout=30.0,
                                              poll_interval=0.5, readiness_fn=None, sleep_fn=time.sleep,
                                              cancel_event=None):
@@ -7188,6 +7206,7 @@
             sleep_fn=sleep_fn,
             cancel_event=cancel_event,
             source="desktop",
+            command_note=_antigravity_command_note(installer),
         )
     except installer.InstallError as exc:
         raise ValueError(f"Tự bật Antigravity thất bại: {exc}") from exc
@@ -7251,9 +7270,7 @@
         print(json.dumps(res, ensure_ascii=False))
         return 0
     cmd = _antigravity_command_spec(args)
-    note = installer.WINDOWS_COMMAND_NOTE if os.name == "nt" else (
-        "On macOS/POSIX, run the generated command unchanged once in your shell."
-    )
+    note = _antigravity_command_note(installer)
     if enable_project:
         res = installer.enable_antigravity_for_project(
             cmd,
```

```diff
--- 06388ca/install.py
+++ mac/install.py
@@ -1011,22 +1011,36 @@
 
     home_str = str(command.home)
     grants = []
+    _posix_forbidden = set("()'\"|;&`$\r\n\t\x0b\x0c")
     for subcmd in ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS:
         parts = [*cli_prefix, "--home", home_str, subcmd]
         rendered = _antigravity_cli_command(parts, platform_name=platform_name)
-        if (not rendered
-                or rendered != " ".join(parts)
-                or any(any(ch.isspace() for ch in tok) or "(" in tok or ")" in tok for tok in parts)):
-            _fail(
-                f"Không thể sinh grant cho lệnh TraoDoi '{subcmd}' vì đường dẫn chứa khoảng trắng hoặc ký tự cần trích dẫn/ngoặc",
-                "dùng đường dẫn cài đặt/Python/TRAODOI_HOME không có khoảng trắng hoặc ngoặc; không tự nới sang regex rộng",
-            )
         if is_windows:
+            if (not rendered
+                    or rendered != " ".join(parts)
+                    or any(any(ch.isspace() for ch in tok) or "(" in tok or ")" in tok for tok in parts)):
+                _fail(
+                    f"Không thể sinh grant cho lệnh TraoDoi '{subcmd}' vì đường dẫn chứa khoảng trắng hoặc ký tự cần trích dẫn/ngoặc",
+                    "dùng đường dẫn cài đặt/Python/TRAODOI_HOME không có khoảng trắng hoặc ngoặc; không tự nới sang regex rộng",
+                )
             pattern = " ".join(re.escape(tok) for tok in parts) + r" [^;&|\r\n]+"
             grants.append(f"command(regex:{pattern})")
+        elif (rendered
+                and rendered == " ".join(parts)
+                and not any(any(ch.isspace() for ch in tok) or "(" in tok or ")" in tok for tok in parts)):
+            grants.append(f"command({rendered})")
         else:
-            # macOS/POSIX: chưa đo native trên Mac; giữ tiền tố nguyên văn, không tự đoán.
-            grants.append(f"command({rendered})")
+            if (not rendered
+                    or any(not tok or not tok.isprintable() or any(ch in _posix_forbidden for ch in tok)
+                           for tok in parts)):
+                _fail(
+                    f"Không thể sinh grant cho lệnh TraoDoi '{subcmd}' vì đường dẫn chứa khoảng trắng hoặc ký tự cần trích dẫn/ngoặc",
+                    "dùng đường dẫn cài đặt/Python/TRAODOI_HOME không có khoảng trắng hoặc ngoặc; không tự nới sang regex rộng",
+                )
+            # Escape regex metacharacters only (never backslash-space, which is invalid in Go RE2).
+            escaped = re.sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", rendered)
+            pattern = "^" + escaped + r" [^;&|`$\r\n]+$"
+            grants.append(f"command(regex:{pattern})")
 
     resolved_home = str(Path(command.home).resolve()) if (os.name == "nt") == is_windows else home_str
     sep = "\\" if is_windows else "/"
```

```diff
--- 06388ca/install_mac.py
+++ mac/install_mac.py
@@ -11,6 +11,7 @@
 import os
 from pathlib import Path, PurePosixPath
 import plistlib
+from xml.parsers.expat import ExpatError
 import shlex
 import shutil
 import subprocess
@@ -149,7 +150,7 @@
     try:
         with (Path(path) / "Contents" / "Info.plist").open("rb") as stream:
             return plistlib.load(stream).get("CFBundleIdentifier") == BUNDLE_ID
-    except (OSError, ValueError, plistlib.InvalidFileException):
+    except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
         return False
 
 
--- 06388ca/install_mac_app.py
+++ mac/install_mac_app.py
@@ -5,6 +5,7 @@
 from pathlib import Path, PurePosixPath
 import platform
 import plistlib
+from xml.parsers.expat import ExpatError
 import queue
 import re
 import secrets
@@ -151,7 +152,7 @@
     try:
         _unredirected(app)
         metadata = json.loads((app/'install-manifest.json').read_text('utf-8'))
-        if version_tuple(metadata['version']) > (4, 0, 9):
+        if version_tuple(metadata['version']) > version_tuple(VERSION):
             raise ValueError('source version')
         files = metadata['files']
         if not isinstance(files, dict) or 'traodoi.py' not in files or not files:
@@ -176,7 +177,7 @@
         if not image.is_file():
             raise ValueError('legacy Python image')
         return dict(python=legacy.PYTHON, image=image, script=script, source_manifest=metadata)
-    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException) as error:
+    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException, ExpatError) as error:
         raise InstallError('Ứng dụng hiện có không phải bundle hoặc launcher nguồn đã xác minh') from error
 
 
--- 06388ca/traodoi_autonomy.py
+++ mac/traodoi_autonomy.py
@@ -656,6 +656,14 @@
         if os.name == "nt":
             from traodoi_install_session import WindowsBackend
             return WindowsBackend().command(int(pid))
+        if sys.platform == "darwin":
+            try:
+                from traodoi_mac_install_session import MacBackend
+                argv = MacBackend(Path.home() / ".traodoi").raw_command(int(pid))
+                if argv:
+                    return list(argv)
+            except (OSError, ValueError, RuntimeError, ImportError):
+                pass
         import shlex
         import subprocess
         result = subprocess.run(
--- 06388ca/traodoi_codex_queue.py
+++ mac/traodoi_codex_queue.py
@@ -15,6 +15,7 @@
 import time
 import uuid
 from pathlib import Path
+from xml.parsers.expat import ExpatError
 
 from traodoi_bridge import write_mapping_atomic
 
@@ -40,7 +41,7 @@
         bundle = binary.parent.parent.parent
         try:
             info = plistlib.loads((bundle / 'Contents/Info.plist').read_bytes())
-        except (OSError, ValueError, plistlib.InvalidFileException):
+        except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
             continue
         if (info.get('CFBundleIdentifier') == 'com.openai.codex'
                 and info.get('CFBundleExecutable') == binary.name):
--- 06388ca/traodoi_mac_autostart.py
+++ mac/traodoi_mac_autostart.py
@@ -245,11 +245,12 @@
 
 def _console():
     import plistlib
+    from xml.parsers.expat import ExpatError
     try:
         result = subprocess.run(['/usr/sbin/ioreg', '-n', 'Root', '-d1', '-a'],
             capture_output=True, timeout=3)
         return result.returncode == 0 and console_unlocked(plistlib.loads(result.stdout), os.getuid())
-    except (OSError, ValueError, subprocess.SubprocessError):
+    except (OSError, ValueError, subprocess.SubprocessError, plistlib.InvalidFileException, ExpatError):
         return False
 
 
@@ -821,10 +822,11 @@
         self.ax.AXUIElementSetMessagingTimeout(self.system, ctypes.c_float(1))
         self.app, self.build = None, None
         import plistlib
+        from xml.parsers.expat import ExpatError
         try:
             info = plistlib.loads(Path('/Applications/Claude.app/Contents/Info.plist').read_bytes())
             self.build = str(info.get('CFBundleVersion') or info.get('CFBundleShortVersionString') or '')
-        except (OSError,ValueError):
+        except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
             pass
 
     def __enter__(self): return self
@@ -894,8 +896,14 @@
                 return None
             info = subprocess.run(['/usr/bin/lsappinfo','info','-only','pid',name],
                 capture_output=True,text=True,timeout=3)
-            match = re.fullmatch(r'"pid"=([1-9][0-9]*)',(info.stdout or '').strip())
-            return int(match[1]) if not info.returncode and match else None
+            if info.returncode:
+                return None
+            text = info.stdout or ''
+            match = re.fullmatch(r'"pid"=([1-9][0-9]*)',text.strip())
+            if match:
+                return int(match[1])
+            matches = re.findall(r'(?m)^\s*pid\s*=\s*([1-9][0-9]*)(?:\s|$)',text)
+            return int(matches[0]) if len(matches) == 1 else None
         except (OSError,ValueError,subprocess.SubprocessError):
             return None
 
--- 06388ca/traodoi_mac_bundle.py
+++ mac/traodoi_mac_bundle.py
@@ -4,6 +4,7 @@
 import os
 from pathlib import Path, PurePosixPath
 import plistlib
+from xml.parsers.expat import ExpatError
 import re
 import stat
 import subprocess
@@ -135,7 +136,7 @@
         tree = inventory(bundle, declared_links=info['symlinks'])
         if EXECUTABLE not in tree['files']:
             raise ValueError('native executable')
-    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException) as error:
+    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException, ExpatError) as error:
         raise BundleError('Metadata/cây ứng dụng không hợp lệ') from error
     verify_signature(bundle, info['signing_certificate_sha1'])
     manifest = {key: info[key] for key in ('schema', 'product', 'version', 'source_sha',
```

---

## 5. Quy trình bắt buộc trước lần build/cài kế tiếp (Windows & MacBook)

1. Luôn cắt nhánh/build từ **`main` (hoặc `antigravity/traodoi-4.1.1`) đã hợp nhất** gồm `13c4988` + `06388ca` + 7 bản vá MacBook + `test_macos_411_fixes.py` + `test_antigravity_three_agent.py`. Tuyệt đối không build/cài đè lại từ nhánh cũ `claude/telegram-mirror` hay commit `13c4988` rời.
2. Trước khi đóng gói bản phát hành mới, chạy kiểm thử đầy đủ trên cả Windows và MacBook và đo thực tế regex `install.py` trên Antigravity macOS.
3. Build lại từ **cùng 1 commit thống nhất** rồi cài đồng bộ cho cả Windows (`TraoDoi-Setup.exe`) và MacBook (`TraoDoi-...-macOS-arm64.zip` / `INSTALL-MAC.command`) để hai máy cập nhật cùng `source_sha`.
