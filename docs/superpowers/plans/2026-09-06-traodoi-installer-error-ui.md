# Actionable TraoDoi Installer Errors Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the one-file Windows Setup show the exact Vietnamese `InstallError` once in interactive mode while keeping `/S` completely non-interactive and avoiding a console window.

**Architecture:** `install.py` remains the single source of installer diagnostics. `traodoi_exe.py` adds one UI-only internal command that gives the Python Unicode message directly to Win32 `MessageBoxW`; `TraoDoi.nsi` uses `nsExec::Exec` only to transport an exit code and chooses the UI or silent helper command before launch.

**Tech Stack:** Python 3.14, `ctypes`/Win32 User32, `unittest`, Nuitka 4.2.1, NSIS 3.12 and `nsExec`.

---

## File structure

- Modify `traodoi_exe.py`: own the internal UI install command, HWND validation, and `MessageBoxW` boundary. It must not duplicate or reinterpret `InstallError` messages.
- Modify `TraoDoi.nsi`: choose interactive versus silent helper command, consume the `nsExec` return value, prevent duplicate dialogs, and print the embedded prerequisite.
- Modify `test_traodoi_exe.py`: lock the Python command contract, Win32 wide-character call, NSIS control flow, silent-mode behavior, and prerequisite text.
- Regenerate but do not commit `build/exe/**` and `dist/exe/TraoDoi-Setup.exe`: use them only for real executable acceptance evidence.

### Task 1: Add the UI-only helper command at the Python boundary

**Files:**
- Modify: `test_traodoi_exe.py:748-765`
- Modify: `traodoi_exe.py:139-167,221-237`

- [ ] **Step 1: Write failing tests for exact error delivery and silent isolation**

Extend `ExeInstallTransactionTests.test_hidden_commands_have_stable_success_and_failure_boundaries` only for its existing success assertions, then add focused methods so each failure has one reason:

```python
    def test_ui_install_command_shows_exact_dynamic_unicode_error(self):
        import install as installer

        message = "Đích cấu hình vừa thay đổi: C:\\Dữ liệu\\AGENTS.md. Cách xử lý: giữ sửa đổi mới."
        with patch.object(
            installer, "install_exe", side_effect=installer.InstallError(message),
        ), patch.object(
            self.traodoi_exe, "_show_install_error_dialog", return_value=True,
        ) as show_error:
            result = self.traodoi_exe.main(
                ["--exe-install-ui", str(self.payload), "4660"],
            )

        self.assertEqual(1, result)
        show_error.assert_called_once_with(message, "4660")

    def test_ui_install_command_requests_nsis_fallback_when_dialog_fails(self):
        import install as installer

        with patch.object(
            installer, "install_exe", side_effect=installer.InstallError("lỗi động"),
        ), patch.object(
            self.traodoi_exe, "_show_install_error_dialog", return_value=False,
        ) as show_error:
            result = self.traodoi_exe.main(
                ["--exe-install-ui", str(self.payload), "4660"],
            )

        self.assertEqual(2, result)
        show_error.assert_called_once_with("lỗi động", "4660")

    def test_silent_install_command_never_calls_ui_presenter(self):
        import install as installer

        with patch.object(
            installer, "install_exe", side_effect=installer.InstallError("không có Codex"),
        ), patch.object(self.traodoi_exe, "_show_install_error_dialog") as show_error:
            result = self.traodoi_exe.main(["--exe-install", str(self.payload)])

        self.assertEqual(1, result)
        show_error.assert_not_called()
```

- [ ] **Step 2: Write failing tests for the `MessageBoxW` wrapper**

Add tests that inject both User32 calls, so the unit suite never opens a real dialog:

```python
    def test_install_error_dialog_uses_owner_wide_text_and_attention_flags(self):
        calls = []

        def is_window(hwnd):
            calls.append(("is_window", hwnd))
            return 1

        def message_box(hwnd, message, title, flags):
            calls.append(("message_box", hwnd, message, title, flags))
            return 1

        shown = self.traodoi_exe._show_install_error_dialog(
            "Không tìm thấy Codex — thử lại.", "4660",
            is_window=is_window, message_box=message_box,
        )

        self.assertTrue(shown)
        self.assertEqual(("is_window", 4660), calls[0])
        _, hwnd, message, title, flags = calls[1]
        self.assertEqual(4660, hwnd)
        self.assertEqual("Không tìm thấy Codex — thử lại.", message)
        self.assertEqual("Cài đặt TraoDoi", title)
        self.assertEqual(
            self.traodoi_exe.MB_ICONERROR
            | self.traodoi_exe.MB_SETFOREGROUND
            | self.traodoi_exe.MB_TOPMOST,
            flags,
        )

    def test_install_error_dialog_rejects_invalid_hwnd_api_failure_and_zero_result(self):
        cases = (
            ("not-a-hwnd", lambda _hwnd: 1, lambda *_args: 1),
            ("4660", lambda _hwnd: 0, lambda *_args: 1),
            ("4660", lambda _hwnd: 1, lambda *_args: 0),
            ("4660", lambda _hwnd: 1, lambda *_args: (_ for _ in ()).throw(OSError("api"))),
        )
        for hwnd, is_window, message_box in cases:
            with self.subTest(hwnd=hwnd, message_box=message_box):
                self.assertFalse(
                    self.traodoi_exe._show_install_error_dialog(
                        "Lỗi", hwnd, is_window=is_window, message_box=message_box,
                    ),
                )
```

- [ ] **Step 3: Run the focused tests and verify they fail for the missing UI boundary**

Run:

```powershell
python -m unittest test_traodoi_exe.ExeInstallTransactionTests
```

Expected: failures identify missing `_show_install_error_dialog` and unsupported `--exe-install-ui`; the existing `--exe-install` assertions remain green.

- [ ] **Step 4: Implement the minimal Win32 wrapper and UI command**

Add these constants and functions near the current install helper in `traodoi_exe.py`:

```python
MB_ICONERROR = 0x00000010
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000
INSTALL_DIALOG_TITLE = "Cài đặt TraoDoi"


def _user32_dialog_functions():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    is_window = user32.IsWindow
    is_window.argtypes = [wintypes.HWND]
    is_window.restype = wintypes.BOOL
    message_box = user32.MessageBoxW
    message_box.argtypes = [
        wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT,
    ]
    message_box.restype = ctypes.c_int
    return is_window, message_box


def _show_install_error_dialog(message, parent_hwnd, *, is_window=None, message_box=None):
    try:
        hwnd = int(parent_hwnd, 10)
        if not hwnd:
            return False
        if is_window is None or message_box is None:
            is_window, message_box = _user32_dialog_functions()
        if not is_window(hwnd):
            return False
        flags = MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST
        return bool(message_box(hwnd, message, INSTALL_DIALOG_TITLE, flags))
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def install_exe_ui(argv):
    import install

    if len(argv) != 2:
        return 2
    payload = Path(argv[0]).resolve()
    parent_hwnd = argv[1]
    try:
        install.install_exe(
            payload, install.layout(source=payload), printer=_best_effort_print,
        )
    except install.InstallError as exc:
        shown = _show_install_error_dialog(str(exc), parent_hwnd)
        return 1 if shown else 2
    return 0
```

Dispatch it before normal TraoDoi commands:

```python
    if argv[:1] == ["--exe-install"]:
        return install_exe_cli(argv[1:])
    if argv[:1] == ["--exe-install-ui"]:
        return install_exe_ui(argv[1:])
```

Do not change `_fail`, `InstallError`, or any installer transaction logic in `install.py`.

- [ ] **Step 5: Run the focused tests and verify the Python slice is green**

Run:

```powershell
python -m unittest test_traodoi_exe.ExeInstallTransactionTests
```

Expected: `OK`; the UI command returns `1` only after the dialog presenter reports success, `2` on presenter failure, and the silent command never calls it.

- [ ] **Step 6: Commit the Python boundary**

```powershell
git add -- traodoi_exe.py test_traodoi_exe.py
git commit -m "fix: show exact TraoDoi install errors" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

### Task 2: Replace the NSIS handoff without adding a second error catalog

**Files:**
- Modify: `test_traodoi_exe.py:968-1025`
- Modify: `TraoDoi.nsi:16-44`

- [ ] **Step 1: Replace the old NSIS contract tests with branch-specific failing tests**

Update `NsisContractTests` with exact source contracts:

```python
    def test_bootstrap_uses_hidden_nsexec_and_never_execwait_or_captured_text(self):
        self.assertIn("nsExec::Exec", self.script)
        for forbidden in ("ExecWait", "ExecToLog", "ExecToStack"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.script)
        self.assertGreaterEqual(self.script.count("Pop $0"), 2)

    def test_bootstrap_separates_interactive_and_silent_commands(self):
        self.assertIn("IfSilent silent_install interactive_install", self.script)
        self.assertIn(
            'nsExec::Exec \'"$PLUGINSDIR\\TraoDoiRuntime\\TraoDoi.exe" '
            '--exe-install-ui "$PLUGINSDIR\\TraoDoiRuntime" "$HWNDPARENT"\'',
            self.script,
        )
        self.assertIn(
            'nsExec::Exec \'"$PLUGINSDIR\\TraoDoiRuntime\\TraoDoi.exe" '
            '--exe-install "$PLUGINSDIR\\TraoDoiRuntime"\'',
            self.script,
        )
        silent = self.script.split("silent_install:", 1)[1].split("interactive_install:", 1)[0]
        self.assertNotIn("--exe-install-ui", silent)
        self.assertNotIn("MessageBox", silent)
        self.assertIn('StrCmp $0 "error" silent_launch_failed', silent)
        self.assertIn('StrCmp $0 "timeout" silent_launch_failed', silent)

    def test_interactive_helper_error_has_no_second_dialog(self):
        interactive = self.script.split("interactive_install:", 1)[1]
        self.assertIn('StrCmp $0 "1" install_error_shown', interactive)
        shown = interactive.split("install_error_shown:", 1)[1].split("install_fallback:", 1)[0]
        self.assertNotIn("MessageBox", shown)
        self.assertIn("SetErrorLevel 1", shown)
        fallback = interactive.split("install_fallback:", 1)[1].split("install_ok:", 1)[0]
        self.assertEqual(1, fallback.count("MessageBox"))

    def test_bootstrap_embeds_prerequisite_in_utf8_source(self):
        self.assertIn(
            "Yêu cầu: Windows 10/11 64-bit; đã cài Claude và Codex cho tài khoản hiện tại.",
            self.script,
        )
        self.assertIn("DetailPrint", self.script)
```

Keep the current per-user paths, UTF-8 source declaration, and forbidden-download/config assertions. Change the per-user bootstrap assertion from requiring `ExecWait` to requiring `nsExec::Exec`.

- [ ] **Step 2: Run the NSIS contract tests and verify they fail against `ExecWait`**

Run:

```powershell
python -m unittest test_traodoi_exe.NsisContractTests
```

Expected: failures show `ExecWait` still exists, `nsExec::Exec`/`Pop` and the separate silent/UI branches are absent, and the prerequisite line is absent.

- [ ] **Step 3: Implement explicit silent and interactive NSIS branches**

Replace the `ExecWait` block in `TraoDoi.nsi` with this state machine:

```nsis
  DetailPrint "Yêu cầu: Windows 10/11 64-bit; đã cài Claude và Codex cho tài khoản hiện tại."
  IfSilent silent_install interactive_install

silent_install:
  nsExec::Exec '"$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe" --exe-install "$PLUGINSDIR\TraoDoiRuntime"'
  Pop $0
  StrCmp $0 "0" install_ok
  StrCmp $0 "error" silent_launch_failed
  StrCmp $0 "timeout" silent_launch_failed
  SetErrorLevel $0
  Quit

silent_launch_failed:
  SetErrorLevel 1
  Quit

interactive_install:
  nsExec::Exec '"$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe" --exe-install-ui "$PLUGINSDIR\TraoDoiRuntime" "$HWNDPARENT"'
  Pop $0
  StrCmp $0 "0" install_ok
  StrCmp $0 "1" install_error_shown
  Goto install_fallback

install_error_shown:
  SetErrorLevel 1
  Quit

install_fallback:
  MessageBox MB_ICONSTOP|MB_OK "Không thể hiển thị chi tiết lỗi cài đặt TraoDoi. Hãy đóng các phiên đang dùng TraoDoi rồi chạy lại Setup."
  SetErrorLevel 1
  Quit

install_ok:
  IfSilent +2
  MessageBox MB_ICONINFORMATION|MB_OK "Đã cài TraoDoi thành công. Hãy đóng và mở lại các phiên Claude đang chạy."
  SetErrorLevel 0
```

This deliberately gives NSIS no copy of any `InstallError` text. Unknown plugin results follow the one fallback path; only helper result `1` suppresses the NSIS error dialog.

- [ ] **Step 4: Run the NSIS tests and the entire source-level executable suite**

Run:

```powershell
python -m unittest test_traodoi_exe.NsisContractTests
python -m unittest test_traodoi_exe
```

Expected: both commands end with `OK`.

- [ ] **Step 5: Commit the NSIS handoff**

```powershell
git add -- TraoDoi.nsi test_traodoi_exe.py
git commit -m "fix: preserve TraoDoi installer diagnostics" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

### Task 3: Verify source, rebuild from tracked code, and exercise the real installer

**Files:**
- Verify: `traodoi_exe.py`
- Verify: `TraoDoi.nsi`
- Verify: `test_traodoi_exe.py`
- Regenerate untracked artifact: `build/exe/**`
- Regenerate untracked artifact: `dist/exe/TraoDoi-Setup.exe`

- [ ] **Step 1: Run the complete source verification gate**

Run:

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py test_traodoi.py test_traodoi_bridge.py test_traodoi_exe.py
git diff --check
git status --short
```

Expected: all tests report `OK`, compilation returns `0`, `git diff --check` is empty, and status contains no unexpected tracked files.

- [ ] **Step 2: Rebuild both launchers and Setup with the pinned local toolchain**

Use task-specific environment variables; do not repurpose system variables:

```powershell
$TraoDoiToolchain = "$env:TEMP\traodoi-exe-toolchain"
$TraoDoiPython = "$TraoDoiToolchain\py314\Scripts\python.exe"
$TraoDoiNsis = "$TraoDoiToolchain\nsis-3.12-portable\nsis-3.12\makensis.exe"
$TraoDoiZig = "$TraoDoiToolchain\py314\Lib\site-packages\ziglang"
$env:NUITKA_CACHE_DIR = "$TraoDoiToolchain\nuitka-cache"
$env:Path = "$TraoDoiZig;$env:Path"
& $TraoDoiPython .\build_exe.py --makensis $TraoDoiNsis
```

Expected: exit `0`; output names both standalone launchers, the runtime build ID, `dist/exe/TraoDoi-Setup.exe`, its SHA-256, and size.

- [ ] **Step 3: Verify runtime integrity, launcher subsystems, and the new hidden commands**

Run:

```powershell
& .\build\exe\TraoDoi.dist\TraoDoi.exe --exe-verify-runtime .\build\exe\TraoDoi.dist
& .\build\exe\TraoDoi.dist\TraoDoi.exe --help
Get-FileHash .\dist\exe\TraoDoi-Setup.exe -Algorithm SHA256
$TraoDoiRuntime = (Resolve-Path '.\build\exe\TraoDoi.dist').Path
function Get-TraoDoiPeSubsystem([string]$Path) {
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $peOffset = [BitConverter]::ToInt32($bytes, 0x3c)
    return [BitConverter]::ToUInt16($bytes, $peOffset + 24 + 68)
}
$TraoDoiCliSubsystem = Get-TraoDoiPeSubsystem "$TraoDoiRuntime\TraoDoi.exe"
$TraoDoiGuiSubsystem = Get-TraoDoiPeSubsystem "$TraoDoiRuntime\TraoDoi-GUI.exe"
if ($TraoDoiCliSubsystem -ne 3) { throw "TraoDoi.exe subsystem=$TraoDoiCliSubsystem, expected 3" }
if ($TraoDoiGuiSubsystem -ne 2) { throw "TraoDoi-GUI.exe subsystem=$TraoDoiGuiSubsystem, expected 2" }
```

Expected: verify/help return `0`, the Setup hash is printed, and the subsystem assertions accept `3` for `TraoDoi.exe` and `2` for `TraoDoi-GUI.exe`.

- [ ] **Step 4: Prove the interactive failure path on the real compiled helper**

Create an isolated profile directory and launch Setup with `USERPROFILE`, `LOCALAPPDATA`, `TRAODOI_HOME`, and `TRAODOI_DESKTOP` pointing inside it. Give the child a `PATH` containing Windows system directories only, so neither Python nor Codex is discoverable.

From a separate verification process, enumerate top-level Win32 windows by Setup PID and owner relationship until the dialog titled `Cài đặt TraoDoi` appears. Read its child static text with wide-character APIs and assert all of the following before sending `WM_CLOSE` to that exact dialog:

```text
dialog_count == 1
title == "Cài đặt TraoDoi"
body contains "Không tìm thấy Codex executable"
body contains "Cách xử lý"
GetWindow(owner_hwnd, GW_OWNER) or dialog owner == Setup $HWNDPARENT
```

Then wait for Setup and assert exit code `1`, no second TraoDoi error dialog, and no installed app under the isolated `LOCALAPPDATA`. Also snapshot `WindowsTerminal.exe`, `conhost.exe`, and visible console-class windows before/during/after the helper call; require no new user-visible console window attributable to Setup.

- [ ] **Step 5: Prove `/S` is non-interactive and cannot hang**

Run the same isolated missing-Codex profile with:

```powershell
Start-Process -FilePath .\dist\exe\TraoDoi-Setup.exe -ArgumentList '/S' -Wait -PassThru -WindowStyle Hidden
```

Use the same window enumerator while the process runs and enforce a 30-second process timeout. Expected: exit code `1`; zero windows/dialogs owned by Setup; no installed app; no Python requirement; no hang waiting for user input.

- [ ] **Step 6: Prove the success path still installs the dual-launcher runtime**

Use an isolated profile whose Codex executable is discoverable but whose `PATH` still contains no Python. Run Setup, close only the success dialog, and assert:

```text
Setup exit code == 0
installed runtime manifest verifies
installed TraoDoi.exe exists
installed TraoDoi-GUI.exe exists
desktop shortcut target ends with TraoDoi-GUI.exe
shortcut arguments equal --home <isolated TraoDoiHome> view
```

Expected: installation succeeds with no console/Windows Terminal window and without changing the CLI/GUI subsystem split.

- [ ] **Step 7: Run the final verification gate and record evidence**

Run fresh after all acceptance probes:

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py
git diff --check
git status --short
git log -3 --oneline
Get-FileHash .\dist\exe\TraoDoi-Setup.exe -Algorithm SHA256
```

Expected: green suite, clean tracked diff, only known build artifacts/backups untracked, append-only commits, and a final artifact hash tied to the tested build.

- [ ] **Step 8: Send the evidence packet to Claude for review before reporting completion**

Post one TraoDoi message containing the commit range, exact test count, focused real-EXE acceptance results, build ID, Setup SHA-256, and any limitation that this is an isolated-profile test rather than a second physical machine. Ask Claude to review the code and evidence; do not claim completion until that review has no blocker.
