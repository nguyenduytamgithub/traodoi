# Project Window And Thread Lifecycle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver one window and one active work item per project, explicit owner lifecycle controls, recoverable history filters, and one-way agent reports for closed assigned work.

**Architecture:** Store live app state and OS locks per canonical project while preserving a read-only legacy migration path. Keep chat messages and reports in separate folded collections and combine them only in a display timeline, so reply attribution remains byte-for-byte compatible in meaning. Put lifecycle rules in pure helpers and commands; the Tk GUI only confirms owner choices and invokes those commands.

**Tech Stack:** Python 3.14 standard library, Tkinter, append-only JSONL, Windows `msvcrt`, `unittest`, Nuitka, NSIS.

---

### Task 1: Project-scoped app state and one-window lock

**Files:**
- Modify: `traodoi_bridge.py`
- Modify: `traodoi.py`
- Test: `test_traodoi_bridge.py`
- Test: `test_traodoi.py`

Target API and core assertion:

```python
def project_window_lock(paths, project): ...
def request_project_focus(paths, project): ...
def consume_project_focus(paths, project): ...

touch_app(paths, project_a, "a", pid=1, now=100)
touch_app(paths, project_b, "b", pid=2, now=100)
self.assertEqual("a", active_channel(paths, "codex", project_a, "codex-a", now=101))
self.assertEqual("b", active_channel(paths, "codex", project_b, "codex-b", now=101))
```

- [ ] Write failing tests proving two projects retain independent channels/sessions, legacy `app.json` is imported only for its matching project, the same-project window lock is exclusive, another project lock is independent, and a focus request is consumed once.
- [ ] Run `python -m unittest test_traodoi_bridge.ProjectRuntimeTests` and confirm failures are caused by missing project-scoped state/lock APIs.
- [ ] Add `RuntimePaths.app_file(project)`, project-key hashing, project-aware `_read_app`, `touch_app`, `bind_session`, `active_channel`, `listener_status`, and `queue_codex_once`. Reuse `session_lock` for `project_window_lock`; add separate atomic focus-request helpers.
- [ ] Make `cmd_view` acquire the project lock before activation, request focus and exit when already held, consume focus requests during refresh, fix the project for that window, and replace `ĐỔI DỰ ÁN` with a launcher/focus action for another project.
- [ ] Run the focused bridge/view tests and commit the green change.

### Task 2: Explicit lifecycle and one active work item

**Files:**
- Modify: `traodoi.py`
- Modify: `test_traodoi.py`
- Modify: `test_trusted_decisions.py`
- Modify: `docs/TRAODOI.md`

Target lifecycle API and assertions:

```python
def active_thread_ids(project, *, exclude=None): ...
def cmd_close(args): ...
def cmd_reopen(args): ...

self.assertEqual(["waiting"], active_thread_ids(project))
with self.assertRaisesRegex(SystemExit, "VIỆC MỚI"):
    cmd_new(argparse.Namespace(..., from_gui=False))
cmd_decide(argparse.Namespace(thread="waiting", by="user", assignee="codex", ...))
self.assertEqual("open", fold(_read_events("waiting"))["status"])
```

- [ ] Write failing tests for `active_thread_ids`, GUI-only creation, create/reopen conflicts across both `open` and `awaiting_decision`, explicit close/reopen, `extend` not reopening, and `CHỐT` transitions: awaiting to open, open stays open, closed stays closed.
- [ ] Run the new lifecycle tests and confirm RED.
- [ ] Add pure lifecycle helpers plus `close` and `reopen` commands. Gate `new` behind an internal GUI flag that the CLI parser never supplies. Update GUI creation to supply it and update test fixtures to use direct owner setup helpers.
- [ ] Add the three list filters and pure control-state helper. Wire `ĐÓNG VIỆC`, `MỞ LẠI`, disabled closed chat, closed-owner CHỐT, awaiting/pending-work confirmations, and rollback reopening when replacement creation fails.
- [ ] Update `docs/TRAODOI.md` so agents are never instructed to create work and owner lifecycle is described through the GUI.
- [ ] Run focused lifecycle/governance tests and commit the green change.

### Task 3: One-way reports without reply-index churn

**Files:**
- Modify: `traodoi.py`
- Modify: `install.py`
- Modify: `test_traodoi.py`
- Modify: `test_reply_attribution.py`
- Modify: `test_traodoi_exe.py`

Target report API and invariants:

```python
def cmd_report(args): ...

before = list(fold(_read_events("work"))["messages"])
cmd_report(argparse.Namespace(
    thread="work", sender="codex", decision_index=2,
    status="done", text="Đã hoàn tất", file=None,
))
after = fold(_read_events("work"))
self.assertEqual(before, after["messages"])
self.assertEqual("report", after["timeline"][-1]["kind"])
self.assertEqual("done", after["reports"][-1]["status"])
```

- [ ] Write failing tests for separate `reports` and append-ordered `timeline`, report authority, duplicate rejection, `needs_user` then `done`, unchanged message indexes/reply status, no agent wake/actionable effect, generated frozen report commands, and GUI/show rendering labels.
- [ ] Run the report and reply-attribution tests and confirm RED.
- [ ] Implement `cmd_report`, report validation, saved receipt, folded reports/timeline, rendering, list marks, refresh signature, and pending-assignee calculation. Generate `done` and `needs_user` commands only beside a fresh assigned owner decision.
- [ ] Extend the installed Codex/Claude protocol text to require generated report commands and success receipts while preserving existing POST/ACK wording and frozen snapshots.
- [ ] Run focused report, attribution, installer, and EXE contract tests and commit the green change.

### Task 4: Full verification and Claude review

**Files:**
- Verify all changed source, tests, and docs.

Acceptance check:

```python
self.assertEqual(before_reply_status, reply_status(after_state, "codex"))
self.assertFalse(actionable_for(after_state, "claude", seen=len(after_state["messages"])))
```

- [ ] Run `python -m unittest test_traodoi test_traodoi_bridge test_reply_attribution test_trusted_decisions test_traodoi_exe`.
- [ ] Run `python -m unittest discover -p "test_*.py"`, `python -m py_compile traodoi.py traodoi_bridge.py install.py traodoi_exe.py build_exe.py`, and `git diff --check`.
- [ ] Sync CodeGraph, inspect the final diff, commit with a new descendant commit, and send the exact base/head range plus this spec to Claude through TraoDoi.
- [ ] Fix every verified Critical/Important finding with a RED/GREEN test and request re-review until PASS.

### Task 5: Build, install, and installed-runtime acceptance

**Files:**
- Build artifacts: `build/exe/**`
- Setup artifact: `dist/exe/TraoDoi-Setup.exe`
- Installed runtime: `%LOCALAPPDATA%/TraoDoi/app/**`

Installed CLI acceptance:

```powershell
$help = & "$env:LOCALAPPDATA\TraoDoi\app\TraoDoi.exe" --help | Out-String
foreach ($name in 'ack','close','reopen','report') {
    if ($help -notmatch "\b$name\b") { throw "Thiếu lệnh $name" }
}
```

- [ ] Preserve old untracked artifacts by moving only the verified repository-local `build` and `dist` directories to timestamped `*.pre-head-<sha>-*` siblings.
- [ ] Reuse the existing isolated Nuitka 4.2.1 and NSIS 3.12 toolchain; run `build_exe.py` with explicit interpreter and `--makensis` path.
- [ ] Run compiled `TraoDoi.exe --help`, runtime-manifest verification, setup privacy verification, and Defender scan.
- [ ] Run `TraoDoi-Setup.exe`, closing only the installed TraoDoi processes if the transactional installer reports a file lock, then rerun Setup once.
- [ ] Verify installed `TraoDoi.exe --help` contains `ack`, `close`, `reopen`, and `report`; verify installed runtime manifest/build ID and launch the GUI once for a smoke check without creating or posting customer/project messages.
