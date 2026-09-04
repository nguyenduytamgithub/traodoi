# Connected Bridge Second Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make wake delivery project/channel exact, retry Claude notification safely, recover all scoped bindings, migrate the deployed wake schema, cover trailing metadata, and strengthen installer concurrency.

**Architecture:** Persist immutable context on delivery events and select a context-specific cursor so one wake cannot observe or advance another context. Keep wake notification retryable until exact join acknowledgement, enumerate enabled binding contexts for reconciliation, and migrate legacy wake records only when saved context proves their association. On Windows the installer holds exclusive handles on the actual targets and writes in place with flush/fsync after creating pre-write backups; this closes the compare/replace race while retaining a documented backup-based recovery path for power loss.

**Tech Stack:** Python 3.14 standard library, JSON/JSONL durable files, OS advisory locks, `unittest`.

---

### Task 1: Scoped delivery and all-binding reconciliation

**Files:** `test_traodoi.py`, `test_adapters.py`, `traodoi.py`, `traodoi_bridge.py`

- [ ] Add a failing A/B wake-id join test proving A output and cursor exclude B while B remains reconcilable.
- [ ] Add a failing GUI/controller test proving a missing A wake is rebuilt after app config switches to B.
- [ ] Add context-specific cursor selection and filter legacy events only through one explicit migration context.
- [ ] Enumerate enabled binding contexts and reconcile each once; keep Claude Stop scoped to its exact context.
- [ ] Run the new focused tests and existing delivery tests to green.

### Task 2: Claude at-least-once notification

**Files:** `test_adapters.py`, `hooks/claude_stop.py`, `traodoi_bridge.py`, `traodoi.py`

- [ ] Add failing tests for stderr/flush failure and a successful opaque wake-id reminder followed by exact join ack.
- [ ] Keep a notified wake retryable with bounded backoff until join acknowledgement; never finalize it as dispatched before exit-2 signaling.
- [ ] Put only opaque `wake_id` in the reminder and preserve singleton/generation guards.
- [ ] Run Claude hook and exact join tests to green.

### Task 3: Wake schema migration and trailing metadata coverage

**Files:** `test_traodoi_bridge.py`, `test_traodoi.py`, `traodoi_bridge.py`, `traodoi.py`

- [ ] Add a failing exact deployed-v1 fixture test for deterministic saved-context migration and unprovable association preservation/DEGRADED reporting.
- [ ] Introduce a wake-specific schema version and migration path without discarding evidence.
- [ ] Add a failing decision-message plus trailing-meta coverage test.
- [ ] Compute event coverage through trailing non-deliverable records only after every earlier deliverable entry is advanced.
- [ ] Run wake and join tests to green.

### Task 4: Installer late-edit safety

**Files:** `test_install.py`, `install.py`, `README.md`, `docs/TRAODOI.md`

- [ ] Add failing forward-write and rollback tests that inject an external edit after the old compare point.
- [ ] Hold per-target OS file guards across snapshot/compare/in-place write/rollback and use the same exclusive handle throughout.
- [ ] Reject late external edits and report partial rollback plus backup paths; document that the Windows in-place write relies on the pre-write backup for power-loss recovery.
- [ ] Run installer tests to green.

### Task 5: Verification and commit

**Files:** `docs/ACCEPTANCE.md` and all changed sources/tests

- [ ] Update only claims proved by the new tests; retain live queue/eight-hour/legacy automation limitations.
- [ ] Run focused tests, normal full suite, temporary `TRAODOI_HOME` full suite, `py_compile`, `git diff --check`, and `codegraph sync`.
- [ ] Review the diff for cross-context cursor or lock-order regressions.
- [ ] Commit without amend/push and include `Co-Authored-By: Codex <codex@openai.com>`.
