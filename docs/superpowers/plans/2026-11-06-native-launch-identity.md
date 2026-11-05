# Native Desktop launch identity verification plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans inline. This is a request-scoped GĐ1 verification component under CHỐT29, not a change to owner-turn authorization.

**Goal:** Verify an actual newly created Codex Desktop context belongs to the expected project, parent and immutable bootstrap before accepting a launch receipt.

**Architecture:** Independently read the native local rollout header and the app-generated create_thread delegation envelope. Require the observed Desktop origin, a fresh non-forked root session, the exact parent/bootstrap and the reservation's time interval; reject ambiguous, corrupt or subsequently redirected contexts. This component creates no chat, transfers no binding and grants no execution/review/human authority.

**Tech Stack:** Python standard library and existing bridge canonical paths. Native schema characterized by actual Windows Desktop proofs in external desktop-tool-route.md; no new server, service, framework or UI automation.

## Global Constraints

- Keep codex_owner_turn's fresh-human guards. An agent_created_thread bootstrap is delegated diagnostic input.
- Do not infer delivery/receipt from queue SENT, link-open or a copied channel body.
- First-party tool route is proved on Windows in both projectless and exact-project modes; Mac and Claude route proofs remain pending. This verifier alone does not select/complete the product launch adapter.
- Match request source before the existing project transaction rechecks binding_revision and readiness. Publication/recovery and GUI/Telegram are separate pending GĐ1 integrations.

### Task 1: Independently verify native source identity

**Files:** Create `traodoi_launch_native.py`, `test_launch_native.py`.

**Interface:** `verify_codex_desktop_context(project, session, *, parent_session, bootstrap_text, created_at, deadline, codex_home=None) -> dict`. The expected bootstrap comes from the frozen owner request, never from the child's claimed receipt. The default native root is CODEX_HOME or ~/.codex; the optional root permits real disposable fixtures.

- [x] Write a real-file fixture matching the observed session_meta and codex_app/create_thread function_call_output schema. A matching context returns its independently verified session/project/parent/bootstrap SHA256.
- [x] Verify RED before implementation, then implement bounded JSONL parsing and exact native source checks. Initial8tests failed for the missing verifier; malformed timestamp also reproduced AttributeError before the explicit type guard.
- [x] Exercise wrong project, old/late timestamp, CLI/fork/human source, wrong parent/body, quoted fake metadata, a prior assistant/human turn, damaged/ambiguous/oversized transcript and later human redirection. All reject. Latest combined native+reservation24tests2.315sOK on Windows; external launch-native-windows.log.
- [x] Independently invoke the verifier against actual exact-project Windows01a1ace0-a822-7160-99e4-ac33d6e7c4a1 using the original sender bootstrap expected-bootstrap.txt, not child-derived expectation. Actual parent01a1abf6-6095-7a03-b6b4-eb94898c3778, sourceCodexDesktop/agent_created_thread, cwdcanonicalTraoDoi, created1793901766.902. BootstrapSHAe397d15662438dccd6375055b5c04c23c86fd1c6ed913076969029dd43144bb7; actual model receipt nonce/session matched. External verify_real_desktop_context.py and desktop-proof/codex-project-tool-b275fd97/native-verified.json record the independent check. This is Windows native verification, not Mac proof or whole GĐ1/publication acceptance.
- [ ] Add the module to source runtime packaging when it becomes a dependency of the launch receiver. Keep storage/native verification and whole GĐ1 completion distinct.
