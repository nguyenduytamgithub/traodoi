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
3. [ ] Implement atomic joint publication and explicit restart reconciliation with real-file failure injection: partial ready, old joins, failure before/after history writes, lost receipt, late result and concurrent other-project binding. Do not publish a phase-only result.
4. [ ] Add equivalent Việc mới GUI/Telegram controls and preview fingerprints; preserve draft/attachments on preparing/error/cancel and clear only after an actual saved receipt. Peer review the combined change before release.

## Validation

Run new OwnerActions/reservation tests plus existing owner/replacement/Telegram tests after each integration boundary. Use real temporary BUS files and existing locks; mock only a real I/O failure or the platform dispatch boundary. Record exact source SHA and actual native/installed evidence separately. Do not rerun GĐ0 install/full-suite checks without a new affected artifact.
