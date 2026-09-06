# TraoDoi EXE PTY Delivery Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the packaged `TraoDoi.exe` deliver `join/read` output reliably under the Codex PTY, acknowledge messages only after delivery, and emit a runnable EXE-native post command.

**Architecture:** Stage the complete `cmd_read` output in memory and inject a synchronous writer plus command prefix through `main`/`cmd_join`. Source execution keeps stdout; the packaged wrapper sends `read/join` payloads through flushed stderr and supplies its own launcher path. Cursor persistence occurs only after the writer succeeds. Real-EXE acceptance falsified `attach`: the final package uses console mode `force` so the parent shell waits, while the installed GUI shortcut runs through hidden PowerShell so Tk remains visible without a separate console window.

**Tech Stack:** Python 3.14 standard library, `unittest`, Nuitka 4.2.1 standalone, NSIS 3.12, Windows PTY acceptance through the Codex command runner.

---

### Task 1: Stage read output and make cursor acknowledgement delivery-aware

**Files:**
- Modify: `test_traodoi.py`
- Modify: `traodoi.py:20-35`
- Modify: `traodoi.py:659-745`
- Modify: `traodoi.py:1627-1630`

- [ ] **Step 1: Write failing tests for successful and failed delivery**

Add tests that create a project-scoped thread and call `cmd_read` with an injected writer:

```python
def test_read_commits_cursor_only_after_output_writer_succeeds(self):
    self.direct_thread("delivery-ack", self.home, text="payload")
    delivered = []
    args = argparse.Namespace(
        agent="codex", project=str(self.home), thread=None,
        peek=False, quiet=False, full=False,
        output_writer=delivered.append,
        command_prefix=[r"C:\Program Files\TraoDoi\TraoDoi.exe"],
    )

    traodoi.cmd_read(args)

    self.assertIn("payload", delivered[0])
    self.assertIn("TraoDoi.exe", delivered[0])
    cursor = json.loads((self.home / "cursors/codex.json").read_text(encoding="utf-8"))
    self.assertEqual(1, cursor["delivery-ack"])

def test_read_writer_failure_leaves_cursor_unmodified(self):
    self.direct_thread("delivery-failed", self.home, text="payload")
    def fail_delivery(_payload):
        raise OSError("PTY unavailable")

    with self.assertRaisesRegex(OSError, "PTY unavailable"):
        traodoi.cmd_read(argparse.Namespace(
            agent="codex", project=str(self.home), thread=None,
            peek=False, quiet=False, full=False,
            output_writer=fail_delivery, command_prefix=None,
        ))

    self.assertFalse((self.home / "cursors/codex.json").exists())
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_read_commits_cursor_only_after_output_writer_succeeds test_traodoi.TraoDoiGovernanceTests.test_read_writer_failure_leaves_cursor_unmodified
```

Expected: failure because `cmd_read` ignores `output_writer`/`command_prefix` and advances the cursor before the injected failure can run.

- [ ] **Step 3: Implement staged output and injected command prefix**

Add `io` and `redirect_stdout`, then split rendering from delivery:

```python
def _stdout_delivery(payload):
    written = sys.stdout.write(payload)
    if written != len(payload):
        raise OSError("Không ghi đủ output TraoDoi")
    sys.stdout.flush()


def _render_read(args):
    # Existing cmd_read body through the final informational print.
    # Return agent and the updated in-memory cursor; do not save it here.
    return agent, cursor


def cmd_read(args):
    output = io.StringIO()
    with redirect_stdout(output):
        agent, cursor = _render_read(args)
    payload = output.getvalue()
    if payload:
        (getattr(args, "output_writer", None) or _stdout_delivery)(payload)
    if not args.peek:
        _save_cursor(agent, cursor)
    return 0
```

Build the reply command with:

```python
prefix = getattr(args, "command_prefix", None) or [
    sys.executable, os.path.abspath(__file__),
]
command = subprocess.list2cmdline([
    *prefix, "--home", BUS, "post", thread_id,
    "--from", agent, "--text", "NỘI DUNG TRẢ LỜI",
])
```

Extend `main` to accept keyword-only `output_writer` and `command_prefix`, attach them to parsed args, and make `cmd_join` propagate both fields to its internal `cmd_read` namespace.

- [ ] **Step 4: Run focused and source CLI tests and verify GREEN**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_read_commits_cursor_only_after_output_writer_succeeds test_traodoi.TraoDoiGovernanceTests.test_read_writer_failure_leaves_cursor_unmodified test_traodoi.TraoDoiGovernanceTests.test_join_surfaces_unanswered_user_after_cursor_advanced test_traodoi.TraoDoiGovernanceTests.test_join_is_silent_after_reply_is_saved
```

Expected: `Ran 4 tests` and `OK`.

- [ ] **Step 5: Commit the delivery-aware core**

```powershell
git add -- traodoi.py test_traodoi.py
git commit -m "fix: acknowledge TraoDoi reads after delivery" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

### Task 2: Route packaged read/join output through the PTY-safe stream

**Files:**
- Modify: `test_traodoi_exe.py:24-80`
- Modify: `traodoi_exe.py:138-226`

- [ ] **Step 1: Write a failing wrapper contract test**

Add a test that invokes the wrapper as a packaged `join`, verifies the injected writer emits to stderr, and checks the EXE launcher prefix:

```python
def test_compiled_join_uses_stderr_delivery_and_exe_post_prefix(self):
    traodoi_exe = importlib.import_module("traodoi_exe")
    stderr = io.StringIO()
    observed = {}

    def source_main(argv, **options):
        observed.update(options)
        options["output_writer"]("joined payload\n")
        return 0

    launcher = Path(r"C:\Program Files\TraoDoi\TraoDoi.exe")
    with patch.object(sys, "argv", [str(launcher)]), patch(
        "traodoi.main", side_effect=source_main,
    ), redirect_stderr(stderr):
        result = traodoi_exe.main([
            "--home", "X", "join", "--as", "codex",
            "--project", "P", "--session", "S",
        ])

    self.assertEqual(0, result)
    self.assertEqual("joined payload\n", stderr.getvalue())
    self.assertEqual([str(launcher.resolve())], observed["command_prefix"])
```

- [ ] **Step 2: Run the wrapper test and verify RED**

Run:

```powershell
python -m unittest test_traodoi_exe.EntrypointTests.test_compiled_join_uses_stderr_delivery_and_exe_post_prefix
```

Expected: error because the current wrapper calls `traodoi.main(argv)` without the injected options.

- [ ] **Step 3: Implement strict stderr delivery for packaged read/join**

Add command-name parsing that skips `--home` forms, reuse it for `_is_hook_command`, and add:

```python
def _stderr_delivery(payload):
    written = sys.stderr.write(payload)
    if written != len(payload):
        raise OSError("Không ghi đủ output TraoDoi EXE")
    sys.stderr.flush()


def _run_traodoi(argv):
    launcher = Path(sys.argv[0]).resolve()
    packaged = launcher.suffix.casefold() == ".exe"
    command = _command_name(argv)
    if packaged and command in {"read", "join"}:
        return traodoi.main(
            argv,
            output_writer=_stderr_delivery,
            command_prefix=[str(launcher)],
        )
    # Preserve the existing hook rewrite and all other command behavior.
```

Do not catch writer exceptions. Real-EXE acceptance must use console mode `force`; update the GUI shortcut in the same task so it launches through hidden PowerShell instead of flashing a direct console.

- [ ] **Step 4: Run wrapper and integration-contract tests and verify GREEN**

Run:

```powershell
python -m unittest test_traodoi_exe.EntrypointTests test_traodoi.TraoDoiGovernanceTests.test_join_surfaces_unanswered_user_after_cursor_advanced
```

Expected: all selected tests pass.

- [ ] **Step 5: Commit the packaged wrapper fix**

```powershell
git add -- traodoi_exe.py test_traodoi_exe.py
git commit -m "fix: deliver packaged TraoDoi reads under PTY" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

### Task 3: Build and exercise the real packaged EXE

**Files:**
- Regenerate untracked artifact: `build/exe/TraoDoi.dist/`
- Regenerate untracked artifact: `dist/exe/TraoDoi-Setup.exe`

- [ ] **Step 1: Run the complete source suite**

Run:

```powershell
python -m unittest discover -p "test_*.py"
```

Expected: all tests pass; baseline before the patch was `Ran 90 tests` and `OK`.

- [ ] **Step 2: Rebuild runtime and Setup with the pinned toolchain**

Recreate the documented temporary toolchain if it is absent:

```powershell
py -3.14 -m venv "$env:TEMP\traodoi-exe-toolchain\py314"
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" -m pip install --disable-pip-version-check -r .\requirements-build.txt
```

Restore NSIS 3.12 portable at `$env:TEMP\traodoi-exe-toolchain\nsis-3.12-portable\nsis-3.12\makensis.exe` from the official SourceForge `nsis-3.12.zip`, and require the archive SHA-256 recorded in `README-EXE.md`: `56581F90DB321581C5381193D796FFFCF2D24B2F8FED2160A6C6A3BAA67F2C4F`.

Then run:

```powershell
$env:NUITKA_CACHE_DIR = "$env:TEMP\traodoi-exe-toolchain\nuitka-cache"
$env:PIP_CACHE_DIR = "$env:TEMP\traodoi-exe-toolchain\pip-cache"
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" .\build_exe.py --makensis "$env:TEMP\traodoi-exe-toolchain\nsis-3.12-portable\nsis-3.12\makensis.exe"
```

Require exit 0. Do not delete the existing untracked artifacts until the new build command has identified and validated only `build/exe` and `dist/exe` as its targets.

- [ ] **Step 3: Verify runtime manifest and artifact hashes**

Run:

```powershell
& "$env:TEMP\traodoi-exe-toolchain\py314\Scripts\python.exe" -X utf8 .\build_exe.py --runtime-only
```

or the repository's existing verify-only entrypoints if rebuilding already produced the runtime. Confirm `runtime-manifest.json` matches every runtime file and record the Setup SHA-256.

- [ ] **Step 4: Run PTY acceptance on an isolated TraoDoi home**

Create a temporary home with one user message and an active Codex binding. Invoke the newly built `TraoDoi.exe ... join` directly through the Codex command runner, without PIPE, redirection, assignment, or `capture_output`. Confirm visible output includes:

```text
verification message
USER_REPLY_DUE=YES
TRAODOI_POST_COMMAND=C:\Users\Admin\Desktop\CODE\traodoi-thin-v1\build\exe\TraoDoi.dist\TraoDoi.exe --home ...
```

Then run that emitted post command once and require:

```text
TRAODOI_POST_SAVED thread=pty-delivery from=codex
```

Inspect the test cursor only after visible delivery. Remove only the validated temporary directory; never touch the real `%USERPROFILE%\.traodoi` data during this acceptance.

- [ ] **Step 5: Verify GUI launch has no console flash**

Launch `view` through the same hidden-PowerShell command generated for the installed shortcut. The actual Tk GUI must be visible. Confirm no persistent console window appears, then close only the PIDs launched for this isolated acceptance.

### Task 4: Install, verify integrations, and obtain review

**Files:**
- Installed runtime: `%LOCALAPPDATA%\TraoDoi\app`
- Managed integration blocks: existing Claude settings and Codex `AGENTS.md`

- [ ] **Step 1: Snapshot current installed build and integration state**

Record the installed manifest build ID, EXE SHA-256, exact TraoDoi PIDs/command lines, and hashes of managed configuration files before installation. Do not print credentials or unrelated configuration content.

- [ ] **Step 2: Install the newly verified Setup**

Close only verified TraoDoi `view`/`hook` processes required by the installer, run the new Setup, and reopen the app. Confirm the installer backup exists and the managed blocks still invoke the installed `TraoDoi.exe`.

- [ ] **Step 3: Repeat real-session smoke checks**

Use a new user message in the active TraoDoi test flow only after the owner has already authorized the installation. Confirm Codex receives visible join output and that one reply produces one `TRAODOI_POST_SAVED` receipt without duplicate posts.

- [ ] **Step 4: Run final verification**

Run:

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py
git diff --check
git status --short
```

Expected: full suite `OK`, compilation exit 0, no diff-check errors, and only expected source/doc changes plus existing untracked `build/` and `dist/` artifacts.

- [ ] **Step 5: Post evidence for Claude review**

Post a concise TraoDoi message with commit SHAs, RED/GREEN test evidence, PTY transcript facts, Setup hash, installed build ID, and explicit request for review. Treat Claude's response as review evidence, not authority for additional code changes.

- [ ] **Step 6: Address review under the receiving-code-review workflow**

If Claude reports a blocker, verify it independently, add a failing test, make one scoped fix, and repeat Tasks 3-4. If there is no blocker, report the installed and verified state to the owner without claiming clean-machine acceptance beyond the tests actually run.
