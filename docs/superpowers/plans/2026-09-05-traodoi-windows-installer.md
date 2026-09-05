# TraoDoi Windows Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. The owner assigned implementation to Codex; Claude reviews this plan and the final uncommitted working tree.

**Goal:** Deliver a private Windows ZIP whose recipient can extract it, double-click `INSTALL.cmd`, and receive an installed TraoDoi app without Git, `pip`, network access, manual hook editing, or source-path dependencies.

**Architecture:** Keep the runtime source-only and standard-library-only. `INSTALL.cmd` performs a narrow, non-downloading Python bootstrap; `install.py` owns pure configuration transforms plus a safely rerunnable install/update layer. Install generates an `install-manifest.json` beside the three Python files for manual diagnosis without the downloaded source. Claude hooks, the Codex marker block, the desktop shortcut, and the installed runtime all point to `%LOCALAPPDATA%\TraoDoi\app`; conversation state remains in `TRAODOI_HOME` or `%USERPROFILE%\.traodoi` and is never removed automatically. Full doctor and automatic uninstall are v1.1 work.

**Tech Stack:** Windows CMD, Python 3.11+ standard library, PowerShell Shell.Application COM, Tkinter, `unittest`, UTF-8 JSON/Markdown.

**Baseline and limits:** Start at `b1f6d66`. After measured review and explicit owner approval, `install.py` targets 380 production lines and hard-stops at 460. `INSTALL.cmd` hard-stops at 20 physical lines, UTF-8 without BOM. `README.md` hard-stops at 120 lines. Add at most 12 test methods; revised v1 specifies 9. Do not add another runtime or test module. Measure after every task; reaching 460 triggers redesign, never a third speculative increase.

**Known v1 limitation outside Package D:** A real restart test produced two concurrent GUI processes because `traodoi.py:cmd_view` has no process-wide single-instance lock; `session_lock` protects listeners only. Current append-only JSONL and atomic replace prevent torn history files, while the remaining observed risk is a lost binding update that is repaired when the agent session binds again. The private v1 accepts this as a documented warning: do not expand Package D into `traodoi.py`, tell recipients to close an extra window if opened twice, and reserve a focused single-instance fix for later if it becomes disruptive.

---

### Task 1: Lock the baseline and build the safe one-click Python bootstrap

**Files:**
- Create: `INSTALL.cmd`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Record the clean baseline**

Run:

```powershell
git status --short
git rev-parse HEAD
python -m unittest discover -p "test_*.py"
```

Expected: empty status, SHA `b1f6d66e7c45a79d4b0aaab4cd3e598d71f4b572`, and 43 tests passing.

- [ ] **Step 2: Add one failing launcher contract test**

Add `TraoDoiInstallerTests` to `test_traodoi.py` with a temporary package directory and isolated `USERPROFILE`, `LOCALAPPDATA`, and `TRAODOI_HOME`. Add:

```python
def test_install_cmd_selects_safe_python_and_has_stable_utf8_contract(self):
    ...
```

The method may use subtests, but remains one test method. It must prove:

- `INSTALL.cmd` exists, has no UTF-8 BOM, has at most 20 physical lines, and contains `chcp 65001`;
- use paired launcher scenes: without `-V:3.` the tag call sentinel is absent, while with `-V:3.` the same fake `py` records that `py -V:PythonCore/3` was called;
- a launcher runtime below 3.11 falls through to `PATH`;
- in one shared `PATH` scene, a fake candidate inside a temporary `Microsoft\WindowsApps` directory stands before a quoted good candidate; assert the Store sentinel is absent and the good-candidate sentinel is present, proving the fallback branch really ran;
- the Store-stub case and a normal path are both asserted so a filter that rejects everything cannot pass;
- all candidate probe `stderr` is suppressed;
- success and failure messages decode as UTF-8 Vietnamese.

Use fake `py.cmd`/`python.cmd` wrappers inside temporary directories. The fake Store candidate writes a sentinel if invoked; assert the sentinel is absent. A good wrapper delegates to `sys.executable` and a temporary stub `install.py`, so this test does not depend on the production installer existing yet.

- [ ] **Step 3: Run the focused test and confirm RED**

```powershell
python -m unittest test_traodoi.TraoDoiInstallerTests.test_install_cmd_selects_safe_python_and_has_stable_utf8_contract
```

Expected: failure because `INSTALL.cmd` is absent.

- [ ] **Step 4: Implement the 20-line launcher only**

Implement this control flow without parsing interpreter paths or version numbers from `py -0p`:

1. `@echo off`, `chcp 65001`, `setlocal`.
2. `py -0p 2>nul | findstr /L /C:"-V:3."` is only a presence guard.
3. If present, probe `py -V:PythonCore/3` with `sys.version_info >= (3, 11)` and suppress `stderr`.
4. If absent/old, enumerate `where python`, filter with literal `\WindowsApps` with no trailing slash, and call a subroutine with the quoted candidate.
5. The subroutine probes `"%~1"` by exit code only and stores the first valid candidate.
6. If none is valid, print an actionable Vietnamese Python 3.11+ message, pause, and exit nonzero.
7. Run `"%~dp0install.py"` with the selected interpreter, preserve its exit code, pause so a double-click user can read the result, then exit with that code.

Do not call a launcher tag when the inventory is empty: current Python Install Manager versions may otherwise auto-install a runtime.

- [ ] **Step 5: Run the focused test and confirm GREEN**

Expected: `OK` with no Store sentinel.

### Task 2: Define pure owned-configuration transforms and strict preflight

**Files:**
- Create: `install.py`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Add three failing tests**

Add:

1. `test_claude_hook_merge_preserves_other_hooks_and_rejects_invalid_json`
2. `test_codex_marker_is_idempotent_and_replaces_only_owned_block`
3. `test_preflight_reports_actionable_errors_before_any_mutation`

Claude test fixtures must contain unrelated `SessionStart` and `Stop` hooks plus arbitrary top-level settings. Assert the transform removes/replaces only TraoDoi command hooks whose argument vector identifies `traodoi.py ... hook`, preserves all unrelated data, and creates valid settings from a missing file. Invalid JSON or an invalid `hooks` subtree must raise an actionable error before any output path changes.

Codex fixtures must cover no marker, one old marker pointing to a source checkout, and duplicate marker pairs. Assert one marker is appended/replaced idempotently; unrelated text is byte/text preserved; duplicate or unclosed markers fail closed.

Preflight subtests must cover missing source file, unavailable Tkinter, missing Codex executable, invalid Claude JSON, and an unwritable required parent. Each error must name the failed condition and next action in Vietnamese; no installed runtime/config/shortcut may appear.

- [ ] **Step 2: Run the three tests and confirm RED**

```powershell
python -m unittest \
  test_traodoi.TraoDoiInstallerTests.test_claude_hook_merge_preserves_other_hooks_and_rejects_invalid_json \
  test_traodoi.TraoDoiInstallerTests.test_codex_marker_is_idempotent_and_replaces_only_owned_block \
  test_traodoi.TraoDoiInstallerTests.test_preflight_reports_actionable_errors_before_any_mutation
```

Expected: import/name failures because `install.py` and its helpers do not exist.

- [ ] **Step 3: Add paths, ownership constants, and pure transforms**

In `install.py`, define only the smallest API required by tests:

- `VERSION = "1.0.0"`;
- source files: `traodoi.py`, `traodoi_bridge.py`, `install.py`;
- installed path: `%LOCALAPPDATA%\TraoDoi\app`;
- runtime home: `TRAODOI_HOME` or `%USERPROFILE%\.traodoi`;
- Claude settings: `%USERPROFILE%\.claude\settings.json`;
- Codex instructions: `%USERPROFILE%\.codex\AGENTS.md`;
- exact `TRAODOI_CONNECT_START/END` markers;
- one desktop shortcut path resolved from the Windows Desktop known folder, with an injectable path for tests.

Generate two Claude hook entries matching the live schema:

- `SessionStart`: selected Python, installed `traodoi.py`, `--home`, runtime home, `hook`, timeout 10;
- `Stop`: the same command, timeout 32400, `asyncRewake: true`.

Generate the Codex block with installed absolute paths and the existing first-turn/`TRAODOI_WAKE` join contract. Never embed the source checkout.

- [ ] **Step 4: Implement strict preflight before mutation**

Preflight must read and parse every existing global file before copy/config/shortcut writes. Missing files are valid empty inputs. Existing invalid JSON, wrong touched-subtree types, duplicate/unclosed Codex markers, missing runtime sources, missing Tkinter, missing Codex, missing PowerShell, or unwritable required parents return nonzero with actionable Vietnamese output.

Use injected probes/runners in tests rather than touching real user configuration. Do not repair malformed user files.

- [ ] **Step 5: Run the three focused tests and confirm GREEN**

Expected: `OK`; compare preflight snapshots byte-for-byte to prove zero mutation on every failure.

### Task 3: Install through staging and create one verifiable installed shortcut

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Add two failing tests**

Add:

1. `test_install_copies_runtime_to_fixed_path_and_refuses_self_copy`
2. `test_shortcut_targets_installed_script_with_unicode_paths`

The first installs from a temporary source, asserts exactly the three allowlisted runtime Python files plus generated `install-manifest.json` exist under the temporary `%LOCALAPPDATA%\TraoDoi\app`, and asserts install/update is rejected when `install.py` itself runs from that installed directory.

The second uses paths containing spaces and Vietnamese characters. Create/read the actual temporary `.lnk` through PowerShell `Shell.Application`, then assert:

- target is `pythonw.exe` beside the selected `sys.executable` (fail preflight if absent);
- arguments quote installed `traodoi.py`, `--home`, and `view` correctly;
- working directory is the installed app directory;
- no source path appears.

- [ ] **Step 2: Run both tests and confirm RED**

Expected: install/staging and shortcut helpers are absent.

- [ ] **Step 3: Implement atomic file writes and staged runtime swap**

Create staging only under the validated `%LOCALAPPDATA%\TraoDoi` parent. Copy the allowlisted three files, verify their SHA-256 values against source, and write `install-manifest.json` containing `VERSION`, the selected interpreter path, and those exact hashes before swapping staging into `app`. On update, rename the previous installed directory to an exact sibling recovery path before promoting staging. Never recursively remove a path until its resolved parent and expected basename prove it belongs to the TraoDoi app root.

- [ ] **Step 4: Implement shortcut create/read helpers**

Use `powershell.exe -NoProfile -NonInteractive` with Unicode-safe `Shell.Application`: Python creates an empty staged `.lnk`, then `ParseName(...).GetLink()` sets its target, arguments, and working directory. `WScript.Shell.CreateShortcut` is forbidden because measured Windows PowerShell 5.1 tests corrupted Vietnamese paths before saving them. Quote PowerShell literals safely and capture errors as UTF-8. The test reads the link independently; production v1 does not carry a read helper used only by deferred doctor/uninstall. No source-side `MO_TRAODOI.vbs` is installed or referenced.

- [ ] **Step 5: Run both tests and confirm GREEN**

Expected: installed hashes equal source, self-copy is rejected only for install/update, and the Unicode `.lnk` round-trip is exact.

### Task 4: Make install/update safely rerunnable without overwriting concurrent edits

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Add two failing transaction tests**

Add:

1. `test_rerun_installer_updates_runtime_without_duplicate_owned_config`
2. `test_mid_install_failure_keeps_atomic_state_and_rerun_recovers`

The rerun test installs version A, changes the temporary source bytes to version B, reruns, and asserts all installed hashes update while Claude has exactly one owned hook per event, Codex has exactly one marker block, and the shortcut still targets installed paths.

The failure test injects a shortcut failure after runtime and both configs were written. Assert every visible file is complete, the backup contains exact pre-install bytes, and rerunning completes without duplicates. In a second scene, inject a concurrent user edit after preflight but before its config write; assert the installer stops before overwriting that edit and a clean rerun preserves it.

- [ ] **Step 2: Run both tests and confirm RED**

Expected: no orchestration, backup, compare-before-write, or startup recovery exists.

- [ ] **Step 3: Add backup, compare-before-write, and rerun recovery**

Before the first mutation, copy every existing global file/shortcut that may change into `%TRAODOI_HOME%\backups\install-<timestamp>-<suffix>` and print that directory. Immediately before writing each global config or replacing the shortcut, compare current bytes with the exact preflight snapshot; if they differ, stop without overwriting the newer edit.

Every individual file write is atomic and every transform is idempotent. Promote and verify runtime before writing any config so a failed install can leave only a valid app with some later owned outputs missing. On the next run, clean exact stale staging paths and handle all runtime recovery states before reinstalling:

- app valid and no previous: continue normally;
- app valid and previous exists: remove exact previous;
- app missing and previous exists: restore previous, then reinstall;
- app invalid and previous exists: restore the valid previous without touching paths outside the validated app root.

On any failure, print the failed step, backup path, and an actionable instruction to fix the condition and rerun `INSTALL.cmd`; do not auto-rollback global files. On success, remove the exact temporary previous-runtime directory but keep the user-visible backup.

- [ ] **Step 4: Run both focused tests and confirm GREEN**

Expected: update has no duplicates; mid-install state is complete per file; rerun finishes; concurrent edits survive.

- [ ] **Step 5: Measure the production line budget early**

```powershell
(Get-Content -LiteralPath install.py).Count
```

Report the exact measured subsystem costs and stop for a scope check before adding the CLI. The owner chose the reduced v1 scope on 05/09/2026. The final hard cap remains 460; do not compress statements to hide an overrun.

### Task 5: Add the install CLI and prove source-independent runtime

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Add one failing end-to-end test**

Add `test_cli_installs_and_runtime_survives_source_deletion`. Copy the four package source files to a temporary Unicode package, provide a fake detectable Codex executable and isolated user environment, then run the copied `install.py` as a real subprocess. Assert success text, installed manifest/config/shortcut, and zero exit. Delete the package and run installed `traodoi.py --help` from another working directory; it must not mention or require the deleted source.

- [ ] **Step 2: Run the test and confirm RED**

Expected: `install.py` has no executable entrypoint, so no installation appears.

- [ ] **Step 3: Implement the minimal CLI**

With no arguments, resolve the default layout and call `install()`. Print installed path, version, aggregate manifest hash, backup path, and an actionable Vietnamese success/failure message. Reject unsupported arguments clearly and return nonzero. Catch `InstallError` at the CLI boundary only.

- [ ] **Step 4: Run the focused test and confirm GREEN**

Expected: the real CLI installs successfully and installed runtime works after the source directory is deleted.

### Task 6: Write recipient instructions and build the clean private ZIP

**Files:**
- Modify: `README.md`
- Build artifact (not committed): `dist/TraoDoi-Windows-v1.zip`

- [ ] **Step 1: Rewrite README for the recipient workflow**

Keep it at or below 120 lines and write concise Vietnamese instructions:

1. requirements: Windows, Claude Code and Codex configured, Python 3.11+ with Tkinter;
2. install: extract ZIP and double-click `INSTALL.cmd`;
3. use: open desktop shortcut, choose project if prompted;
4. update: extract a newer ZIP and rerun `INSTALL.cmd`;
5. diagnose: a read-only paste-and-run command that verifies installed manifest hashes;
6. uninstall: three manual owned-only steps, with history preserved;
7. no Git/GitHub/`pip`/network needed during install;
8. uninstall preserves conversation history under `%USERPROFILE%\.traodoi` by default;
9. v1 may open two GUI windows when the shortcut is opened twice; close the extra window, and reopen the affected Claude/Codex session if its binding appears stale.

Correct the stale current claims: minimum Python is 3.11+, and default runtime home is `%USERPROFILE%\.traodoi`, not `%LOCALAPPDATA%\TraoDoi`.

- [ ] **Step 2: Run focused Package D tests**

Run the 9 exact new methods and confirm `OK`.

- [ ] **Step 3: Build an allowlisted ZIP in a temporary staging directory**

Include only:

- `INSTALL.cmd`
- `install.py`
- `traodoi.py`
- `traodoi_bridge.py`
- `README.md`

Do not include `.git`, `.codegraph`, tests, internal docs/plans, `MO_TRAODOI.vbs`, runtime/session/thread data, backups, Salework files, personal config, or LICENSE before the owner chooses a public license. Package creation is mechanical; do not edit source through shell redirection.

- [ ] **Step 4: Verify ZIP contents and privacy**

List every archive entry and extract to a fresh temporary directory. Run searches over the extracted text for:

- `C:\Users\Admin`
- `salework-auto`
- `campaign_`
- `.traodoi\threads`
- concrete current thread IDs such as `20260905-1636-`

Expected: exactly the five allowlisted root files and no personal/project/runtime leakage. Then run `INSTALL.cmd` against a fully temporary environment or run the installed test harness from the extracted ZIP.

### Task 7: Enforce budgets and request Claude's uncommitted working-tree review

**Files:**
- Verify: `INSTALL.cmd`
- Verify: `install.py`
- Verify: `README.md`
- Verify: `test_traodoi.py`
- Verify: `traodoi.py`
- Verify: `traodoi_bridge.py`

- [ ] **Step 1: Run the full suite and syntax checks**

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile install.py traodoi.py traodoi_bridge.py test_traodoi.py test_traodoi_bridge.py
git diff --check
```

Expected: 52 tests pass (43 baseline + 9 Package D), syntax succeeds, and diff check has no errors other than known LF/CRLF warnings.

- [ ] **Step 2: Enforce all hard caps from `b1f6d66`**

```powershell
(Get-Content -LiteralPath install.py).Count
(Get-Content -LiteralPath INSTALL.cmd).Count
(Get-Content -LiteralPath README.md).Count
git diff --numstat b1f6d66 -- install.py INSTALL.cmd README.md test_traodoi.py
```

Expected: `install.py <= 460`, `INSTALL.cmd <= 20`, `README.md <= 120`, exactly 9 new test methods. Stop before adding any production line above the hard cap; do not compress unrelated statements to evade it.

- [ ] **Step 3: Audit ownership and source independence**

```powershell
rg -n "Desktop\\CODE|C:\\Users\\Admin|salework-auto" install.py INSTALL.cmd README.md
rg -n "TRAODOI_CONNECT_START|TRAODOI_CONNECT_END|WindowsApps|PythonCore/3" install.py INSTALL.cmd test_traodoi.py
```

Expected: no personal/source project path; exact marker pair; safe launcher literals; all installed hooks/shortcut commands are generated from resolved installed paths.

- [ ] **Step 4: Ask Claude to review the exact uncommitted working tree**

Report baseline SHA, production/test numstat, exact 9 tests, full-suite/syntax/diff output, line counts, ZIP allowlist/privacy results, and the deferred visual acceptance items. Claude reviews only; Codex retains implementation ownership. Do not commit until Claude reports no blocker.

### Task 8: Commit Package D and stop at the clean-Windows acceptance gate

**Files:**
- Commit: `INSTALL.cmd`, `install.py`, `README.md`, `test_traodoi.py`, and the approved scope changes in this plan/spec
- Deliver: `dist/TraoDoi-Windows-v1.zip`

- [ ] **Step 1: Re-run verification after review fixes**

Repeat Task 7 Steps 1-3 and rebuild/reverify the ZIP from the reviewed bytes.

- [ ] **Step 2: Create one normal implementation commit**

```powershell
git add -- INSTALL.cmd install.py README.md test_traodoi.py docs/superpowers/plans/2026-09-05-traodoi-windows-installer.md docs/superpowers/specs/2026-09-04-traodoi-windows-v1-design.md
git commit -m "feat: add TraoDoi Windows installer" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

Never amend or force-push.

- [ ] **Step 3: Perform the manual clean-Windows acceptance**

On a clean compatible Windows user profile, visually verify:

- Vietnamese text in `INSTALL.cmd` displays correctly in the real console;
- double-click install succeeds without Git/`pip`/network;
- installed path, version/hash, backup path, and shortcut are visible;
- source extraction can be deleted and shortcut still opens TraoDoi;
- rerunning a newer ZIP updates without duplicating hooks/marker;
- README manifest diagnosis distinguishes one deliberately broken runtime file;
- manual uninstall steps remove owned assets while preserving `%USERPROFILE%\.traodoi`.

The owner explicitly deferred the real multi-project switch test; report it as an open acceptance risk, not as passed.

- [ ] **Step 4: Hand off the ZIP**

Provide the absolute ZIP path, its SHA-256, exact prerequisites, the documented duplicate-window warning, and the three recipient steps: extract, double-click `INSTALL.cmd`, open the TraoDoi shortcut. State clearly that GitHub/public release, bundled-Python EXE/MSI, and the focused single-instance fix are deferred.
