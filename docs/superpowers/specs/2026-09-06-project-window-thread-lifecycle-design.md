# Project Window And Thread Lifecycle Design

## Goal

Make TraoDoi predictable for a new user: one visible application window and one active work item per project, explicit lifecycle controls, recoverable history, and a safe way for an assigned agent to report into a closed work item without reopening chat.

## Terms And Invariants

- A project is its canonical absolute directory.
- A project window is the one live `view` process holding that project's OS file lock.
- An active work item has any status other than `closed`; both `open` and `awaiting_decision` occupy the project's single active slot.
- At most one project window and at most one active work item may exist per project. Different projects may have separate windows.
- Only the GUI path controlled by the project owner may create a work item. The public CLI `new` path must refuse creation.
- `CHỐT` records a decision and never closes a work item. If the old state was `awaiting_decision`, it returns to `open`; if it was `closed`, it stays closed.
- `ĐÓNG` and `MỞ LẠI` are explicit owner actions. A closed work item rejects ordinary chat from every participant.

## Project Window Runtime

Replace the single global `~/.traodoi/app.json` runtime record with one small state file per canonical project under `~/.traodoi/apps/`. The filename is the SHA-256 of the canonical project path; the stored object still contains the canonical path so hash collisions or wrong-file reads can be rejected. Reads may import the matching legacy `app.json` once for compatibility, but all new writes are project scoped.

Use the existing Windows `msvcrt.locking` primitive with a key derived from the canonical project. A second `view` for the same project writes a project-scoped focus request and exits. The live window polls that request, brings itself to the foreground, and consumes the request. Windows releases the lock automatically when the process exits or crashes. Heartbeat reports a live but unresponsive holder; it is not used to invent a stale-lock recovery protocol.

The project is fixed for the lifetime of a window. Replace `ĐỔI DỰ ÁN` with `MỞ DỰ ÁN KHÁC`; it launches or focuses the window for the chosen project. The window title and header always include the project name.

## Work Item Lifecycle

The left list remains visible. Replace `Ẩn việc đã xong` with three explicit filters: `ĐANG MỞ`, `ĐÃ ĐÓNG`, and `TẤT CẢ`.

`VIỆC MỚI` arms creation from the owner's next message. If another work item is active, sending the new item asks whether to close the active item and continue; cancel keeps everything unchanged. If the active item is `awaiting_decision`, the warning says it is still waiting for the owner's decision and defaults to cancel.

`ĐÓNG VIỆC` immediately disables ordinary chat. If the newest owner decision assigns work to an agent that has no `done` report, closing warns which report is missing and defaults to cancel; the owner may still close. `MỞ LẠI` reopens the selected item. If another item is active, the GUI asks to close and switch; cancel keeps both unchanged.

Control matrix:

| Status | Owner chat | Agent ordinary reply | CHỐT | ĐÓNG | MỞ LẠI |
|---|---:|---:|---:|---:|---:|
| `open` | yes | by existing reply/debate rules | yes | yes | no |
| `awaiting_decision` | yes | only an existing free owner reply | yes | yes, with warning | no |
| `closed` | no | no | yes | no | yes |

Closed history shows a clear `CHỈ XEM` banner. Selecting closed history never changes the project's active item and offers `QUAY VỀ VIỆC ĐANG MỞ` when one exists.

## One-Way Reports

Add an append-only `report` event with fields `from`, `at`, `decision_index`, `status`, and `text`. `status` is `done` or `needs_user`.

A report is accepted only when the referenced message index identifies an owner decision assigned to that agent or to both agents. Duplicate reports are rejected by `(agent, decision_index, status)` while allowing `needs_user` followed later by `done`.

Reports never enter `state["messages"]`; they do not consume reply indexes, count debate rounds, create reply debt, wake the other agent, reopen a work item, or create a new one. `fold` keeps `reports` and a display-only `timeline` in original JSONL append order. GUI and `show` render the timeline; agent `read`, `join`, `watch`, `actionable`, and attention calculations continue to use messages only.

A fresh assigned decision emits frozen `TRAODOI_REPORT_COMMAND` and `TRAODOI_REPORT_NEEDS_USER_COMMAND` values containing the decision index. The matching command prints `TRAODOI_REPORT_SAVED` only after the report event is durable. GUI refresh signatures include report count. Closed items with reports show `CÓ BÁO CÁO` or `CẦN BẠN`; `needs_user` offers `MỞ LẠI`.

## Compatibility And Failure Handling

- Preserve message indexes and all existing `reply_through`, POST, ACK, decision-authority, cursor, and round semantics.
- Existing closed and multiply-active history remains readable. The new invariant is enforced on every create/reopen; the GUI helps the owner close and switch instead of silently choosing.
- A failed create after closing the prior item reopens that prior item best effort and shows the error; no silent loss.
- Reports are data for the owner and must not cause agent wake loops.
- Source and compiled CLI behavior must match. Installer migration preserves `~/.traodoi` history.

## Verification And Delivery

Use test-first changes for project-scoped bridge state, window locks/focus requests, lifecycle commands, reports, rendering helpers, and GUI labels. Run focused modules, the full `test_*.py` suite, syntax checks, and `git diff --check`. Claude reviews the committed source change; all Important findings are fixed before packaging. Then build the standalone runtime and NSIS setup, install it, and verify the installed `TraoDoi.exe --help` exposes `ack`, `close`, `reopen`, and `report`.
