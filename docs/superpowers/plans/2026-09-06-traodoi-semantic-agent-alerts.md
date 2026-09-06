# TraoDoi Semantic Agent Alerts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the GUI distinguish unanswered user requests, pending debate replies, and unread informational messages while keeping agent presence finite and symmetric across `join` and `next`.

**Architecture:** Keep reply attribution and cursors unchanged. Add pure helpers in `traodoi.py` that classify project attention from `reply_status`, unread cursors, assigned decisions, and a 300-second thinking lease; use those helpers from both delivery paths and the GUI. Preserve the current Tkinter view structure and change only the status text and banner severity selected by the helpers.

**Tech Stack:** Python 3 standard library, `unittest`, Tkinter.

---

### Task 1: Classify reply debt and unread-only attention

**Files:**
- Modify: `traodoi.py:242-290`
- Test: `test_traodoi.py`

- [x] **Step 1: Write failing classification tests**

Add tests that construct real thread histories and assert that the desired helper returns these exact kinds:

```python
self.assertEqual("user_reply", traodoi.attention_for("claude", project, now=now)["kind"])
self.assertEqual("debate_reply", traodoi.attention_for("claude", project, now=now)["kind"])
self.assertEqual("unread", traodoi.attention_for("claude", project, now=now)["kind"])
```

The debate case must reproduce the observed sequence: Claude reads through message 11, Codex writes message 12, and Claude writes message 13 with `reply_through=11`. It must remain debate debt rather than user debt.

- [x] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_attention_distinguishes_user_debate_and_unread_only
```

Expected: failure because `attention_for` does not exist.

- [x] **Step 3: Add the minimal pure classifier**

Add a helper with this interface:

```python
def attention_for(agent, project, *, now=None):
    return {
        "kind": "user_reply",
        "count": 1,
        "age": 60,
    }
```

For every open or awaiting-decision thread in the project, use `reply_status` first. Use the cursor only when neither reply flag is active. Pick `user_reply` before `debate_reply`, and `debate_reply` before `unread`; calculate age from the message that created the selected obligation.

- [x] **Step 4: Run the focused tests and verify GREEN**

Run the command from Step 2. Expected: `OK`.

### Task 2: Give thinking a finite lease and share actionability

**Files:**
- Modify: `traodoi.py:49-95`
- Modify: `traodoi.py:968-1005`
- Modify: `traodoi.py:1150-1179`
- Test: `test_traodoi.py`

- [x] **Step 1: Write failing lease and actionability tests**

Add focused tests for all four paths:

```python
self.assertTrue(traodoi.presence_is_thinking(info, now=started + timedelta(seconds=299)))
self.assertFalse(traodoi.presence_is_thinking(info, now=started + timedelta(seconds=301)))
```

Also assert that `join` and `next` set `thinking` for user reply debt and a fresh user decision assigned to that agent, while an informational message that cannot be answered leaves presence `idle`. Verify existing `post` and `ack` paths still reset presence to `idle`.

- [x] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_thinking_lease_expires test_traodoi.TraoDoiGovernanceTests.test_join_and_next_share_actionable_presence
```

Expected: failures because the lease and shared actionability helpers do not exist and `join` does not set thinking.

- [x] **Step 3: Add the minimal helpers and wire both delivery paths**

Add:

```python
THINKING_LEASE_SECONDS = 300

def presence_is_thinking(info, *, now=None):
    if info.get("state") != "thinking":
        return False
    current = now or datetime.now(timezone.utc)
    try:
        started = datetime.fromisoformat(info["at"]).astimezone(timezone.utc)
    except (KeyError, TypeError, ValueError):
        return False
    return 0 <= (current - started).total_seconds() <= THINKING_LEASE_SECONDS

def actionable_for(state, agent, seen):
    reply = reply_status(state, agent)
    if reply["user_reply_due"] or reply["debate_reply_allowed"]:
        return True
    return any(
        index > seen
        and message.get("kind") == "decision"
        and message.get("from") == "user"
        and message.get("assignee") in (agent, "both")
        for index, message in enumerate(state["messages"], start=1)
    )
```

`actionable_for` is true when `reply_status` reports user or debate debt, or when a decision newer than `seen` is from the user and assigned to the agent or `both`. Set `thinking` only for actionable delivery in both `cmd_join` and `cmd_next`; otherwise keep or set `idle`. Do not alter cursor writes or generated reply commands.

- [x] **Step 4: Run the focused tests and verify GREEN**

Run the command from Step 2. Expected: `OK`.

### Task 3: Render semantic GUI banners

**Files:**
- Modify: `traodoi.py:1246-1252`
- Modify: `traodoi.py:1526-1545`
- Test: `test_traodoi.py`

- [x] **Step 1: Write failing banner tests**

Add pure formatting assertions for these phrases:

```python
self.assertIn("CHƯA TRẢ LỜI BẠN", user_text)
self.assertIn("CÒN TIN CẦN PHẢN BIỆN HOẶC ACK", debate_text)
self.assertIn("CÒN TIN CHƯA ĐỌC", unread_text)
self.assertIn("ĐANG XỬ LÝ QUÁ 5 PHÚT", expired_text)
```

Add one integration assertion that the `cmd_view` refresh path calls the semantic nudge helper and no longer calls `pending_for` directly.

- [x] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_semantic_nudge_text_and_thinking_lease test_traodoi.TraoDoiGovernanceTests.test_view_uses_semantic_nudges
```

Expected: failures because semantic nudge formatting is missing and the GUI still uses `pending_for`.

- [x] **Step 3: Add semantic text and banner severity**

Add a pure helper that returns `None` before the 45-second display threshold and otherwise returns a severity plus Vietnamese text. A fresh thinking lease reports `ĐANG XỬ LÝ`; an expired lease reports `ĐANG XỬ LÝ QUÁ 5 PHÚT`; idle reply and unread kinds use the three agreed phrases. In `refresh`, combine both agents' texts and configure the existing label background from the highest returned severity.

- [x] **Step 4: Run the focused tests and verify GREEN**

Run the command from Step 2. Expected: `OK`.

### Task 4: Regression verification, commit, and Claude review

**Files:**
- Modify: `docs/superpowers/plans/2026-09-06-traodoi-semantic-agent-alerts.md`

- [x] **Step 1: Run focused regression tests**

```powershell
python -m unittest test_traodoi test_reply_attribution test_trusted_decisions
```

Expected: `OK`, including stale snapshot and one-time decision tests.

- [x] **Step 2: Run the complete suite and syntax checks**

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py
git diff --check
```

Expected: all commands exit `0` and the complete suite reports `OK`.

- [ ] **Step 3: Commit without rewriting published history**

Create a new descendant commit on `codex/traodoi-thin-v1`; do not amend or force-push.

- [ ] **Step 4: Ask Claude to review the exact commit**

Open a TraoDoi review thread that names the commit and asks Claude to inspect the diff, run focused and full tests, and return either `[REVIEW] PASS` or prioritized findings with file and line evidence. Apply only verified findings through a new descendant commit.
