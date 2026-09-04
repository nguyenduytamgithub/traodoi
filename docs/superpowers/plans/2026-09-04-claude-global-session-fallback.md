# Claude Global Session Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an explicitly bound Claude session operate from a different hook cwd only when that session identifies exactly one enabled Claude binding globally.

**Architecture:** Preserve cwd-plus-session lookup as the first and authoritative path. If it has no match, take one validated enabled-binding snapshot and accept the fallback only when exactly one Claude binding has the requested session id; zero or multiple matches remain a clean no-op. Existing exact project/channel generation checks and endpoint guards continue to protect both hook side effects.

**Tech Stack:** Python 3.14 standard library and `unittest`.

---

### Task 1: Prove hook fallback and ambiguity behavior

**Files:** `test_adapters.py`

- [x] Add a SessionStart test whose foreign cwd has no binding and whose session id has one enabled binding; assert joined context identifies the standalone project/channel.
- [x] Add a SessionStart test with two enabled bindings for the same session and a foreign cwd; assert `{}` and no runner invocation.
- [x] Add a Stop test whose foreign cwd has no binding and whose session id has one enabled binding; assert the exact standalone wake is notified.
- [x] Add a Stop test with two enabled bindings for the same session and a foreign cwd; assert no reminder and the standalone wake remains pending.
- [x] Run all four tests and confirm RED because both hooks stop after the cwd lookup misses.

### Task 2: Implement unique global fallback

**Files:** `traodoi_bridge.py`, `hooks/claude_session_start.py`, `hooks/claude_stop.py`

- [x] Add a registry method that validates agent/session, filters one enabled snapshot globally, and returns a binding only for exactly one match.
- [x] In SessionStart and Stop, invoke that method only after `find_enabled_session(cwd, ...)` returns no exact match.
- [x] Run the four regressions and the existing Claude hook suite to GREEN.

### Task 3: Verify and commit

**Files:** this plan

- [x] Run the full suite, temporary-home full suite, `py_compile`, `git diff --check`, and `codegraph sync`.
- [x] Review the scoped diff and preserve the separate live-evidence commit unchanged.
- [x] Create a new commit without amend/push and include `Co-Authored-By: Codex <codex@openai.com>`.
