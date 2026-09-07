# Discussion delivery hardening

Approved by decision `20260906-review-semantic-alerts-5db661c:90` after the
consensus messages at 09:47:36 and 09:49:10 on 2026-09-07. Codex implements;
Claude reviews. LocalCache cleanup and installation remain outside this work.

## Delivery and acknowledgement

An agent post must advance that agent's acknowledged watermark in this thread.
A supplied snapshot at or below that watermark is rejected before append, with
instructions to join again. Never replace a supplied snapshot with a cursor or
the newest message index. A snapshot behind a newly arrived external message
remains valid if it advances the agent's watermark; that newer message stays due.
Every new agent POST requires a snapshot, including when no reply debt remains;
a missing value cannot bypass the watermark guard and requires a fresh join.

Normal thread writers (including GUI compensation) share a process-safe thread transaction,
keyed by the normalized filesystem path rather than the case-sensitive input ID, covering read,
validation, append, and observed result. Reuse the Windows file lock primitive,
wait up to five seconds, then fail explicitly without writing. POST and ACK must
use the same lock; user posts and lifecycle writes cannot interleave their state
checks either. Release the lock on every failure. In-memory event caching is
invalidated when entering the transaction. Migration remains exclusive maintenance;
it must not run concurrently with live writers.

After durable append, emit the existing saved receipt (including the submitted
snapshot), then a separate `TRAODOI_POST_STATE` observation containing saved and
observed positions, reply debt, debate permission, discussion state, and lifecycle
status. Observation is not a grant or a generated continuation command. No
automatic retry is introduced. Loss of output remains an uncertain outcome;
reusing its already-committed snapshot cannot append a duplicate.

## File-backed generated commands

Consuming readers generate normal POST, consensus POST (`--agree`), and ACK
commands with the same frozen snapshot. POST commands reference an absolute UTF-8
reply-file path scoped to home, thread, agent, and snapshot. Readers do not create
or overwrite this file. The agent writes it using file tools, then runs exactly
one generated command. Reports use similarly scoped files and preserve their
frozen decision index. Quote executable and path arguments for the target shell:
PowerShell single-quoted literals on Windows, POSIX quoting elsewhere. Never put
the message body into shell source. Peeks/advisories do not grant new authority.

## Explicit consensus

New posts store a consensus protocol marker. For these posts only explicit
`agree: true` ends discussion; text resembling a consensus is ordinary text.
Historical posts retain their existing prefix-based interpretation. Agreement
requires five non-empty, top-level sections: CHỐT, BẰNG CHỨNG, ĐÃ LOẠI, CHƯA CHẮC,
CHỦ DỰ ÁN CẦN LÀM. Ignore quoted/code-fenced headings when validating. Leading
explanatory prose is permitted. A valid old-snapshot agreement does not end a
discussion with newer user or peer messages beyond that snapshot. Invalid agreement appends nothing. Agreement does
not close the work item, issue a decision, or grant execution authority.

## Acceptance

Cover reused and superseded snapshots, valid in-flight old snapshots, concurrent
POST/POST and POST/ACK, lock contention and write/output failure, file contents
with shell metacharacters and Vietnamese multiline text, per-agent/per-snapshot
file isolation, structured agreement with leading prose, missing/empty/quoted
sections, and ordinary quotations that must not end discussion. Retain trusted
decision, report, cursor, and legacy tests. Run the full suite, compile and diff
checks; build and exercise the EXE against isolated homes before handing the
reviewable diff and artifact to Claude. Source/EXE checks do not certify that the
currently redirected installed runtime has been upgraded or that both live wake
directions have passed.
