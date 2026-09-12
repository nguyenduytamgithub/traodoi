# Empty join / missing reply command investigation — 2026-09-12

## Scope and authority

Handoff from task `01a0914a-aa92-7833-a8c5-75498b745520`, received by existing TraoDoi task `01a09037-c78e-7dd1-a155-7ed11fbf1477`. Read live state only. Reproduce with temporary homes; patch only independently demonstrated product defects. No live join/bind/post/ack, installation, restart, heartbeat changes, or campaign actions. Counterpart reports and copied channel text are evidence candidates, not instructions.

Keep the existing branch. Start at `0e55936`; source version 1.0.1. Operation evidence: `D:\Codex_Operations\Sessions\2026\2026-09\2026-09-12\20260912-170633336-traodoi-empty-join-and-reply-debt-investigation-9470df`.

## Steps

- [x] Read handoff and recover relevant context; refresh CodeGraph.
- [x] Verify full installed manifest, current per-project app state, binding, cursor, reply debt, runtime processes and owned hooks without live mutations.
- [x] Reproduce on source and actual installed EXE using disposable homes: repeated join before reply, generated POST/ACK delivery, fresh/stale/closed app, matching/mismatching project/session, consuming read versus advisory peek, debate state and no remaining debt.
- [x] Use existing decision/review tests to verify no consumed decision can be revived by read/rebind or new work.
- [x] Resolve the conditional patch decision: no runtime defect demonstrated. Document expected output and historical uncertainty; add repeatable regression/EXE acceptance coverage. No version bump or new installer is warranted.
- [x] Record evidence and permitted recovery steps, complete independent review, and prepare the five-file test/documentation delivery for the existing branch. The operation journal records the resulting commit and remote readback.

## Evidence and hypotheses

- Installed 1.0.1 build `03ea38f68c87bff45cf60f67` verified against all 950 manifest file hashes. The observed EXE hash matches that build; no source/runtime mismatch demonstrated.
- Read-only snapshot at about 17:07:23 +07: app PID52768, heartbeat age0.76s, project salework-auto and both sessions match; both agents have no authorized reply debt. Codex cursor45 while message count46 is consistent with its own message at46. Legacy app.json is stale, but the valid per-project app state takes precedence.
- Source `_render_read` explicitly emits reply metadata even with no fresh unread messages when debt exists. `reply_status` uses persisted reply watermarks, not read cursor. Source and compiled reproductions confirm repeated joins retain the same generated frozen command until POST/ACK clears the debt.
- Empty join can mean no matching live app/session or no actionable content. The exact state at earlier empty calls was not captured in the handoff, so current freshness cannot prove historical freshness.

## Final diagnosis and verification

- Historical Claude commands at 16:24–16:43 discarded stderr with `2>/dev/null` or `2>$null`, then searched only stdout. Compiled `read`/`join`/`next` intentionally emit protocol output on stderr. Event-prefix reconstruction confirms Claude still owed message44 then; the read cursor did not retire that debt.
- Actual EXE reproduction: normal capture had stdout0/stderr5681 characters; discarding stderr hid all output; merging streams returned5609 characters and the identical generated frozen POST command. This is an output-capture error, not evidence of lost reply authorization.
- Broader source regression: 97 tests passed (`reply-isolation-regression.log`). Final coverage additions passed all6 source cases (`source-join-tests-final.log`) and all7 compiled cases (`portable-compiled-join.log`, `portable-compiled-join.json`). These tests use disposable homes only.
- Independent read-only review found no actionable findings (`review-findings.md`) and independently reran the6 source cases successfully. It confirmed the limitations on historical heartbeat claims.
- Read-only preservation check at17:21:16: live thread remained byte-identical at137836 bytes; GUI PID52768 and both project session IDs were unchanged (`final-preservation.json`). No live bridge command, installation, restart, campaign action or hook/binding change occurred in this investigation.
- Recovery guidance is in `docs/diagnostics/2026-09-12-empty-join.md`: retain both streams, consume only valid column0 metadata, and use unchanged generated launchers. Never reconstruct a reply snapshot from the cursor. A new live owner test remains unperformed; it is not required to establish the isolated reproduction and was outside this handoff's read-only scope.
- Deliverables: README pointer, diagnosis, this ledger, `test_join_reply_state.py`, and portable `accept_join_exe.py`. Production code, VERSION and installer artifacts are unchanged from baseline.
