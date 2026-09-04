# Rearm Active Stop Listener Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep the Claude TraoDoi waiter armed after a hook-triggered turn even when messages arrived during that turn, without immediately waking again on that backlog.

**Architecture:** Preserve the existing single-process waiter and session lock. For a `Stop` event with `stop_hook_active=true`, snapshot the current channel message count as the in-memory baseline, then wait for a later message beyond that baseline; the next `join` drains both the backlog and the new wake-triggering message.

**Tech Stack:** Python 3.14, `unittest`, subprocess-based CLI integration tests.

---

### Task 1: Reproduce the deaf-after-wake regression

**Files:**
- Modify: `test_traodoi.py:104-117`
- Test: `test_traodoi.py`

- [x] **Step 1: Write the failing integration test**

Replace the existing re-arm test with a full two-batch sequence:

```python
from traodoi_bridge import RuntimePaths, session_lock


def test_active_stop_ignores_backlog_and_rearms_for_next_post(self):
    self.new_thread("rearm"); self.app("rearm", claude="claude-rearm")
    payload = {"hook_event_name": "Stop", "cwd": str(self.home),
               "session_id": "claude-rearm", "stop_hook_active": False}
    first_wake = self.hook(payload, "--timeout", "0")
    self.assertEqual(2, first_wake.returncode)
    self.run_cli("join", "--as", "claude", "--project", str(self.home),
                 "--session", "claude-rearm")
    self.run_cli("post", "rearm", "--from", "user", "--text", "arrived mid-turn")

    payload["stop_hook_active"] = True
    command = [sys.executable, str(self.script), "--home", str(self.home),
               "hook", "--timeout", "2"]
    waiter = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              env=self.env, cwd=self.script.parent)
    waiter.stdin.write(json.dumps(payload)); waiter.stdin.close()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        probe = session_lock(RuntimePaths(self.home), "claude-rearm")
        if probe is None:
            break
        probe.close(); time.sleep(.01)
    else:
        self.fail("active Stop did not acquire its session lock")
    self.assertIsNone(waiter.poll(), "backlog made the active Stop exit instead of re-arming")
    self.run_cli("post", "rearm", "--from", "user", "--text", "next batch")
    waiter.wait(timeout=3); error = waiter.stderr.read(); waiter.stderr.close()
    self.assertEqual(2, waiter.returncode); self.assertIn("join --as claude", error)
    joined = self.run_cli("join", "--as", "claude", "--project", str(self.home),
                          "--session", "claude-rearm")
    self.assertIn("arrived mid-turn", joined.stdout)
    self.assertIn("next batch", joined.stdout)
```

- [x] **Step 2: Run the test and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_active_stop_ignores_backlog_and_rearms_for_next_post -v
```

Expected: FAIL because the current line 641 returns `0` immediately when backlog exists, so `waiter.poll()` is not `None`.

### Task 2: Rearm from an in-memory baseline

**Files:**
- Modify: `traodoi.py:641-644`
- Test: `test_traodoi.py`

- [x] **Step 1: Implement the minimal baseline rule**

Delete the early return and select the current message count for startup listeners and active Stop listeners:

```python
active_stop = event == "Stop" and payload.get("stop_hook_active")
baseline = channel_message_count(paths, channel) if event == "SessionStart" or active_stop else 0
if wait_for_unread(paths, project, session, timeout=args.timeout, after=baseline,
                   exclusive=True, channel=channel):
```

- [x] **Step 2: Run the focused test and verify GREEN**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_active_stop_ignores_backlog_and_rearms_for_next_post -v
```

Expected: PASS. Existing backlog does not cause an immediate wake, while the next post returns hook exit code `2`.

- [x] **Step 3: Run the full automated suite**

Run:

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py
git diff --check
```

Expected: all tests report `OK`, compilation succeeds, and `git diff --check` prints nothing.

- [x] **Step 4: Inspect and commit only the approved scope**

Run:

```powershell
git status --short
git diff -- test_traodoi.py traodoi.py docs/superpowers/plans/2026-09-04-rearm-active-stop-listener.md
git add test_traodoi.py traodoi.py docs/superpowers/plans/2026-09-04-rearm-active-stop-listener.md
git commit -m "fix: rearm Claude listener after active stop"
```

Expected: one focused commit containing the regression test, minimal production fix, and this approved plan.
