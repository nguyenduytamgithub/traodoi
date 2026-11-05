# Desktop launch reservation implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans inline. Existing CHỐT29 authorizes this GĐ1 work.

**Goal:** Keep both current receiving sessions and the old work intact while selected new Desktop sessions prepare, fail, retry or return late.

**Architecture:** Store nonce-scoped request receipts under the existing BUS and serialize changes with `_project_state_transaction`. `bind_session` consults the active reservation before changing ownership; an unchanged current session may read while preparation proceeds. No new process/service or app-state schema expansion. Publication remains a separate follow-up integration and cannot occur through these preparation APIs.

**Tech Stack:** Existing Python standard library, bridge locks and atomic JSON writes, unittest with disposable BUS/project.

## Global Constraints

- Modes are `current/claude/codex/both`; `current` continues the existing path without a launch reservation.
- Preparing/ready/failed/uncertain reservations cannot transfer bindings or publish/close work.
- Every ready receipt matches request/project/work/agent/attempt/binding_revision; old sessions are rejected.
- Retry is explicit and allowed only for a definite failure, never an uncertain send; retry invalidates that agent's old attempt and retains the other agent's ready receipt.
- The Desktop capability gate is still pending folder permission; these checks prove storage/fencing only, not native Desktop launch.

### Task 1: Durable preparation and identity receipts

**Files:** Create `traodoi_launch.py`, `test_launch_reservation.py`.

**Interfaces:** `LaunchManager(paths).prepare(project, request_id, work_id, agents, owner_action_hash=..., now=None, timeout=600)`; `.read(project, request_id=None)`; `.ready(project, request_id, agent, session, attempt_id, work_id=..., binding_revision=..., now=None)`; `.fail(project, request_id, agent, attempt_id, message, uncertain=False)`; `.retry(project, request_id, agent)`; `.cancel(project, request_id)`; `.require_ready(project, request_id, owner_action_hash=..., now=None)`.

- [x] Add tests using actual temporary files/bridge bindings: both agents must be ready before `require_ready`, and their readiness never changes the current bindings or channel.
- [x] Verify the tests fail because reservation behavior is absent, then implement the minimal state transitions using existing atomic writes/locks. Missing module RED9; implemented storage then real bind integration RED3; guard made those cases GREEN.
- [x] Add focused behavior cases: stale request/work/revision, old-session receipt, heartbeat/restart, failed-agent retry with late prior attempt, uncertain retry refusal, cancellation and malformed stored data. Latest `python -m unittest test_launch_reservation -v`:15tests2.012s,OK. Windows log stored externally; no Desktop runtime claim.

### Task 2: Fence normal joins during preparation

**Files:** Modify `traodoi_bridge.py:bind_session`, `install.py:RUNTIME_FILES`; extend `test_launch_reservation.py`. The source installer must copy the new dependency; an isolated child process must bind using only copied runtime files.

**Interfaces:** `binding_reserved(paths, project)` returns whether an active reservation prevents a normal binding change. `bind_session` still handles normal projects exactly as before when no reservation exists.

- [x] Write a failing integration test: prepare both, try binding late old/new sessions, and verify both original sessions and revision remain unchanged. Reconnecting an original current session may return its current channel without changing revision.
- [x] Add the reservation guard before the first binding mutation. Fail closed on malformed reservation data. Do not change cursor, wake or ownership elsewhere. Source-installer isolated child RED ModuleNotFoundError; add traodoi_launch.py to RUNTIME_FILES; actual copied runtime binds GREEN without repository imports.
- [x] Run the new tests plus existing auto-connect, initial-connection and direct-worktree handover suites. Windows combined with installer:67tests22.423s,OK7Macskips; final validator hardening reran all15reservation tests,OK2.012s. Logs: `C:\Users\Admin\.traodoi\investigations\20261105-v4-codex\launch-reservation-windows.log` and `launch-reservation-core-windows.log`. CodeGraph synchronized and focused integration inspected. Mac check and publication/GUI/Telegram remain follow-up.

### Follow-up gate

Desktop native delivery/identity verification, GUI/OwnerActions/Telegram integration and publication recovery must be implemented and peer-reviewed before this becomes a user-facing new-work option. No claim of completed GĐ1 or 4.0 is made by these storage tests.
