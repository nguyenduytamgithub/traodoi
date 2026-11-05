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

### Task 2: Claude Desktop native identity

Windows native proof e68d5618-3fdf-44a3-8cac-62974cb8a8f3 is now independently inspected: entrypoint claude-desktop, clientPlatform desktop_app, sessionId/cwd match, exact original task-notification bootstrap is the first user input, later user rows are tool results. Receipt SHAa8959d5fc4923ae57438133673643592d90ed2892772e2b8f75e814099e2feec; native source SHA397eaca3d5c57344340aca3a40475655114e79be2892c96721761003d5b06da3. Claude selected the fixture through the native Folder picker and sent once without Trust; q-only itself preserved the wrong previous folder and was insufficient. Mac native proof remains pending.

**Interface:** `verify_claude_desktop_context(project, session, *, bootstrap_text, created_at, deadline, claude_home=None) -> dict`. Find exactly one bounded native projects/*/session.jsonl. Match the first actual user input to the sender's frozen background bootstrap; require native Desktop/project/session/time metadata. Reject old conversations, sidechains/forks/compaction, a later human turn, wrong native source, orphan tool results and malformed/ambiguous data. Native turnOrigin=human is not an authorization grant: this software-sent task-notification remains connection-only.

- [x] Add eight real-file regression cases matching the observed native schema; all failed for the missing API before implementation. They cover native mismatch/time/fork, prior/later user content, native tool results versus orphan results, background marker, quoted/summary input and bounded/ambiguous/corrupt data.
- [x] Implement read-only source checks and independently run the verifier on actual Windows e68d5618 using original bootstrap.txt (sender-side outer-newline normalization), never the receipt's claimed body. Proof bootstrapSHA68c4dde097ff5853c3f9222d7e1432536a42a9aa9bcf6931cfc69b0ec693ce76, native time1793906628.267, transcriptSHA397eaca3..., codefileSHAd8e90b8b566078434c4570e151799c5821149cefd270cf0f85d654514375bdbb. External verify_real_claude_desktop_context.py/native-verified.json. Keep native metadata out of human-authority code; codex_owner_turn and Claude prompt-origin fences are unchanged. Combined Claude/Codex native17tests0.354sOK Windows, launch-claude-native-windows.log.
- [ ] Run the native/reservation/OwnerActions suites on the exact component; record Mac fixtures separately from real Mac Desktop proof. No dispatch, binding transfer, publication or whole-GĐ1 acceptance from this helper alone.
