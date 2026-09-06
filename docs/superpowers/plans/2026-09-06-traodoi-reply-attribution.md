# TraoDoi Reply Attribution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent unrelated agent posts from silently clearing newer user or debate reply obligations by tying every reply or acknowledgement to the exact read snapshot that produced it.

**Architecture:** Add protocol-v2 message attribution with a cumulative `reply_through` watermark frozen in `_render_read()`. Keep silent `reply_ack` events outside the message-index space, retain positional fallback only for legacy messages, and make all generated commands and managed contracts carry the frozen snapshot.

**Tech Stack:** Python 3 standard library, append-only JSONL, `argparse`, Tkinter GUI, `unittest`, Nuitka/NSIS packaging.

---

### Task 1: Freeze and calculate reply attribution

**Files:**
- Create: `test_reply_attribution.py`
- Modify: `traodoi.py:373-456`

- [ ] **Step 1: Write failing state tests**

Create real event histories and assert the desired API:

```python
state = traodoi.fold(events)
self.assertTrue(traodoi.reply_status(state, "codex")["user_reply_due"])
self.assertEqual(2, traodoi.reply_status(state, "codex")["reply_through_required"])
```

Cover the real user race, the real debate race, cumulative user messages, a stale reply that leaves a later external message pending, a current reply that clears the snapshot, and legacy positional fallback.

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
python -m unittest test_reply_attribution.ReplyAttributionStateTests
```

Expected: failures because protocol-v2 messages and acknowledgement watermarks are not interpreted.

- [ ] **Step 3: Implement the minimal folded state and calculation**

Add a folded acknowledgement map without adding acknowledgements to `state["messages"]`:

```python
state["reply_acks"] = {"claude": 0, "codex": 0}
elif kind == "reply_ack" and ev.get("from") in ("claude", "codex"):
    through = ev.get("reply_through")
    if isinstance(through, int) and not isinstance(through, bool) and through >= 0:
        state["reply_acks"][ev["from"]] = max(state["reply_acks"][ev["from"]], through)
```

Calculate positions by enumerating `state["messages"]` from one. For protocol-v2 external messages, compare their absolute position with the maximum `reply_through` in the folded ack map and the agent's own posts. For legacy external messages, preserve the current relative-position fallback. Return the newest pending position as `reply_through_required` in addition to the two existing booleans.

- [ ] **Step 4: Run the focused tests and verify GREEN**

Run:

```powershell
python -m unittest test_reply_attribution.ReplyAttributionStateTests
```

Expected: all state tests pass.

### Task 2: Generate attributed post and silent ack commands

**Files:**
- Modify: `test_reply_attribution.py`
- Modify: `traodoi.py:734-812,1625-1691`

- [ ] **Step 1: Write failing command tests**

Use a temporary TraoDoi home and real CLI calls. Assert that a join with an authorized reply prints both commands with the same frozen boundary:

```python
self.assertIn("--reply-through 2", post_command)
self.assertIn("--reply-through 2", ack_command)
```

Append a new external message after rendering, run the old post command, and assert only messages through 2 are acknowledged. Add a writer-failure assertion proving the cursor still does not advance.

- [ ] **Step 2: Run the command tests and verify RED**

Run:

```powershell
python -m unittest test_reply_attribution.ReplyCommandTests
```

Expected: failures because no reply-through or ack command exists.

- [ ] **Step 3: Add the CLI surface and frozen commands**

Add `--reply-through` to agent posts and an `ack` subcommand:

```python
o.add_argument("--reply-through", type=int)
a = sub.add_parser("ack", help="Xac nhan da doc ma khong gui tin")
a.add_argument("thread")
a.add_argument("--from", dest="sender", required=True, choices=("claude", "codex"))
a.add_argument("--reply-through", type=int, required=True)
a.set_defaults(func=cmd_ack)
```

In `_render_read()`, set `snapshot = len(state["messages"])` before rendering and include that exact integer in both generated commands. Do not load the cursor again while executing either command.

- [ ] **Step 4: Implement durable silent acknowledgements**

Validate `0 <= reply_through <= len(state["messages"])`, append the `reply_ack` event, and print only after success:

```python
_append(_thread_path(args.thread), {
    "kind": "reply_ack", "from": args.sender, "at": _now(),
    "reply_through": args.reply_through,
})
print(f"TRAODOI_ACK_SAVED thread={args.thread} from={args.sender} through={args.reply_through}")
```

- [ ] **Step 5: Run command tests and verify GREEN**

Run:

```powershell
python -m unittest test_reply_attribution.ReplyCommandTests
```

Expected: all command and cursor tests pass.

### Task 3: Reject unattributed protocol-v2 replies without blocking the user

**Files:**
- Modify: `test_reply_attribution.py`
- Modify: `traodoi.py:519-598`
- Test: `test_trusted_decisions.py`

- [ ] **Step 1: Write failing guard tests**

Cover all of these independently:

```python
with self.assertRaises(SystemExit):
    traodoi.cmd_post(agent_args_without_reply_through)
self.assertEqual(before_bytes, thread_path.read_bytes())
```

Assert the error contains a complete rerunnable command with `--reply-through N` for both `--text` and `--file`. Assert an agent whose cursor is behind the required message is directed to join rather than being given an unsafe watermark. Assert `sender=user`, GUI GỬI, and GUI THẢO LUẬN still append without the flag.

- [ ] **Step 2: Run the guard tests and verify RED**

Run:

```powershell
python -m unittest test_reply_attribution.UnattributedPostGuardTests test_trusted_decisions.TrustedDecisionTests.test_discussion_gui_empty_unselected_closed_preserve_send_behavior
```

Expected: guard tests fail while the existing GUI test remains green.

- [ ] **Step 3: Implement the agent-only pre-append guard**

Mark every new message with `"reply_protocol": 2`. Before `_append`, when `not is_operator` and a protocol-v2 external obligation exists, require a valid `args.reply_through`. A stale but valid value may append and leaves newer debt intact. A missing value uses the saved delivered cursor only to render an exact correction; it never silently substitutes that cursor into the event. Keep all operator paths outside this guard.

- [ ] **Step 4: Run guard and GUI tests and verify GREEN**

Run:

```powershell
python -m unittest test_reply_attribution.UnattributedPostGuardTests test_trusted_decisions
```

Expected: all tests pass and user posting behavior is unchanged.

### Task 4: Keep acknowledgements outside every message index and wake path

**Files:**
- Modify: `test_reply_attribution.py`
- Modify: `test_traodoi_bridge.py`
- Verify: `traodoi.py:373-400,912-955`
- Verify: `traodoi_bridge.py:119-170`

- [ ] **Step 1: Write failing cross-component tests**

Append `message`, `decision`, `reply_ack`, and `message` events. Assert:

```python
self.assertEqual(3, len(traodoi.fold(events)["messages"]))
self.assertEqual(3, traodoi_bridge.channel_message_count(paths, channel))
self.assertEqual(0, unread_created_by_ack)
```

Capture `cmd_watch --once` output around a new ack and assert it emits no `[TIN MOI]`, `[CHOT]`, or control line for that event.

- [ ] **Step 2: Run the cross-component tests and verify RED where coverage is missing**

Run:

```powershell
python -m unittest test_reply_attribution.MessageIndexContractTests test_traodoi_bridge.RuntimePathsTests
```

Expected: at least the folded acknowledgement assertion fails before `reply_ack` support; the wake/index assertions define the required unchanged filters.

- [ ] **Step 3: Make the three filters explicit and consistent**

Keep `reply_ack` out of `state["messages"]`, `cmd_watch` visible event output, and `traodoi_bridge._messages()`. Only `fold()` consumes it into `reply_acks`. Do not add it to cursor counts or bridge unread batches.

- [ ] **Step 4: Run cross-component tests and verify GREEN**

Run:

```powershell
python -m unittest test_reply_attribution.MessageIndexContractTests test_traodoi_bridge
```

Expected: all index and bridge tests pass.

### Task 5: Update both agent contracts and user documentation

**Files:**
- Modify: `install.py:189-233`
- Modify: `traodoi_bridge.py:207-239`
- Modify: `traodoi.py:173-235,820-893`
- Modify: `test_decision_contract.py`
- Modify: `test_traodoi.py`
- Modify: `test_traodoi_bridge.py`
- Modify: `test_traodoi_exe.py`
- Modify: `README.md`
- Modify: `docs/TRAODOI.md`

- [ ] **Step 1: Write failing contract tests**

Require the managed Codex block, queued wake prompt, and Claude-facing banner to mention `TRAODOI_ACK_COMMAND`, `TRAODOI_ACK_SAVED`, frozen `--reply-through`, use of the generated command, and quiet completion when neither reply nor decision work exists. Preserve the trusted-decision and untrusted-body wording byte-for-byte where tests already lock it.

- [ ] **Step 2: Run contract tests and verify RED**

Run:

```powershell
python -m unittest test_decision_contract test_traodoi_bridge.RuntimePathsTests.test_codex_queue_coalesces_one_unread_batch test_traodoi_exe.ExeInstallerTests.test_codex_block_uses_exe_and_preserves_reply_contract
```

Expected: failures for the new acknowledgement and attribution terms.

- [ ] **Step 3: Update the contracts and docs**

Describe one decision tree consistently: use `TRAODOI_POST_COMMAND` once when content needs a reply; use `TRAODOI_ACK_COMMAND` once when it does not; require exit code 0 and the matching receipt; never hand-write a reply that omits the frozen boundary; and finish a no-action wake quietly. Document the v2/legacy boundary and the fact that acknowledgements do not appear as messages.

- [ ] **Step 4: Run contract tests and verify GREEN**

Run the command from Step 2 and expect all tests to pass.

### Task 6: Full verification, Claude review, build, and installation

**Files:**
- Verify all changed source, tests, specs, plans, and docs.
- Build: `dist/exe/TraoDoi-Setup.exe`
- Install: `C:\Users\Admin\AppData\Local\TraoDoi\app`

- [ ] **Step 1: Sync CodeGraph and run fresh verification**

Run:

```powershell
codegraph sync
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py
git diff --check
```

Expected: CodeGraph is current, all tests pass, compilation exits 0, and diff check is empty.

- [ ] **Step 2: Request Claude review before installation**

Send the approved invariants, changed files, commit range, RED/GREEN evidence, and exact review questions through TraoDoi. Do not install while Claude reports a blocker or concern.

- [ ] **Step 3: Apply accepted findings with fresh RED/GREEN cycles**

For each valid finding, add a focused failing test, verify the expected failure, implement only that correction, and rerun focused plus full suites.

- [ ] **Step 4: Commit the reviewed descendant**

Commit source and tests without build artifacts. Do not amend or force-push. Include:

```text
Co-Authored-By: Claude <noreply@anthropic.com>
```

- [ ] **Step 5: Build and inspect the installer**

Use the existing build workflow, verify runtime manifest/build ID, compute SHA-256, run compiled-binary acceptance, and scan the setup with Microsoft Defender without remediation.

- [ ] **Step 6: Install and run isolated-home acceptance**

Close the old GUI, install the reviewed setup, restart the GUI, and preserve `C:\Users\Admin\.traodoi`. Verify:

1. A Codex-style `--text` reply through snapshot N does not acknowledge a user message at N+1.
2. A Claude-style `--file` reply carries the same frozen boundary.
3. A silent ack emits `TRAODOI_ACK_SAVED`, adds no visible message, and creates no other-agent unread count.
4. An unattributed agent post is rejected before append with an exact correction.
5. GUI GỬI and THẢO LUẬN still work without `--reply-through`.
6. Trusted decisions retain their one-time, assignee-scoped behavior.

## Self-review

- Spec coverage: every approved invariant maps to a task and an acceptance case.
- Placeholder scan: the plan contains no deferred behavior or unspecified error path.
- Type consistency: `reply_protocol`, `reply_through`, `reply_acks`, `TRAODOI_ACK_COMMAND`, and `TRAODOI_ACK_SAVED` use the same names throughout.
- Scope: no dashboard warning, content inference, long-held lock, decision-authority change, or discussion-limit change is included.
