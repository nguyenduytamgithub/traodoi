# Stale Agent Binding Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the agent session the user directly interacts with recover a stale TraoDoi project binding without allowing delayed background events or ordinary reads to steal it.

**Architecture:** Claude renews ownership only from `UserPromptSubmit`, which identifies an actively used session; `Stop` remains an exact-owner check. Codex renews ownership from installed turn instructions on direct non-wake turns, while wake reads remain exact-session-only.

**Tech Stack:** Python 3, standard-library JSON/subprocess hooks, `unittest`, Nuitka/NSIS packaging.

---

### Task 1: Lock Claude recovery with failing tests

**Files:**
- Modify: `test_traodoi.py`

- [x] Add `test_user_prompt_submit_rebinds_stale_claude_session` with a live app bound to `claude-old`; invoke `UserPromptSubmit` from `claude-new`; require advisory context and a persisted `claude-new` binding.
- [x] Add `test_delayed_old_stop_cannot_reclaim_new_claude_binding`; after the takeover, invoke a zero-timeout Stop from `claude-old`; require no wake and preservation of `claude-new`.
- [x] Run `python -m unittest test_traodoi.TraoDoiGovernanceTests.test_user_prompt_submit_rebinds_stale_claude_session test_traodoi.TraoDoiGovernanceTests.test_delayed_old_stop_cannot_reclaim_new_claude_binding` and confirm the first test fails because the current hook returns empty output.

### Task 2: Implement the minimal Claude takeover

**Files:**
- Modify: `traodoi.py`

- [x] In the `UserPromptSubmit` branch, replace the exact-owner lookup with `bind_session`; keep its live app/channel checks and all advisory peek behavior.
- [x] Leave the `Stop` branch on `active_channel` so an old delayed hook remains harmless.
- [x] Re-run the two focused tests and the existing hook lifecycle tests; require PASS.

### Task 3: Make Codex direct turns self-heal

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi.py`

- [x] Add assertions that the managed block says every direct non-wake user turn runs the exact `join ... --bind` command, while `[TRAODOI_WAKE]` runs the same command without `--bind`.
- [x] Run the marker test and confirm it fails on the old first-turn-only wording.
- [x] Update only the managed instruction wording, then rerun marker and installer integration tests.

### Task 4: Verify, review, package, and install

**Files:**
- No additional source files unless a verified test failure requires an in-scope correction.

- [x] Run `python -m unittest test_traodoi_bridge test_traodoi`.
- [x] Run `python -m unittest discover -p "test_*.py"`.
- [x] Run `python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py` and `git diff --check`.
- [ ] Ask Claude to review the exact diff and evidence when TraoDoi emits a valid reply/review command; fix only verified in-scope findings.
- [x] Build and verify the EXE runtime and Setup package with repository commands.
- [x] Install the verified package, restart the single GUI, and confirm the installed build id, hooks, managed Codex block, and current project binding.
