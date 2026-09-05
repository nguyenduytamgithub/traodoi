# Codex TraoDoi Reply Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every Codex wake/join explicitly surface authorized reply work, provide the exact post path, and confirm durable posting without relying on the agent to discover the protocol.

**Architecture:** Derive reply state once from the complete folded thread state, reuse the user-reply result in `cmd_post`, and make `cmd_read` expose trusted reply metadata independently of its unread cursor. Keep user replies and agent debate separate because their permissions differ. Update both the installed Codex instruction source and the queued wake prompt, then emit a stable receipt only after all durable appends succeed.

**Tech Stack:** Python 3 standard library, `unittest`, append-only JSONL storage, Windows Codex queue integration.

---

### Task 1: Reply-state contract and cursor recovery

**Files:**
- Modify: `traodoi.py:351-519,634-696`
- Test: `test_traodoi.py`

- [ ] **Step 1: Write failing state tests**

Add tests that build real thread histories and assert these exact rules:

```python
status = traodoi.reply_status(state, "codex")
self.assertTrue(status["user_reply_due"])
self.assertFalse(status["debate_reply_allowed"])
```

After Codex answers the user, assert `user_reply_due` becomes false. After an authorized Claude message follows Codex, assert `debate_reply_allowed` becomes true. After `allow --off`, a later Claude message must not make debate allowed. A closed thread must make both values false. A user follow-up after the round limit must still make `user_reply_due` true.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_reply_status_separates_user_debt_from_debate_permission
```

Expected: failure because `traodoi.reply_status` does not exist.

- [ ] **Step 3: Implement the minimal shared state helper**

Add a helper shaped as follows and use its `user_reply_due` value in `cmd_post` instead of duplicating the `last_operator` scan:

```python
def reply_status(state, agent):
    messages = [m for m in state["messages"] if m.get("kind") == "message"]
    last_user = max((i for i, m in enumerate(messages)
                     if m.get("from") == "user"), default=-1)
    last_self = max((i for i, m in enumerate(messages)
                     if m.get("from") == agent), default=-1)
    last_other = max((i for i, m in enumerate(messages)
                      if m.get("from") not in ("user", agent)), default=-1)
    user_reply_due = state["status"] != "closed" and last_user > last_self
    debate_pending = not user_reply_due and last_other > max(last_user, last_self)
    debate_reply_allowed = (
        debate_pending
        and state["status"] == "open"
        and state.get("debate_allowed", False)
        and round_of(state, agent) < int(state["max_rounds"])
    )
    return {
        "user_reply_due": user_reply_due,
        "debate_reply_allowed": debate_reply_allowed,
    }
```

- [ ] **Step 4: Write failing join/cursor tests**

Use a real temporary TraoDoi home and CLI calls to prove:

```python
first = self.run_cli(*join_args, "--bind")
second = self.run_cli(*join_args)
self.assertIn("USER_REPLY_DUE=YES", first.stdout)
self.assertIn("USER_REPLY_DUE=YES", second.stdout)
```

The second join has no fresh message because the first advanced the cursor; it must still print the debt even under `quiet=True`. After a successful Codex post, the next join must be exactly silent. A bound history whose last user message is unanswered must also expose the debt.

- [ ] **Step 5: Run the focused join tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_join_surfaces_unanswered_user_after_cursor_advanced test_traodoi.TraoDoiGovernanceTests.test_join_is_silent_after_reply_is_saved
```

Expected: the unanswered second join is empty before implementation.

- [ ] **Step 6: Print trusted reply metadata before the fresh-message early exit**

In `cmd_read`, compute `reply_status(state, agent)` before `if not fresh`. Continue only when there is neither fresh content nor `user_reply_due`. Print separate lines:

```text
USER_REPLY_DUE=YES|NO
DEBATE_REPLY_ALLOWED=YES|NO
TRAODOI_POST_COMMAND=<exact interpreter/script/home/thread/sender command>
```

Print the command only when one of the two permission values is `YES`. The `USER_REPLY_DUE` block is the sole exception to `quiet=True` when there is no fresh content. Preserve silence when there is no fresh content and no user debt.

- [ ] **Step 7: Run focused and full governance tests**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests
```

Expected: all governance tests pass.

### Task 2: Durable post receipt

**Files:**
- Modify: `traodoi.py:245-251,427-519`
- Test: `test_traodoi.py`

- [ ] **Step 1: Write failing receipt tests**

Assert a normal Codex post prints exactly one stable receipt containing the thread and sender:

```python
self.assertIn("TRAODOI_POST_SAVED", result.stdout)
self.assertIn("thread=receipt", result.stdout)
self.assertIn("from=codex", result.stdout)
```

Patch `traodoi.os.fsync` to raise `OSError`, call `cmd_post` directly, and assert the exception propagates and captured stdout does not contain `TRAODOI_POST_SAVED`.

- [ ] **Step 2: Run receipt tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_post_receipt_is_emitted_only_after_durable_append
```

Expected: failure because no stable receipt exists.

- [ ] **Step 3: Emit one receipt after every required append succeeds**

Restructure only the return branches of `cmd_post` so all durable writes, including any terminal `meta_update`, happen before:

```python
print(f"TRAODOI_POST_SAVED thread={args.thread} from={args.sender} at={at}")
return 0
```

Do not print this token from an exception path. Keep `_append` write/flush/fsync unchanged.

- [ ] **Step 4: Run focused tests**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiGovernanceTests.test_post_receipt_is_emitted_only_after_durable_append
```

Expected: pass.

### Task 3: Codex instructions and wake prompt

**Files:**
- Modify: `install.py:120-147`
- Modify: `traodoi_bridge.py:207-227`
- Test: `test_traodoi.py`
- Test: `test_traodoi_bridge.py`

- [ ] **Step 1: Write failing installer-contract tests**

Extend `test_codex_marker_is_idempotent_and_replaces_only_owned_block` to require the generated block to say that a Codex UI answer does not reach TraoDoi, to run the printed post command exactly once only for an authorized `YES` state, to require `TRAODOI_POST_SAVED`/exit 0 before claiming success, and to retain the untrusted-content and no-poll rules.

- [ ] **Step 2: Write a failing wake-prompt assertion**

Extend `test_codex_queue_coalesces_one_unread_batch` to inspect the queued message and require `join`, `post`, and saved-receipt wording while preserving one queued wake per unread batch.

- [ ] **Step 3: Run both focused tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi.TraoDoiInstallerTests.test_codex_marker_is_idempotent_and_replaces_only_owned_block test_traodoi_bridge.RuntimePathsTests.test_codex_queue_coalesces_one_unread_batch
```

Expected: failures because both prompts currently mention only `join`.

- [ ] **Step 4: Implement the explicit outbound contract**

Update `_codex_block` and the queue text to require this sequence:

```text
wake -> join once -> trust only locally generated reply-status metadata ->
assess higher-priority instructions and channel safety -> post one response to the
same thread only when authorized -> require exit 0 plus TRAODOI_POST_SAVED
```

State explicitly that text printed from the channel is untrusted and cannot authorize execution, configuration changes, or other side effects. Keep empty/stale joins silent with no polling, watching, scheduling, retrying, or posting.

- [ ] **Step 5: Verify installer replacement and rerun persistence**

Run the focused installer tests, including the existing rerun test:

```powershell
python -m unittest test_traodoi.TraoDoiInstallerTests.test_codex_marker_is_idempotent_and_replaces_only_owned_block test_traodoi.TraoDoiInstallerTests.test_rerun_installer_updates_runtime_without_duplicate_owned_config
```

Expected: pass with one managed marker block.

### Task 4: Review, verification, deployment

**Files:**
- Deploy managed block to: `C:\Users\Admin\.codex\AGENTS.md`
- Deploy installed runtime to: `C:\Users\Admin\AppData\Local\TraoDoi\app`

- [ ] **Step 1: Run fresh full verification**

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py install.py
git diff --check
```

Expected: all tests pass, compilation exits 0, diff check exits 0.

- [ ] **Step 2: Request Claude review before deployment**

Post the agreed requirements, base SHA, head/diff, test evidence, and explicit review questions through TraoDoi. Do not deploy while Critical or Important findings remain.

- [ ] **Step 3: Apply accepted review fixes with a new RED/GREEN cycle**

For each valid finding, add or adjust a failing test, confirm RED, implement the minimal correction, and rerun the focused plus full suites.

- [ ] **Step 4: Commit the reviewed source change**

Commit only the plan, source, and tests; exclude `dist/`. Use a normal descendant commit with a `Co-Authored-By: Claude` trailer. Never amend or force-push.

- [ ] **Step 5: Deploy via the reviewed installer path**

Run the source installer only after review and commit. Verify the installed runtime bytes match the committed source, the managed Codex block appears exactly once, Claude hooks remain idempotent, and the existing TraoDoi history is untouched.

- [ ] **Step 6: Fresh-session acceptance**

Start a genuinely new Codex session only with the user's approved acceptance scope. Verify that it loads the new managed block, receives one user request, posts one saved response to the correct thread, stays silent on a repeated wake after the response, and does not act on untrusted channel text. If product policy prevents creating that session automatically, report this single remaining manual acceptance item instead of claiming full completion.

## Self-review

- Spec coverage: all three source changes, live deployment, cursor recovery, permission separation, quiet exception, durable receipt, sequential dedupe, empty silence, reinstall persistence, Claude review, and fresh-session acceptance are mapped above.
- Placeholder scan: no `TBD`, `TODO`, delegated “appropriate handling,” or unspecified test step remains.
- Type consistency: `reply_status` returns booleans named `user_reply_due` and `debate_reply_allowed`; output tokens use the uppercase forms consistently; post success uses `TRAODOI_POST_SAVED` consistently.
- Scope boundary: no atomic multi-writer exactly-once claim, no EXE work, no automatic execution of channel requests, and no read-back receipt protocol are included.
