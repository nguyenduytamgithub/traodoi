# TraoDoi Package A Bindings and Status Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox checkpoints. This task stays in the current Codex session; Claude reviews the uncommitted implementation through TraoDoi.

**Goal:** Preserve per-project Claude/Codex bindings across GUI restarts and report connection state without treating process launch as acknowledgement.

**Architecture:** Keep `app.json` as live-process state and add a strictly validated `bindings.json` as durable per-project memory. Restore only the canonical current project's sessions. Derive GUI status from remembered sessions, unread age, wake errors, and cursor advancement; no daemon, poller, project switcher, or installer work.

**Tech Stack:** Python 3.14, Tkinter, JSON files with atomic replacement, `unittest`.

---

## Scope and hard limits

- Production files: `traodoi.py`, `traodoi_bridge.py` only.
- Test files: `test_traodoi.py`, `test_traodoi_bridge.py` only.
- Production insertions from the package-A start SHA: target 70, hard stop 100.
- New test cases: maximum 8.
- Exactly one implementation commit, only after Claude reviews the uncommitted tree.
- Do not implement project-switch UI, Salework cleanup, installer/public packaging, or a background listener.

### Task 1: Lock the regression contract with failing bridge tests

**Files:**
- Modify: `test_traodoi_bridge.py`

- [x] Record the package-A start SHA and create an isolated temporary `RuntimePaths`; never use the real `~/.traodoi`.
- [x] Change `test_app_binding_and_status_follow_the_visible_app_lifecycle` so a new PID for the same canonical project preserves both sessions.
- [x] Add one A→B→A test: bind distinct sessions for A and B, touch each project, then prove A restores only A and B restores only B.
- [x] Add one schema test covering missing-file initialization and invalid existing top-level/project records; invalid data must raise `InvalidStateError` and must not populate `app.json` with another project's session.
- [x] Add one table-driven listener-status test for `CHƯA KẾT NỐI`, `ĐÃ NHỚ, CHƯA KIỂM TRA`, `ĐANG GỌI`, `ĐÃ ĐỌC`, 45-second `KHÔNG PHẢN HỒI`, and immediate `KHÔNG PHẢN HỒI (WAKE_ERROR)`.
- [x] Run `python -m unittest test_traodoi_bridge` and save the failing output as the TDD red evidence. Stop if the new assertions do not fail against the pre-change implementation.

### Task 2: Implement durable per-project bindings in the bridge

**Files:**
- Modify: `traodoi_bridge.py`

- [x] Add `bindings_file` to `RuntimePaths` and a v1 empty document with exact keys `version`, `last_project`, and `projects`.
- [x] Canonicalize project directories with resolved paths and Windows case normalization; require an existing directory before it becomes a durable key.
- [x] Add strict read/validation helpers: a missing file creates/returns valid v1 state; an existing non-mapping, wrong version, unexpected key, invalid project key, or non-null/non-string session raises `InvalidStateError`.
- [x] Add a small atomic update helper that stores only `claude_session` and `codex_session` under the canonical project and updates `last_project`.
- [x] Update `touch_app`: ignore PID when deciding whether the canonical project is unchanged; otherwise restore only that project's remembered sessions, then write the six-field `app.json` live state.
- [x] Update `bind_session`: retain the existing live PID/project/channel guards, persist the selected project's binding, then update `app.json`; never fall back to `last_project` for a different explicit project.
- [x] Run `python -m unittest test_traodoi_bridge`; require all bridge tests green before GUI wiring.

### Task 3: Make GUI status honest and verify the complete package

**Files:**
- Modify: `traodoi_bridge.py`
- Modify: `traodoi.py`
- Modify only if GUI behavior needs direct coverage: `test_traodoi.py`

- [x] Extend `listener_status` with optional ephemeral verification inputs: baseline cursor and wake error. Return the five approved states; `WAKE_ERROR` is detail on `KHÔNG PHẢN HỒI`, not a sixth state.
- [x] Status precedence: no session → `CHƯA KẾT NỐI`; invalid/stale/wake failure → `KHÔNG PHẢN HỒI`; unread younger than 45 seconds → `ĐANG GỌI`; unread at least 45 seconds → `KHÔNG PHẢN HỒI`; cursor beyond baseline → `ĐÃ ĐỌC`; otherwise → `ĐÃ NHỚ, CHƯA KIỂM TRA`.
- [x] In `cmd_view`, keep cursor baselines and wake errors only in `state_ref`. Capture restored-session baselines at process start, do not persist verification state, and do not treat successful `Popen` as acknowledgement.
- [x] Show conditional guidance only when needed: Claude must open/resume and type a sentence so the Stop listener runs; Codex must open the correct task and send “đọc TraoDoi”.
- [x] Run focused tests: `python -m unittest test_traodoi_bridge test_traodoi`.
- [x] Run the full suite: `python -m unittest discover -p "test_*.py"`.
- [x] Measure scope from the recorded start SHA: `git diff --numstat <SHA> -- traodoi.py traodoi_bridge.py`; stop before review if production insertions exceed 100.
- [x] Verify `git diff --name-only <SHA>` contains only the approved package-A files and this plan; inspect the complete diff for debug code, minification, broad exception swallowing, or weakened validation.
- [x] Ask Claude to review the uncommitted working tree and independently run the isolated restart/A→B→A scenarios. Address only verified in-scope findings and rerun all checks.
- [x] After Claude approves, create one implementation commit with a Vietnamese summary and `Co-Authored-By` trailer. Stop for the owner's live test; do not start packages C, B, or D.
