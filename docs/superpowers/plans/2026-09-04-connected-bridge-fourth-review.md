# Connected Bridge Fourth Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep current-version explicitly unscoped threads outside every project while resolving migrated legacy threads solely through their durable legacy marker.

**Architecture:** Represent explicit unscoped scope as a distinct internal state rather than overloading `None`, and propagate that distinction through append, wake creation, and delivery filtering. Load an existing `legacy-context.json` independently of mutable app configuration; consult mutable context only when a missing legacy marker must be created.

**Tech Stack:** Python 3.14 standard library, JSON/JSONL durable files, existing file locks, `unittest`.

---

### Task 1: Immutable explicit-unscoped state

**Files:** `test_traodoi.py`, `traodoi_bridge.py`, `traodoi.py`

- [x] Add a real CLI regression: create without app context, later bind/save A, prove joins and cursors for A exclude it, then post and prove all events remain unscoped with no A wake.
- [x] Run the regression and confirm it fails by absorbing the thread into A.
- [x] Return a distinct internal sentinel for a valid explicit-unscoped marker; reject any contradictory scoped event in that thread.
- [x] Preserve the resolved-none result through `_EventSequence` so wake creation does not fall back to mutable app config.
- [x] Run connected CLI, delivery, and governance tests to green.

### Task 2: Legacy marker independent of app config

**Files:** `test_traodoi.py`, `traodoi_bridge.py`, `traodoi.py`

- [x] Add missing and malformed app-config regressions with valid marker A plus legacy unscoped threads; post must inherit A and B must not observe them.
- [x] Run the regressions and confirm they fail because `_append` never loads the existing marker without a current app context.
- [x] Expose a validated legacy-context read and load it before resolving/creating mutable app context.
- [x] Pin only when no legacy marker exists and a valid current context is available.
- [x] Run legacy migration and cross-project delivery tests to green.

### Task 3: Verification and commit

**Files:** `docs/ACCEPTANCE.md`, this plan

- [x] Record only fresh verified evidence and retain all live/uninstalled limitations.
- [x] Run focused tests, full normal suite, full temporary `TRAODOI_HOME` suite, `py_compile`, `git diff --check`, and `codegraph sync`.
- [x] Request independent code review and resolve all in-scope Critical/Important findings.
- [x] Commit a new changeset without amend/push and include `Co-Authored-By: Codex <codex@openai.com>`.
