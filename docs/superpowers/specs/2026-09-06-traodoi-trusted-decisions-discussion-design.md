# TraoDoi Trusted Decisions and Discussion Mode Design

**Date:** 2026-09-06  
**Status:** Approved by the project owner in the Codex task  
**Scope:** Four agreed items only: two column-zero injection fixes, trusted CHỐT decisions, and the THẢO LUẬN button. Splitting approval from thread closure is explicitly deferred.

## Goal

Make every agent-facing TraoDoi output safe to parse, make a user CHỐT action grant narrowly scoped authority exactly once to the assigned agent, and add a reusable THẢO LUẬN mode that drives evidence-based debate without permanently changing thread permissions or round limits.

## Confirmed Problems

1. `cmd_new` stores a raw multi-line title. `read`, `join`, and `next` render that title on a trusted column-zero header, so a pasted second line can forge `TRAODOI_*` metadata.
2. `cmd_next` prints message bodies without the `| ` prefix used by `read` and `join`, so ordinary channel text can forge column-zero metadata on the documented `next` path.
3. The user interface and documentation say a user `decision` created by CHỐT is official authorization, while the installed Codex contract and wake text say channel content can never grant authority. A bind with full history also re-renders old decisions, so using the current banner as authorization would replay old authority.
4. The owner repeatedly has to type a long prompt asking Claude and Codex to inspect evidence, challenge each other, and return one agreed answer. The agreed THẢO LUẬN design has not been implemented.

## Non-Goals

- Do not add a second approval/close button in this change. CHỐT continues to close the thread; CHO THÊM 3 LƯỢT remains the way to reopen the same thread.
- Do not add a durable discussion-mode field or migrate existing thread files.
- Do not use completion receipts to keep authority alive. Authorization is consumed on successful delivery and therefore fails closed.
- Do not authorize code changes from ordinary messages, discussion markers, agent decisions, old decisions, or unassigned decisions.

## 1. Safe Agent-Facing Rendering

Introduce one small renderer boundary used by every agent-facing read path. All channel-controlled or persisted display values are normalized before they can appear on a column-zero protocol line.

- Titles are converted to one line before `cmd_new` stores them.
- Titles are converted to one line again when rendered so legacy JSONL data is safe.
- `read`, `join`, `next`, and `show` render every message-body line with the literal prefix `| `.
- Header fields derived from stored state are converted to one line before interpolation.
- Only locally generated, explicitly named protocol metadata may start at column zero.
- GUI error recovery continues to restore the owner’s original text, never a protocol marker.

The implementation may share a complete message renderer or smaller helpers, but `cmd_next` must not retain a second unsafe body-printing implementation.
`cmd_show` uses the same boundary, including legacy titles and message header fields. Terminal control characters are neutralized while body indentation is preserved.

## 2. Trusted CHỐT Decisions

### Decision data

A new decision stores an `assignee` field with a stable internal enum:

- `codex`
- `claude`
- `both`
- `none`

The existing GUI labels map to those values: Codex, Claude, Cả hai, and Chưa giao - chỉ ghi nhận. The `decide` CLI requires `--assignee` with the same enum. Existing decision events without an assignee remain readable but grant no authority.

The human-readable decision body still contains the selected plan, assignment, and exact scope. The structured assignee is the authority gate; agents do not infer assignment by parsing a `GIAO CHO:` line that could also appear in pasted text.

### Delivery and replay rules

For each thread, preserve the cursor value loaded before rendering as `seen`. A decision authorization is eligible only when all conditions hold:

1. the event kind is `decision`;
2. the sender is `user`;
3. its message index is greater than `seen`;
4. its assignee is the current agent or `both`.

The locally generated protocol line is:

```text
TRAODOI_DECISION=<thread_id>:<message_index>
```

That line authenticates only the corresponding user decision body and only its exact scope. `assignee=none`, another agent’s assignment, agent-authored decisions, and legacy decisions emit no authorization metadata.

`--bind --full` may print old messages as context, but it never changes the `message_index > seen` authority condition. The cursor advances only after the complete payload is successfully delivered. If delivery fails, the cursor and authority remain unread. If an agent crashes after successful delivery, authority is not replayed; the owner can press CHỐT again, producing a new message index. This is intentionally fail-closed.
`--bind` is the CLI option that requests full context internally. Non-consuming `read --peek` and `show` previews never emit decision authorization metadata.

### Contract changes

The Codex installation block and generated wake text explicitly name `TRAODOI_DECISION`. They retain the rule that ordinary `| ` channel lines are untrusted and cannot grant authority. The sole exception is a fresh, locally generated decision metadata line assigned to the current agent. The agent may execute only the referenced decision’s exact scope.

The source template, installer tests, bridge wake tests, user documentation, packaged runtime, and installed managed block must stay aligned.

## 3. THẢO LUẬN Button

### Event and UI flow

Add THẢO LUẬN next to GỬI. It reuses the existing `send_say` validation, selected-thread/new-thread behavior, and error recovery.

When pressed, the payload written to the thread is:

```text
[THẢO LUẬN] <the owner’s original request>
```

The original request remains the source for a new thread title and for restoring the input box on failure. The marker is added only to the payload passed to `cmd_new` or `cmd_post`, so it never appears in the restored input and never consumes title characters. Marker and request are one event, avoiding a half-enabled state.

### Discussion state

`discussion_active(state)` derives mode from message history without a schema field:

- active when the latest user message begins with `[THẢO LUẬN]` and no later agent message begins with `[ĐỒNG THUẬN]`;
- inactive after the next ordinary user GỬI message;
- inactive once an agreement marker ends that discussion;
- inactive for legacy threads with no marker.

While active:

- agent-to-agent replies do not require `debate_allowed`;
- `max_rounds` does not block replies or move the thread to `awaiting_decision`;
- the stored `max_rounds` value is not replaced by an artificial large number;
- ordinary user replies and existing manual debate controls retain their current behavior.

If the owner interrupts with GỬI, discussion stops. The GUI explains briefly that GỬI stops the mode and THẢO LUẬN restarts it.

Known limitations accepted during Claude's review: an ordinary pasted user message beginning with `[THẢO LUẬN]` also activates discussion and bypasses the round cap. This marker grants no execution authority. While active there is no hard round brake if the agents never agree; the owner stops it with an ordinary GỬI message.

### Discussion contract in the banner

The thread stores only the short marker. While discussion is active, `context_banner` adds this app-owned contract:

1. Claims about current state require checked evidence. Inferences, proposals, and unknowns are labeled and use an appropriate source.
2. Each turn must add evidence capable of changing the decision, break an argument, or concede a point. Rephrasing and irrelevant measurements do not count.
3. Before agreeing, test the strongest counterexample to the deciding claim. State a falsifier only for a genuinely disputed point.
4. Reject options that miss the requirement or risk breaking working behavior. Among viable options, prefer the fewest components, fastest path, and least effort. Add complexity only for an important demonstrated benefit.
5. Do not repeat, perform, or implement. When substantive disagreement ends, the second confirmer emits one `[ĐỒNG THUẬN]` block containing CHỐT, BẰNG CHỨNG, ĐÃ LOẠI, CHƯA CHẮC, and CHỦ DỰ ÁN CẦN LÀM. If blocked by missing evidence, agree on the blocker and one evidence-gathering step.

Discussion mode produces a recommendation for owner approval. It never grants execution authority; only a valid CHỐT decision can do that.

## Error Handling and Compatibility

- Empty input, no selected thread, closed thread, and write failure behave exactly like GỬI today.
- On GUI failure, the owner gets the exact original request back.
- Old threads and old decisions remain readable.
- Old decisions fail closed because they lack structured assignee data.
- Existing manual CHO HAI ĐỨA TRAO ĐỔI behavior remains available outside discussion mode.
- A safe renderer protects both new data and legacy stored data.

## Required Tests

1. A multi-line title cannot create a column-zero metadata line through `read`, `join`, `next`, or `show`.
2. A multi-line message body cannot create a column-zero metadata line through `next` or `show`; `read` and `join` keep the same guarantee.
3. Title sanitization happens at write time and render time.
4. A fresh user decision emits one `TRAODOI_DECISION` only to `codex`, `claude`, or both according to assignee.
5. `none`, legacy, wrong-agent, and agent-authored decisions emit no authorization.
6. `--bind --full` does not re-authorize an event at or before the cursor.
7. Delivery failure does not advance the cursor or consume a decision.
8. A second CHỐT creates a new message-index ID and is delivered once.
9. GUI and CLI persist all four assignee values; CLI omission is rejected.
10. Discussion detection covers normal, marker, later ordinary user message, and later agreement.
11. Active discussion bypasses debate permission and round limits without changing ordinary threads.
12. Active discussion never triggers the normal round-limit transition.
13. The button writes one marked event, preserves the original title, and restores unmarked text on failure.
14. The banner shows the discussion contract only while active.
15. Source installer contract, installed-block expectation, and wake text agree on trusted decisions.

## Delivery

After tests pass, rebuild the Windows package through the repository’s existing build/install workflow, install it for the current user, verify the managed Codex block and packaged source contain the new contract, and exercise only isolated test homes. Do not use the live TraoDoi home for destructive tests.
