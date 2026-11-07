# Claude SDK bootstrap repair

> Execute inline: this is one coupled transport/verification change. Keep the test project receiving session in its existing directory; the isolated Git checkout is used through explicit paths.

**Goal:** Accept a fresh Claude Desktop SDK context carrying the exact frozen bootstrap, then prove a new real request reaches publication.

**Design:** Keep raw and observed paste inputs unchanged. Add a first-bootstrap-only SDK envelope check with the fixed neutral background `TraoDoi: chỉ kiểm định danh theo bootstrap.`, exact escaped payload, exact SDK shared-notes trailer, and native SDK/Desktop metadata. Arbitrary background, extra payload, wrong native metadata, old/forked contexts and later owner input remain rejected. The general input normalizer must not make SDK input count as human authority.

**Base:** 2392f59c0c6af851beaeaa07bedb82649bd816dc; installed Windows 4.0.1 build c54e1b75f6a0fdfd196af227.

## Global constraints

- Preserve all business project bindings/cursors/history/drafts.
- Do not rewrite native transcripts/READY or revive an expired request.
- Do not retry an uncertain create/send, bypass security prompts, change models/settings or use terminal sessions as Desktop proof.
- Keep compact wake transport and duplicate suppression intact.

## Implementation ledger

- [x] Diagnose actual CARD-04 rejection and identify exact SDK wrapping.
- [x] Create isolated checkout; synchronize CodeGraph and inspect verifier/tests/claim output.
- [x] Finish baseline native/dispatch/workflow tests: 39 passed.
- [x] Add verifier regression: neutral SDK wrapper succeeds; altered payload, arbitrary background, trailer injection, wrong origin, old context and later user input fail.
- [x] Run regression before implementation: exact SDK bootstrap rejected with the original first-input error.
- [x] Add minimal first-bootstrap matcher in traodoi_launch_native.py; keep claude_desktop_input_text unchanged for authority consumers.
- [x] Add generated Claude start_session instructions in traodoi.py using the same neutral background constant.
- [x] Native/dispatch/audit/authority/wake subset: 165 tests, four existing skips, no failures. New uncertain-result SDK publication integration test passed separately. Independent reviewer found no actionable issues; reviewer completed and stopped.
- [ ] Build a verified Windows candidate with source/hash receipts; preserve existing install and test-project state.
- [ ] Run one new real Desktop request; inspect native transcript/READY/proof/publication and visible coded replies from both recipients.
- [ ] Record source/build/runtime evidence and any real blocker. Do not report native success from unit tests.

## Native request acceptance

The fresh request must have both actual native SIDs, matching frozen request/attempt/revision/work IDs, accepted native proofs, published status and correct coded replies. A suggestion card, READY alone, queued wake or created tool result is insufficient. A manual Start needed by the app can be clicked under the user's direct instruction using supported computer-use; security confirmations remain untouched.
