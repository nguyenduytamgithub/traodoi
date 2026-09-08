# Expiry drain: preparation for step D

Read-only code review and integration notes, not an implemented feature or a
new execution grant. Decision 22 and `2026-09-08-offline-trial-decision.md`
remain authoritative. A1 power checks still precede full product integration.

## Preserve the existing authority model

Expiry blocks new requests, assignments and debate rounds. It retains the exact
already-authorized reply/report paths. It does not kill agent work, revive a
consumed decision, rewrite frozen indices or authorize arbitrary POSTs.

The current `_render_read` emits a snapshot but does not durably record that
this exact reply grant existed before expiry. `_deliver_read` writes output
before saving the cursor. The cursor proves consumption of reads, while
`_reply_through` records replies/acknowledgements; neither is an issuance ledger.
A broad index cutoff or an exception for all posts on an existing thread is
insufficient: draining a reply can otherwise create another debate obligation.

## Entry points and retained behavior

| Entry | Expired behavior |
|---|---|
| `cmd_new`, user POST, `cmd_decide`, debate enable/extend, reopen for exchange | Reject before event mutation in the handler, including direct GUI calls. |
| Agent POST, consensus, ACK | Require an exact remaining pre-expiry grant and every existing protocol check. These are alternate ways to consume one obligation. |
| Execution report | Retain the exact pre-expiry owner assignment and current once-per-status rules. A previously authorized report remains savable with the app or thread closed. |
| Counterpart review | Require the pre-expiry owner assignment plus current `review_pending` eligibility; one review of either status consumes the offer. |
| Read, join, next, hook | Preserve historical reads, filter actionable metadata to retained grants, and do not let a drained reply mint a new debate grant. |

Relevant functions are in `traodoi.py`: `_locked_thread_command`, `cmd_post`,
`cmd_ack`, `cmd_report`, `_render_read`, `_deliver_read`, `cmd_join`, `cmd_next`.
GUI callbacks call handlers directly. Bridge wake eligibility must use the same
remaining-grant calculation. Keep the EXE's real output-delivery behavior.

`cmd_report` already permits execution reports without app-live/thread-open
checks; do not accidentally remove that behavior. Review still requires the
latest owner decision, an open thread, no intervening close/reopen, the
counterpart execution result, and no prior report by this reviewer. An execution
result arriving after expiry can make the review of that same pre-expiry
assignment eligible; it cannot create new work or chat authority.

The approved scope preserves work **assigned before expiry**. Thus an assignment
unread at the boundary may be delivered for the first time afterward only with
durable proof of its exact pre-boundary user event and assignee. Current fresh
cursor/complete-delivery rules still govern whether decision metadata is emitted.
An execution report is never substitute proof for a fresh decision.

## Durable evidence and ordering to implement/test

- An immutable expiry boundary tied to the machine ledger and revision/epoch,
  independent of display name, `TRAODOI_HOME`, cursor and adjustable wall time.
- Exact reply grants scoped to home/project/thread/agent, source obligation and
  frozen snapshot. Reprinting commands for an existing obligation adds no rights.
- Exact pre-boundary user decision identity/index/assignee and history identity;
  no automatic authorization of legacy or replaced history.
- One documented lock order for grant issuance, expiry and event append/consume.
  A failed append cannot consume a grant. A saved append with lost output cannot
  be duplicated, relabelled or automatically retried.
- Crash recovery for output delivery versus durable grant issuance must preserve
  current protocol semantics. Resolve the ordering with implementation evidence;
  do not infer authority from cursor advancement or invent a new business rule.

These are required invariants. The exact storage layout and transaction sequence
are still implementation work and need regression tests and review.

Prefer deriving consumption from the existing durable history/ACK/report
receipts if that proves the invariant, instead of adding a second independently
committed consumption counter. In particular, two issued snapshots for the same
source obligation must not allow two replies. This is a candidate to verify in
step D, not a claim that the current implementation already enforces expiry.

## Regression matrix

1. A pre-expiry grant drains once via POST, ACK or consensus. Wrong actor/thread,
   absent grant, changed snapshot and replay cause no append.
2. Both agents can consume their separate retained obligations. A's drain does
   not authorize a new B response or another A response.
3. Expiry racing grant issuance has one serialized result. POST/POST, POST/ACK
   and simultaneous reviews append at most the corresponding permitted result.
4. Execution `needs_user` then `done` remains valid; wrong assignment, repeated
   status and wrong decision fail. A late done can enable its exact valid review.
5. Closing/reopening, a newer owner decision and a prior reviewer result retain
   their current invalidation rules; no license transition revives consumed work.
6. App closed/stale: join stays silent and raw read is preview-only; saving an
   already-authorized execution report still succeeds. Peek/show/rebind do not
   recreate an obligation. Cover `cmd_next` as well as join/read.
7. Failed output, failed cursor write, failed append, process restart and
   unavailable license storage create no new authority and preserve recoverable
   rights supported by durable evidence.

All tests must use isolated histories and injected licensing adapters. They must
not send to the live channel, consume live decisions or create real trial state.
