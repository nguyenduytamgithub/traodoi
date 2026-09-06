# TraoDoi Install And Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make installation path-safe and verifiable, make Claude read advisory channel context before direct prompts, recover unresponsive project windows safely, and provide separate close/reopen buttons.

**Architecture:** Add small injected probes around existing installer preflight and verification boundaries. Extend the hook dispatcher without changing consuming join semantics. Keep focus coordination in `traodoi_bridge.py`, Windows process verification in `traodoi.py`, and GUI callbacks explicit.

**Tech Stack:** Python 3.14, `unittest`, Win32 `ctypes`, Tkinter, Nuitka, NSIS.

---

### Task 1: Detect redirected installs and verify the final runtime

**Files:**
- Modify: `install.py`
- Modify: `traodoi_exe.py`
- Test: `test_traodoi_exe.py`
- Test: `test_traodoi.py`

- [ ] Add failing tests proving an injected final-path mismatch makes both preflights raise before app, backup, Claude settings, Codex rules, or shortcut mutation.
- [ ] Run the focused installer tests and confirm failure because no destination guard exists.
- [ ] Add `_final_path_from_handle`, `_probe_install_destination`, and `_require_unredirected_destination`; use `GetFinalPathNameByHandleW` on Windows and compare normalized final and intended parents.
- [ ] Run focused tests and confirm the guard passes and the error instructs the operator to run Setup outside Codex.
- [ ] Add a failing test where final runtime verification returns a manifest different from the payload after staging.
- [ ] Add `_verify_installed_exe(app, expected_manifest)` after atomic replacement and for same-build installs; expose the verified build receipt through `install_exe_cli`.
- [ ] Run `python -m unittest test_traodoi_exe.ExeInstallTransactionTests test_traodoi.TraoDoiInstallerTests` and commit Task 1.

### Task 2: Inject non-consuming context on UserPromptSubmit

**Files:**
- Modify: `install.py`
- Modify: `traodoi.py`
- Test: `test_traodoi.py`
- Test: `test_traodoi_exe.py`
- Test: `test_trusted_decisions.py`

- [ ] Add failing installer tests requiring exactly one owned `UserPromptSubmit` hook while unrelated hooks remain unchanged.
- [ ] Add failing hook tests that parse stdout JSON, find unread text in `hookSpecificOutput.additionalContext`, find no generated authority/reply/report commands, and confirm the cursor is unchanged.
- [ ] Extend `merge_claude_command` to manage `UserPromptSubmit` with a 10-second command hook.
- [ ] Add an advisory render flag that suppresses all generated commands while retaining visible unread content.
- [ ] Handle `UserPromptSubmit` before the SessionStart/Stop wait path and emit only structured JSON on stdout.
- [ ] Run `python -m unittest test_traodoi test_traodoi_exe test_trusted_decisions` and commit Task 2.

### Task 3: Add nonce acknowledgement and operator-gated focus recovery

**Files:**
- Modify: `traodoi_bridge.py`
- Modify: `traodoi.py`
- Test: `test_traodoi_bridge.py`
- Test: `test_traodoi.py`

- [ ] Add failing bridge tests for correlated request/ack records, wrong nonce rejection, and one-time consumption.
- [ ] Add owner record helpers with strict schemas for canonical project, instance ID, PID, executable, and timestamp.
- [ ] Add failing process tests proving stale owner, changed instance, wrong executable name, and image mismatch never invoke the terminator.
- [ ] Implement Win32 process image lookup and termination behind injected callables; require exact owner data and `TraoDoi-GUI.exe` immediately before termination.
- [ ] Add a failing GUI test showing a duplicate waits for ack and exposes recovery only after timeout; termination requires the operator callback.
- [ ] Replace immediate duplicate-window destruction with focus request, acknowledgement wait, recovery prompt, verified termination, and lock reacquisition.
- [ ] Run `python -m unittest test_traodoi_bridge test_traodoi` and commit Task 3.

### Task 4: Split close and reopen controls

**Files:**
- Modify: `traodoi.py`
- Test: `test_trusted_decisions.py`
- Test: `test_traodoi.py`

- [ ] Add failing tests that locate two distinct button objects and exercise independent `close_item` and `reopen_item` callbacks.
- [ ] Split `change_item_lifecycle` into callbacks that preserve the current close-warning and reopen-conflict behavior.
- [ ] Update `apply_item_controls` so exactly the valid action is enabled, and keep `MỞ LẠI · CẦN BẠN` on the reopen button.
- [ ] Run `python -m unittest test_trusted_decisions test_traodoi` and commit Task 4.

### Task 5: Verify, build, and request Claude review

**Files:**
- Verify all modified source, tests, spec, and plan files.

- [ ] Run `python -m unittest discover -p "test_*.py"` and require zero failures.
- [ ] Run `python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py`.
- [ ] Run `git diff --check` and inspect the complete diff against this plan.
- [ ] Build the standalone runtime and Setup with `python build_exe.py`, then run runtime and private-artifact verification.
- [ ] Send Claude the exact base/head commit and requirements through TraoDoi; address every Critical or Important finding and re-run affected tests.
- [ ] Run the full verification set again and use the generated TraoDoi report command. Do not run Setup or delete LocalCache from Codex.
