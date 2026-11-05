# Owner action integration for Desktop launch

> Execute inline with superpowers:executing-plans. Existing CHỐT29 owns this GĐ1 scope. No extra implementer or service.

**Goal:** One frozen owner action drives GUI and Telegram new-work choices, preserves the old work/bindings while selected Desktop contexts prepare, and commits only their verified ready sessions.

**Architecture:** Extend OwnerActions with an explicit `launch_mode` (`current`, `claude`, `codex`, `both`, default current). Freeze it and the app channel/session/revision in the action fingerprint. Store a durable frozen action beside LaunchManager's existing nonce-scoped reservation. Native dispatch and ready verification remain separate from owner authorization. A preparing/failed/uncertain/ready response is never a saved-work receipt. Publication must use the existing project/work/history lock order and preserve or recover the complete old history and bindings; no sequential one-agent bind.

## Constraints

- Keep the existing current-session path unchanged; reject unsupported mode/action combinations.
- Confirmation precedes opening Desktop contexts or reserving bindings.
- A changed project/work/mode/binding revision after preview invalidates the action.
- Preparation retries reuse the same request and must not issue a second native send. Definite failed attempts have a separate explicit retry; uncertain sends require reconciliation.
- Persist the original frozen owner action so an app restart can display/reconcile it without re-authorizing or replaying a CHỐT.
- Bootstrap grants connection only. Native source identity must be checked before ready; existing human-origin fences remain.
- Existing Windows native Codex proof is real; Claude and Mac delivery are still capability gates. Storage/unit checks cannot replace them.

## Steps

1. [x] Add meaningful failing OwnerActions tests for default current, selected-agent staging, confirmation, frozen preview, stale binding, restart/idempotence and malformed stored action. Implement only the staging API and storage. Until publication is wired, even all-ready must return `ready`, never `saved`. Missing launch_mode API gave six expected errors; expired preparation then reproduced `preparing` instead of rejection before the deadline check was added. Final nine staging cases plus native/reservation/owner/Telegram actions:67 tests20.862s,OK on Windows. Log externally `owner-launch-stage-windows.log`, SHA2568ca60ec46f37316e1857d82aa729f24eeec37e90e13ec7e986f9d55d3be69cc2. CodeGraph refreshed and integration inspected. This is no native-dispatch or publication/runtime acceptance.
2. [ ] Integrate native dispatch/receipt validation and bounded failure/retry/cancel with GUI and Telegram via this same API. Prove real Windows/Mac Claude/Codex delivery in an isolated BUS/project before enabling audit.
3. [x] Implement atomic joint publication and explicit restart reconciliation with real-file failure injection: partial ready, old joins, failure before/after history writes, lost receipt, late result and concurrent other-project binding. New internal publish_launch/retry_launch_publication APIs remain separate from execute's preparation path. Ten real-file publication cases include child-process os._exit(73) before/after app commit, foreign history preservation, interrupted rollback, explicit confirmed retry with unchanged ready sessions and historical receipt recovery after a newer reservation. Windows publication/stage/reservation/owner/replacement65tests18.382sOK; Telegram actions17tests15.463sOK. CodeGraph refreshed; logs externally launch-publication-windows.log SHAc1666c1f6a1253908820b4f545ec222677f0397c1800a32c27cfa20706de1451 and launch-publication-telegram-windows.log SHA22fdd7da994fb68781778e35658e51fa7f59dc3535f44cccc32c8c72d05f0f98. Mac component checks and peer review remain. This does not complete native dispatch, frontend integration or GĐ1.
4. [ ] Add equivalent Việc mới GUI/Telegram controls and preview fingerprints; preserve draft/attachments on preparing/error/cancel and clear only after an actual saved receipt. Peer review the combined change before release.

## Validation

Run new OwnerActions/reservation tests plus existing owner/replacement/Telegram tests after each integration boundary. Use real temporary BUS files and existing locks; mock only a real I/O failure or the platform dispatch boundary. Record exact source SHA and actual native/installed evidence separately. Do not rerun GĐ0 install/full-suite checks without a new affected artifact.

## Joint-publication implementation boundary

Implement step3 independently while native Mac dispatch remains a capability gate. Keep execute() as preparation; add an internal `publish_launch(req, confirmation=...)` entry point for the confirmed receiver workflow. It must validate the same frozen request/readiness before writing the existing owner journal. A ready record alone cannot write history through execute().

Reuse `_replace_active_work`'s existing lock order (project-work, project state, sorted histories) and compensating rollback; its history lock is NOT reentrant, so do not wrap cmd_new in another project-work lock. Pass an internal launch reference from OwnerActions to cmd_new and prepare a launch publication guard only inside the existing context. Extend that same recovery journal with old/desired project ownership, the ready request and exact history prefix sizes/hashes. Preserve other projects in bindings.json and its last_project; no global bindings snapshot restore.

After writing the new work, record its exact owner-written prefix before updating both selected bindings in one atomic app-state write and advancing the binding revision once. Mark the reservation published only after the new app state is durable. A handled failure restores project ownership/request plus the exact owned history tails. A lost outcome must never cause an automatic native send or owner-event replay.

On a surviving launch recovery journal, reconcile before a new publish: matching new app ownership plus the committed history prefix can finish the receipt; matching old ownership and exclusively this owner's appended tails can roll back. Changed/foreign tails or ownership remain uncertain and untouched. Use real child-process exits before/after the commit point to verify restart behavior; no live project data or actual model actions.
