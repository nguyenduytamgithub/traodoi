# Trao Doi Connected Bridge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tách Trao Đổi thành repo Git độc lập và bổ sung kết nối opt-in, app-open-only cho đúng một phiên Claude/Codex trên mỗi kênh mà không polling theo lịch, không mất tin và không đụng mã Salework/Firebase.

**Architecture:** Giữ nguyên bus JSONL/cursor hiện có và đặt dữ liệu chạy ở `%LOCALAPPDATA%\TraoDoi`. Một module chuẩn-library quản lý app lease, binding có generation, clean-join token, cursor khóa nguyên tử và wake coalescing. GUI là vòng đời điều phối: mở thì gia hạn lease và dispatch wake, đóng thì listener tự dừng; Claude dùng SessionStart/Stop hooks, Codex dùng user-level no-op-first + `codex queue`.

**Tech Stack:** Python 3.14 standard library, `unittest`, Tkinter, JSONL, atomic `os.replace`, Windows process inspection, Git.

---

### Task 1: Standalone baseline and storage contract

**Files:**
- Copy baseline: `traodoi.py`, `test_traodoi.py`, `docs/TRAODOI.md`, `MO_TRAODOI.vbs`
- Create: `.gitignore`, `README.md`, `traodoi_bridge.py`
- Test: `test_traodoi_bridge.py`

- [ ] Copy the four existing Trao Đổi assets byte-for-byte from `salework-auto`; do not edit or delete their originals.
- [ ] Run `python -m unittest discover -p "test_*.py"` and record the baseline.
- [ ] Write failing tests for default home resolution, atomic JSON validation, and invalid mapping rejection.
- [ ] Run the focused tests and confirm they fail because the bridge module is absent.
- [ ] Implement minimal `RuntimePaths`, `read_mapping`, `write_mapping_atomic`, and `append_jsonl` helpers. Default runtime home is `%LOCALAPPDATA%\TraoDoi`; `TRAODOI_HOME` overrides it in tests.
- [ ] Run focused and full tests; commit on `codex/connected-bridge`.

### Task 2: App lease and one-active-session binding

**Files:**
- Modify: `traodoi_bridge.py`
- Test: `test_traodoi_bridge.py`

- [ ] Write failing tests for lease instance ownership, stale lease rejection, safe close, disabled/unbound no-op, generation takeover, and compare-and-swap clean token claim.
- [ ] Verify the tests fail for missing behavior.
- [ ] Implement `AppLease` with `instance_id`, `pid`, `started_at`, `heartbeat_at`, and `bus_path`; heartbeat writes atomically and close only removes the matching instance.
- [ ] Implement bindings keyed by canonical `(project_root, channel_id, agent)` with exactly one active `session_id`, `generation`, `enabled`, `last_seen`, adapter receipt and optional one-use clean token.
- [ ] Reject malformed persistent mappings instead of using `value or {}`.
- [ ] Run focused and full tests; commit.

### Task 3: Locked cursor snapshots and coalesced wake outbox

**Files:**
- Modify: `traodoi_bridge.py`, `traodoi.py`
- Test: `test_traodoi_bridge.py`, `test_traodoi.py`

- [ ] Write failing tests proving ordered batch reads, cursor advancement only after a complete snapshot, messages arriving after the snapshot remain unread, self-sender filtering, one pending wake per generation, compare-id clear, and malformed JSON reports DEGRADED without advancing.
- [ ] Verify RED.
- [ ] Implement a per-channel/agent lock with bounded stale-lock recovery, atomic cursor saves, and append-only event sequencing compatible with migrated thread files.
- [ ] Implement wake claim/outbox keyed by `(channel, agent, generation)`; notifier never advances cursor and ambiguous dispatch never loops aggressively.
- [ ] Integrate post/new/decide paths so one logical batch produces at most one wake per recipient.
- [ ] Run focused and full tests; commit.

### Task 4: Join command, truthful status, and GUI lifecycle

**Files:**
- Modify: `traodoi.py`, `traodoi_bridge.py`, `MO_TRAODOI.vbs`
- Test: `test_traodoi_bridge.py`, `test_traodoi.py`

- [ ] Write failing tests for `join --as`, project/session discovery, inactive-project no-op, active-session refusal, clean-token takeover, context output, and status labels CONNECTED/BUSY/DEGRADED/DISCONNECTED.
- [ ] Verify RED.
- [ ] Add CLI commands `join`, `bind`, `unbind`, and `status`; `join` must return structured context and never claim another active endpoint without a valid token or explicit takeover.
- [ ] Make `view` own/refresh/release the app lease through Tk callbacks; no daemon and no scheduler.
- [ ] Add minimal GUI controls for current-session continuation versus clean-session token. Keep all existing governance controls.
- [ ] Update launcher to run the standalone absolute repo path and update README/user guide.
- [ ] Run focused and full tests; commit.

### Task 5: Codex and Claude delivery adapters

**Files:**
- Modify: `traodoi_bridge.py`
- Create: `hooks/claude_session_start.py`, `hooks/claude_stop.py`, `install.py`
- Test: `test_adapters.py`, `test_install.py`

- [ ] Inspect current official hook/CLI contracts and local settings without exposing secrets.
- [ ] Write failing tests with fake executables/settings for Codex queue argv, delivery receipt, missing binary/version DEGRADED, Claude SessionStart `additionalContext`, Stop `asyncRewake`, singleton generation checks, app-close exit and self-message suppression.
- [ ] Verify RED.
- [ ] Implement Codex adapter using the resolved local `codex.exe queue --thread ... --message ...` and a short wake token only.
- [ ] Implement Claude hooks so SessionStart performs join itself and outputs structured `additionalContext`; Stop waiter exits cleanly when lease/generation changes and rewakes only for opponent/user messages after the cursor.
- [ ] Implement idempotent marker-managed installation with backup/rollback for user-level Claude settings and Codex `AGENTS.md`. Never write to a project `AGENTS.md` or `CLAUDE.md`.
- [ ] Run focused and full tests; commit.

### Task 6: Migration, acceptance and cutover

**Files:**
- Modify: `README.md`, `docs/TRAODOI.md`
- Create: `docs/ACCEPTANCE.md`
- Test: all test files

- [ ] Write the T01-T14 acceptance matrix covering: unbound zero wake; app lease expiry; Claude automatic context; Codex first-turn join; one active chat; ten-message coalescing while busy; post-snapshot delivery; STOP priority metadata; GUI crash; Codex queue; Claude long-idle status; malformed JSON; rollback; and one-use clean token.
- [ ] Run all automatable tests in a temporary `TRAODOI_HOME` and one disposable end-to-end adapter smoke test where safe. Never invoke campaign/Playwright/Firebase code.
- [ ] Migrate the current bus by copy with a timestamped backup; do not delete the old bus during this rollout.
- [ ] Install user-level hooks/rule, bind the current project/channel/session endpoints, open the standalone GUI and confirm truthful status. Keep Claude long-idle capability DEGRADED until the long-duration acceptance test actually passes.
- [ ] After event-driven Codex delivery is proven, delete the one-minute Codex heartbeat automation and stop only exact legacy Trao Đổi watcher processes.
- [ ] Verify `git -C C:\Users\Admin\Desktop\CODE\salework-auto status --short` is unchanged from the recorded baseline and no campaign/Firebase file changed.
- [ ] Run final full tests, review repository diff and commit documentation/acceptance evidence.

### Completion gates

- [ ] App close causes listeners to stop/no-op within 30 seconds.
- [ ] Unbound projects cause zero wake.
- [ ] One project/channel/agent has one active endpoint.
- [ ] Ten incoming messages coalesce to one wake and remain ordered/durable.
- [ ] No repeating schedule is used.
- [ ] No Salework, campaign or Firebase source/config file is modified.
- [ ] The UI never reports CONNECTED for an unverified adapter.
- [ ] Standalone Git repo is clean and its full test suite passes.
