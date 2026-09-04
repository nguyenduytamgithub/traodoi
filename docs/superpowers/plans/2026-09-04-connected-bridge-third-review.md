# Connected Bridge Third Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make legacy association, join ownership, and thread scope immutable across GUI context switches without changing live user configuration.

**Architecture:** Pin a v1 wake's migration context durably before rewriting the wake schema, and use that immutable marker thereafter. Serialize the whole join delivery/cursor/ack transaction with the binding endpoint guard. Derive every existing thread's project/channel from its own durable event history so later posts and decisions never inherit mutable GUI selection.

**Tech Stack:** Python 3.14 standard library, JSON/JSONL durable files, existing endpoint/file locks, `unittest`.

---

### Task 1: Atomic v1 legacy association

**Files:** `test_traodoi_bridge.py`, `test_traodoi.py`, `traodoi_bridge.py`

- [x] Add an exact v1 fixture regression that migrates under saved A, switches the saved GUI context to B, then proves only A can deliver and acknowledge the legacy payload.
- [x] Add a write-failure regression proving both the v1 outbox bytes and absent legacy marker remain unchanged.
- [x] Under deterministic lock order, persist `legacy-context.json` before converting the outbox; prefer an existing immutable marker and reject mismatches as `DEGRADED`.
- [x] Run the two migration regressions and existing v1 compatibility tests to green.

### Task 2: Join ownership transaction

**Files:** `test_traodoi.py`, `traodoi.py`, `traodoi_bridge.py`

- [x] Add a synchronized takeover regression at the boundary immediately before delivery: the takeover must wait for old-owner output/cursor/ack, or the old join must reject before consuming.
- [x] Acquire the exact endpoint guard after bind/token resolution, re-read the exact session/generation, and hold it through `deliver_unread` plus exact wake acknowledgement.
- [x] Preserve lock order `endpoint -> registry -> cursor -> event sequence -> thread` and keep adapter subprocess execution outside unrelated global locks.
- [x] Run join, takeover, cursor, and wake-ack tests to green.

### Task 3: Immutable thread context

**Files:** `test_traodoi.py`, `traodoi.py`, `traodoi_bridge.py`

- [x] Add CLI regressions for `new A -> switch B -> post/decide same thread`, asserting every new event remains scoped to A and B delivery/cursor remain untouched.
- [x] Add a wake-A reply regression proving post resolution uses the thread's A scope after GUI switches to B.
- [x] Derive one immutable scope from existing thread events; use the durable legacy marker for fully unscoped migrated threads and reject mixed/partial evidence without appending.
- [x] Stamp every post/decision/meta update with that derived scope rather than mutable app config.
- [x] Run governance and cross-project delivery tests to green.

### Task 4: Truthful evidence and verification

**Files:** `README.md`, `docs/TRAODOI.md`, `docs/ACCEPTANCE.md`, `docs/superpowers/plans/2026-09-04-connected-bridge-second-review.md`

- [x] Remove stale PID/build claims and state explicitly that relaunch/reinstall awaits review approval.
- [x] Correct installer documentation to exclusive Windows in-place handles, pre-write backups, and power-loss recovery.
- [x] Run focused tests, full normal suite, full temporary `TRAODOI_HOME` suite, `py_compile`, `git diff --check`, and `codegraph sync`.
- [x] Commit a new changeset without amend/push and include `Co-Authored-By: Codex <codex@openai.com>`.
