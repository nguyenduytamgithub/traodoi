# TraoDoi Windows Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. The owner assigned implementation to Codex; Claude reviews this plan and the final uncommitted working tree.

**Goal:** Deliver a private Windows ZIP whose recipient can extract it, double-click `INSTALL.cmd`, and receive an installed, diagnosable TraoDoi app without Git, `pip`, network access, manual hook editing, or source-path dependencies.

**Architecture:** Keep the runtime source-only and standard-library-only. `INSTALL.cmd` performs a narrow, non-downloading Python bootstrap; `install.py` owns pure configuration transforms plus a small transactional filesystem layer for install/update, doctor, and uninstall. Install generates an `install-manifest.json` beside the three Python files so doctor and rollback can verify the installed snapshot without the downloaded source. Claude hooks, the Codex marker block, the desktop shortcut, and the installed runtime all point to `%LOCALAPPDATA%\TraoDoi\app`; conversation state remains in `TRAODOI_HOME` or `%USERPROFILE%\.traodoi` and is never removed automatically.

**Tech Stack:** Windows CMD, Python 3.11+ standard library, PowerShell/WScript shortcut COM, Tkinter, `unittest`, UTF-8 JSON/Markdown.

**Baseline and limits:** Start at `b1f6d66`. After measured review and explicit owner approval, `install.py` targets 380 production lines and hard-stops at 460. `INSTALL.cmd` hard-stops at 20 physical lines, UTF-8 without BOM. `README.md` hard-stops at 120 lines. Add at most 12 test methods; this plan specifies 11. Do not add another runtime or test module. Measure after every task; reaching 460 triggers redesign, never a third speculative increase.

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

The first installs from a temporary source, asserts exactly the three allowlisted runtime Python files plus generated `install-manifest.json` exist under the temporary `%LOCALAPPDATA%\TraoDoi\app`, and asserts default install/update is rejected when `install.py` itself runs from that installed directory. `--doctor` and `--uninstall` must remain allowed there.

The second uses paths containing spaces and Vietnamese characters. Create/read the actual temporary `.lnk` through PowerShell/WScript COM, then assert:

- target is `pythonw.exe` beside the selected `sys.executable` (fail preflight if absent);
- arguments quote installed `traodoi.py`, `--home`, and `view` correctly;
- working directory is the installed app directory;
- no source path appears.

- [ ] **Step 2: Run both tests and confirm RED**

Expected: install/staging and shortcut helpers are absent.

- [ ] **Step 3: Implement atomic file writes and staged runtime swap**

Create staging only under the validated `%LOCALAPPDATA%\TraoDoi` parent. Copy the allowlisted three files, verify their SHA-256 values against source, and write `install-manifest.json` containing `VERSION`, the selected interpreter path, and those exact hashes before swapping staging into `app`. On update, rename the previous installed directory to an exact sibling recovery path before promoting staging. Never recursively remove a path until its resolved parent and expected basename prove it belongs to the TraoDoi app root.

- [ ] **Step 4: Implement shortcut create/read helpers**

Use `powershell.exe -NoProfile -NonInteractive` with `WScript.Shell.CreateShortcut`. Quote PowerShell literals safely, capture errors as UTF-8, and expose a read helper returning target, arguments, and working directory for doctor/uninstall ownership checks. No source-side `MO_TRAODOI.vbs` is installed or referenced.

- [ ] **Step 5: Run both tests and confirm GREEN**

Expected: installed hashes equal source, self-copy is rejected only for install/update, and the Unicode `.lnk` round-trip is exact.

### Task 4: Make install/update transactional and rollback only owned unchanged outputs

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Add two failing transaction tests**

Add:

1. `test_rerun_installer_updates_runtime_without_duplicate_owned_config`
2. `test_mid_install_failure_rolls_back_only_unchanged_installer_outputs`

The rerun test installs version A, changes the temporary source bytes to version B, reruns, and asserts all installed hashes update while Claude has exactly one owned hook per event, Codex has exactly one marker block, and the shortcut still targets installed paths.

The rollback test injects a shortcut/config failure after at least two successful mutations. Assert runtime/config/shortcut states still equal their before images when their current bytes equal the installer's recorded after image. During rollback, inject a concurrent user edit into one global file; assert installer warns and leaves that newer edit untouched rather than restoring a stale full-file backup.

- [ ] **Step 2: Run both tests and confirm RED**

Expected: no transaction journal/rollback exists.

- [ ] **Step 3: Add backup and compare-before-rollback transaction logic**

Before the first mutation, copy every existing global file/shortcut that may change into `%TRAODOI_HOME%\backups\install-<timestamp>-<suffix>` and print that directory. Track each file mutation as `(path, before_bytes_or_none, exact_after_bytes)`.

On failure, walk mutations in reverse. The `exact_after_bytes` for every asset must be read back from disk immediately after the successful write; never regenerate expected bytes later. This is mandatory for `.lnk`, whose binary bytes are nondeterministic even when target, arguments, and working directory are identical.

- restore/delete only when the current bytes still equal the recorded after bytes;
- otherwise preserve the current file and print a conflict warning;
- restore the previous installed runtime only when the current app still matches the promoted manifest and hashes;
- remove only exact staging/recovery directories beneath the validated app parent.

On success, remove the temporary previous-runtime directory but keep the user-visible backup. Config transforms and shortcut creation must be idempotent.

- [ ] **Step 4: Run both focused tests and confirm GREEN**

Expected: update has no duplicates; rollback is exact; concurrent user edits survive.

- [ ] **Step 5: Measure the production line budget early**

```powershell
(Get-Content -LiteralPath install.py).Count
```

Expected: at or below 330 lines after the transaction layer. If above 330, stop here and report the measured subsystem costs before adding doctor/uninstall; do not wait until Task 7 or compress statements to hide the overrun.

### Task 5: Add read-only doctor, owned-only uninstall, and source-independent runtime

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi.py`

- [ ] **Step 1: Add three failing lifecycle tests**

Add:

1. `test_doctor_reports_healthy_and_each_owned_path_breakage`
2. `test_uninstall_removes_only_owned_assets_and_preserves_runtime_home`
3. `test_installed_runtime_runs_after_source_is_deleted`

Doctor first verifies a healthy temp install, then uses subtests to break one installed file/hash, Claude hook, Codex marker, shortcut target, Tkinter probe, and runtime-home access check. Each broken state must produce a named Vietnamese failure and nonzero return. Doctor must not change any watched bytes; use `os.access`/metadata for the read-only home check rather than a persistent probe file.

Uninstall fixtures include unrelated Claude hooks, unrelated Codex text, a non-TraoDoi shortcut candidate, runtime history under `TRAODOI_HOME`, and installer backups. Assert only exact owned hooks/marker/verified shortcut/installed app are removed. Runtime history and backups remain, and output tells the user where they remain. Invalid global config must fail before partial uninstall.

For source independence, install from a copied temporary package, delete that source directory, and run installed `install.py --doctor` plus installed `traodoi.py --help` from another working directory. Neither command may mention or require the deleted source.

- [ ] **Step 2: Run the three tests and confirm RED**

Expected: lifecycle commands are absent/incomplete.

- [ ] **Step 3: Implement doctor**

Doctor is read-only and prints one `[OK]` or `[LỖI]` line per contract:

- installed runtime files exist and their SHA-256/version exactly match `install-manifest.json`;
- current Python is >=3.11, Tkinter imports, and sibling `pythonw.exe` exists;
- Claude has exactly the two expected installed hooks;
- Codex has exactly one expected installed marker block;
- shortcut target/arguments/working directory point only to installed paths;
- runtime home is present/readable and its existing parent reports writable without leaving a file.

Return zero only when every check passes. Print installed path, `VERSION`, and aggregate hash.

- [ ] **Step 4: Implement uninstall with the same ownership rules**

Preflight all global config first. Remove only hook objects recognized as TraoDoi-owned, the exact marker block, a shortcut whose inspected target/arguments identify installed TraoDoi, and the validated installed app directory. Reuse compare-before-rollback if a later removal fails. Preserve `%USERPROFILE%\.traodoi`/`TRAODOI_HOME` and backups unconditionally.

- [ ] **Step 5: Run the three focused tests and confirm GREEN**

Expected: doctor distinguishes every broken state, uninstall preserves unrelated/user runtime data, and installed commands survive source deletion.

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
5. diagnose: installed `install.py --doctor` command;
6. uninstall: installed `install.py --uninstall`, with history preserved;
7. no Git/GitHub/`pip`/network needed during install;
8. uninstall preserves conversation history under `%USERPROFILE%\.traodoi` by default;
9. v1 may open two GUI windows when the shortcut is opened twice; close the extra window, and reopen the affected Claude/Codex session if its binding appears stale.

Correct the stale current claims: minimum Python is 3.11+, and default runtime home is `%USERPROFILE%\.traodoi`, not `%LOCALAPPDATA%\TraoDoi`.

- [ ] **Step 2: Run focused Package D tests**

Run the 11 exact new methods and confirm `OK`.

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

Expected: 54 tests pass (43 baseline + 11 Package D), syntax succeeds, and diff check has no errors other than known LF/CRLF warnings.

- [ ] **Step 2: Enforce all hard caps from `b1f6d66`**

```powershell
(Get-Content -LiteralPath install.py).Count
(Get-Content -LiteralPath INSTALL.cmd).Count
(Get-Content -LiteralPath README.md).Count
git diff --numstat b1f6d66 -- install.py INSTALL.cmd README.md test_traodoi.py
```

Expected: `install.py <= 460`, `INSTALL.cmd <= 20`, `README.md <= 120`, exactly 11 new test methods. Stop before adding any production line above the hard cap; do not compress unrelated statements to evade it.

- [ ] **Step 3: Audit ownership and source independence**

```powershell
rg -n "Desktop\\CODE|C:\\Users\\Admin|salework-auto" install.py INSTALL.cmd README.md
rg -n "TRAODOI_CONNECT_START|TRAODOI_CONNECT_END|WindowsApps|PythonCore/3" install.py INSTALL.cmd test_traodoi.py
```

Expected: no personal/source project path; exact marker pair; safe launcher literals; all installed hooks/shortcut commands are generated from resolved installed paths.

- [ ] **Step 4: Ask Claude to review the exact uncommitted working tree**

Report baseline SHA, production/test numstat, exact 11 tests, full-suite/syntax/diff output, line counts, ZIP allowlist/privacy results, and the deferred visual acceptance items. Claude reviews only; Codex retains implementation ownership. Do not commit until Claude reports no blocker.

### Task 8: Commit Package D and stop at the clean-Windows acceptance gate

**Files:**
- Commit: `INSTALL.cmd`, `install.py`, `README.md`, `test_traodoi.py`
- Deliver: `dist/TraoDoi-Windows-v1.zip`

- [ ] **Step 1: Re-run verification after review fixes**

Repeat Task 7 Steps 1-3 and rebuild/reverify the ZIP from the reviewed bytes.

- [ ] **Step 2: Create one normal implementation commit**

```powershell
git add -- INSTALL.cmd install.py README.md test_traodoi.py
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
- doctor detects one deliberately broken owned path;
- uninstall removes owned assets while preserving `%USERPROFILE%\.traodoi`.

The owner explicitly deferred the real multi-project switch test; report it as an open acceptance risk, not as passed.

- [ ] **Step 4: Hand off the ZIP**

Provide the absolute ZIP path, its SHA-256, exact prerequisites, the documented duplicate-window warning, and the three recipient steps: extract, double-click `INSTALL.cmd`, open the TraoDoi shortcut. State clearly that GitHub/public release, bundled-Python EXE/MSI, and the focused single-instance fix are deferred.
