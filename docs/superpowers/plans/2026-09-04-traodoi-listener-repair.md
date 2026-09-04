# TraoDoi Listener Repair Plan

**Goal:** A new Claude/Codex task gets the selected TraoDoi thread and later messages while the GUI remains open, without false status or background-framework expansion.

**Design:** JSONL/cursors stay authoritative. SessionStart prints the selected thread in full. Claude uses one OS-released per-session file lock and an in-process baseline. GUI state comes only from binding/unread facts. Codex resolves its installed executable and never marks a failed spawn as queued.

### 1. Full brief and factual status

Files: `traodoi.py`, `traodoi_bridge.py`, `test_traodoi.py`, `test_traodoi_bridge.py`

- [ ] RED: a consumed channel is fully printed for a new session; other open threads show only unread ID/count without moving their cursors.
- [ ] RED: status cases are `OFF`, `BOUND`, `CO TIN CHUA DOC`, `STALE/ERROR`; bad `at` omits age without losing unread state.
- [ ] Implement SessionStart-only full read/backlog summary and JSONL-derived status.
- [ ] Re-run focused tests.

### 2. Claude waiter lifecycle

Files: `traodoi.py`, `traodoi_bridge.py`, corresponding tests

- [ ] RED: SessionStart baseline ignores history but wakes on a later post.
- [ ] RED: only one waiter owns a session lock; stale app or changed binding exits and releases it.
- [ ] RED: `stop_hook_active` plus unread returns normally; a clean cursor rearms for the next batch.
- [ ] Implement one async listener mode with a local count baseline and per-session file lock. Recheck app/binding/unread after lock acquisition.
- [ ] Keep Stop fail-soft; add no watermark, receipt, retry loop, daemon, or scheduler state.
- [ ] Re-run focused lifecycle tests.

### 3. Codex queue correctness

Files: `traodoi_bridge.py`, `traodoi.py`, bridge tests

- [ ] RED: find versioned `%LOCALAPPDATA%/OpenAI/Codex/bin/*/codex.exe`; spawn failure preserves the prior marker and yields `WAKE_ERROR`.
- [ ] RED: one failed batch is not relaunched every GUI refresh; a later batch remains eligible.
- [ ] Implement minimal executable discovery and explicit queued/idle/error result.
- [ ] Re-run focused tests.

### 4. Cutover and prove

- [ ] Add a Claude SessionStart `asyncRewake` listener while preserving sync brief and Stop hooks.
- [ ] Run full unittest, AST/import, and CodeGraph sync.
- [ ] Keep cumulative production/test/doc additions within +240/+200/+100.
- [ ] Prove Salework/Firebase files unchanged.
- [ ] Restart only TraoDoi GUI; live-check full brief, later wake, second wake, app-close exit, factual status, and Codex queue.
- [ ] If old HEAD is still unpublished, amend only local commit 3 to retain exactly three commits; never force-push.
- [ ] Delete temporary listener automation only after live checks pass.
