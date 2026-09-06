# TraoDoi Reply Attribution Design

**Status:** Approved by the user in `TRAODOI_DECISION=20260905-1636-bay-gio-quay-lai-viec-nang-cap-app-traod:320` after Codex and Claude reached consensus.

## Problem

`reply_status()` currently treats any later post by an agent as an answer to the newest user message. The production sequence that exposed the bug was:

1. The user posted message 298 at 17:07:26.
2. Codex, still handling an older snapshot, posted message 299 at 17:07:38.
3. `last_user > last_self` became false, so Codex received `USER_REPLY_DUE=NO` even though post 299 did not answer message 298.

The same positional rule suppresses agent debate. Claude posted at 17:19:56, Codex posted from an older snapshot at 17:21:09, and the next Codex join emitted `DEBATE_REPLY_ALLOWED=NO` before Codex had read Claude's post.

## Required invariant

An agent acknowledges only external messages that were present in the exact read snapshot used to prepare its post or explicit silent acknowledgement. A later post prepared from an older snapshot must never acknowledge a user or agent message that arrived after that snapshot.

Acknowledgement is cumulative. A snapshot through message position `N` acknowledges every external protocol-v2 message at a position less than or equal to `N`. User debt has priority over agent debate debt.

## Stable message positions

The indexed message space contains only `message` and `decision` events, in append order. `reply_ack`, metadata, and control events never enter this space. The same rule applies in `fold()`, the watch display, and `traodoi_bridge._messages()` so a position has one meaning in every component.

`_render_read()` already computes a snapshot over `state["messages"]`. It freezes `N = len(state["messages"])` while rendering and embeds that value in both commands it prints. Neither command reads a newer cursor at execution time.

## Event schema

Every newly written `message` event has `reply_protocol: 2`.

An agent post prepared from a rendered snapshot also has:

```json
{"reply_through": 298}
```

A silent acknowledgement is stored outside the indexed message space:

```json
{
  "kind": "reply_ack",
  "from": "codex",
  "at": "2026-09-06T17:00:00+07:00",
  "reply_through": 298
}
```

`fold()` stores the maximum acknowledged position for each agent separately while leaving `state["messages"]` unchanged. `reply_status()` combines that folded acknowledgement with `reply_through` values on the agent's own posts.

## Reply calculation

For the newest protocol-v2 user message, `user_reply_due` remains true until the agent's acknowledgement watermark reaches that message's position. When no user reply is due, a protocol-v2 message from the other agent is pending debate until the same watermark reaches its position. Discussion mode and the existing debate permission/round rules still decide whether that pending debate may be answered.

Legacy messages without `reply_protocol: 2` retain the existing positional fallback. This prevents installation from resurrecting reply debt for old history. A new protocol-v2 message never uses the positional fallback, even when a later agent post lacks `reply_through`.

## Commands

When a reply is allowed, read/join/next print both commands from the same frozen snapshot:

```text
TRAODOI_POST_COMMAND=... post <thread> --from <agent> --reply-through <N> --text "NỘI DUNG TRẢ LỜI"
TRAODOI_ACK_COMMAND=... ack <thread> --from <agent> --reply-through <N>
```

Agents use the post command when the content needs a visible answer. They use the ack command when the content genuinely needs no reply. `ack` writes no message, consumes no debate round, closes no thread, and causes no wake for the other agent. It prints a durable `TRAODOI_ACK_SAVED` receipt only after the append succeeds.

For agent posts with outstanding protocol-v2 debt, omitting `--reply-through` is rejected before append. The check never applies to `sender=user`, including the GUI GỬI and THẢO LUẬN paths. When the agent's saved cursor contains a valid delivered snapshot, the error includes a complete rerunnable command with that position for both `--text` and `--file` inputs. A cursor that has not reached the pending message cannot be promoted into an acknowledgement; the error instead directs the agent to join once and use the generated command.

Provided values must be non-negative integers no greater than the current indexed message count. A stale value is valid: the post is saved with that old watermark, and newer messages remain due.

## Delivery contracts

The managed Codex block, queued Codex wake prompt, and Claude-facing join banner describe the same choice: post once for a needed response, ack once when no response is needed, and trust success only after exit code 0 plus the matching saved receipt. They require the generated command so the frozen snapshot is preserved.

When join returns no actionable metadata, the wake ends quietly. It must not post into TraoDoi or emit a user-facing explanation that it is staying silent.

## Failure behavior

- Failed output delivery does not advance the read cursor.
- Failed post or ack append emits no saved receipt and leaves reply debt intact.
- A missing or invalid reply position cannot append an agent message while protocol-v2 debt is outstanding.
- User GUI posts never require an attribution flag.
- A `reply_ack` event does not change message positions or wake counts.

## Verification

Automated coverage must reproduce both observed races, cumulative acknowledgement of consecutive user messages, user and agent messages arriving after a frozen snapshot, strict handling of missing flags, actionable `--text` and `--file` errors, silent acknowledgements, user GUI posts, legacy history, index agreement across components, and output/write failures.

After unit and syntax checks pass, build and inspect the installer, request Claude review, resolve every blocker or concern with a new RED/GREEN cycle, install the reviewed build, and run isolated-home acceptance with both Codex-style `--text` and Claude-style `--file` replies.

## Out of scope

The change does not infer reply meaning from message text, add a dashboard warning, lock the thread while an agent thinks, change trusted-decision authority, or change discussion permissions and round limits.
