# Mac queued wake: installed acceptance, 17 November 2026

The authorized Mac wake repair is complete. A real dormant TEST chat, woken through an ordinary view using the installed runtime, began its task **440.878 ms after queue exit was observed**. One native message, one completed turn and one matching reply receipt were verified. This note records the installation and acceptance checkpoint through 19:00:56 UTC+7, plus Claude's independent review delivered at 19:07:37; it is not continuous monitoring.

## Artifact identity and scope

| Item | Identity |
| --- | --- |
| Base | `f215bc9ee7db8c22f9c258210fb93077b9eae04b` |
| Runtime source | `dc8db65fdc0eaf3ffc7a1f78cdc009f942605ce2` |
| Branch | `codex/mac-queued-wake-20261117` |
| Installed label | **4.0.9 + dc8db65**, local Mac hotfix |
| Package | `TraoDoi-4.0.9-macOS-arm64-dc8db65.zip` |
| Package SHA256 | `a71d318078ec24771670660bd228848fa7010a433bb746ccd7160e8c8482d10c` |
| Build manifest SHA256 | `9d7ef1641001823fc67f961bac5d13ed0df61b9df7a0a954f60949e2458e8259` |
| Installed manifest SHA256 | `a444209999c21a688c95acf2d53846921f44d3e843e5494181ed8da2e227ee6d` |
| Shared helper SHA256 | `bc47604057c46ed5395c0d7da06b6ea833a028e80f7f4a3e659ec5753dce9e52` |

Later documentation-only commits do not change the runtime source or package above. This branch has not been merged into `main`, tagged or published as a shared release. The old runtime also displayed 4.0.9, so the version label alone cannot identify the fix.

The owner directly authorized diagnosing, fixing, installing and independently checking the nearly 28-minute Mac wake delay with Claude and Codex Mac. The owner subsequently authorized discarding unsent TraoDoi drafts when a necessary restart requires it. The incomplete earlier draft inspection remains recorded as incomplete; permission to discard was not relabelled as proof of an empty draft.

## Cause and repair

The old bridge queued the message without resuming a chat that Desktop had released from memory. In the historical incident, queue completion was observed around 12:01:09 and the native task began at 12:28:59, immediately after Desktop resumed the chat from `needs_resume`. The historical queue ID is unavailable, so this timing is not an exact queue-ID correlation.

Controlled component check C1 held the same queued item pending for 30.012 seconds in a dormant native TEST chat. A single background wake then started that item 247.435 ms after the protocol command completed. A busy-chat control was distinguished from a dormant chat waiting for resumption.

`traodoi_codex_queue.py` now supplies the shared helper for ordinary, launch and audit queue dispatch. On Mac, only an actual integer queue exit code of zero permits one background wake for the exact canonical UUID. It verifies one compatible running Desktop bundle, persists the attempt intent and invokes the separate queued-thread wake route with `/usr/bin/open -g`. The original queue child is returned to its caller. Windows keeps its original runner and options.

There is no queue/open retry, new daemon, cursor reset, binding change or authority expansion. Failure to create optional diagnostics for a new attempt preserves queue submission and skips the observer. A surviving intent for the exact same attempt refuses replay even if the primary cache is lost. Neither the intent nor queue exit zero is a delivery/read receipt.

## Verification

| Check | Result and boundary |
| --- | --- |
| Windows focused regression suite | 84 tests OK, 36.115 seconds |
| Mac full suite, snapshot 1604 | 1,789 tests OK, including 184 platform skips; 332.901 seconds |
| Claude independent source review | 166 related tests OK, including 12 skips; failure probes and complete 354-file snapshot review |
| C1 component-native experiment | Same queued item pending 30.012 seconds, then task starts 247.435 ms after native command completion; MAIN 16 and Mac 21 checks |
| D1 packaged ordinary view | Queue exit to task 618.887 ms; exact message/client/content match, one completed turn and reply; MAIN 21 and Mac 30 checks |
| E1 installed ordinary view | Queue exit to task 440.878 ms; native command exit to task 277.809 ms; MAIN 30/30 and Codex Mac 45/45 checks |

The Mac full suite ran on a precommit snapshot. Its 354 files map to runtime commit `dc8db65`: 20 byte-identical, 333 differing only by CRLF/LF, and one plan-ledger update. Runtime/test semantics did not change. This is not a claim that the full suite ran on the postcommit Git-LF archive. The earlier snapshot 1554 had one test-cleanup race; teardown was corrected to join its own observers before deleting its temporary home. The earlier failed evidence is retained.

Claude independently verified the exact package and accepted C1+D1 evidence at 16:41:30. E1 acceptance is independently established by MAIN and Codex Mac. Codex Mac's verdict is `PASS_INSTALLED_RUNTIME_E1_TEST_HOME`. In a subsequent read-only review delivered at 19:07:37, Claude rehashed all ten embedded E1 records, recalculated the timings, inspected native events/foreground samples and directly checked the installed production process and manifest over SSH. Claude reported no finding and accepted C1+D1+E1 as proof of the repair, while distinguishing it from a naturally occurring production-chat wake.

## Installation and E1

The authorized old production window was closed once. The official installer ran once, exited zero at 18:50:46, and all 55 installed runtime files matched the source/package manifests. The official launcher ran once and started the replacement production process at 18:50:56. A subsequent ordinary refresh restored the original project, channel, agent sessions and binding revision. Initial startup's transient empty channel was retained in the evidence.

E1 used a real ordinary view from that installed runtime, a fresh isolated TEST home and an existing native TEST chat. The completed chat was rechecked as not loaded before the single probe. Production process/source/channel identity was checked separately; no synthetic owner input was put into the production bus. The native message matched the full queued content and client ID. One matching turn started and completed, one generated POST had an exit-zero saved receipt and persisted nonce, and the queue was empty afterward. The disposable TEST view was stopped after completion; production remained running.

E1 collected 444 successful foreground samples with no observer errors. Of these, 373 samples covered 19.455 seconds from before the native wake through task completion, with a stable non-Codex front application. Desktop also recorded an unfocused renderer at completion. This is sampled evidence, not an assertion about every instant. The diagnostic D1 observer had later `EMFILE` errors; E1 explicitly closed its SQLite connections. D1 was not replayed or rewritten.

The Desktop and app-server processes, model, effort, approval mode, sandbox, agent settings, bindings and production cursors remained unchanged. A rollback backup of the previous runtime and its manifest was retained before installation. Rollback must preserve current bindings/cursors and must not replay any prior queue, native action or reply.

## Evidence and limits

Raw records remain in the local `20261117-mac-wake-delay-fix` investigation directory and the Mac `mac-wake-delay-fix` evidence directory. They contain native identifiers and local state and are not copied into Git. The [plan ledger](../plans/2026-11-17-mac-queued-wake.md) records their local locations.

| Local record | SHA256 |
| --- | --- |
| `installed-E1-verification.json` | `7333eb57f369cd2027e5affe100cb270bfbe4ad58260b02671e0fd689d3c224b` |
| `mac-E1-final-review.json` | `c96f0e5fb179d2d998ba2c039b866528c42cf64d77d651e2f41207c8d24592c4` |
| `candidate-test-mapping.json` | `499978d23e43592ac74b447d646382e719098e5e9e07aa3becc66df0e224f87f` |
| `mac-full-tests-1604.log` | `d32760480f277baeb639acba1907eb75a91c372352ff2cd77a7e9ad62e33ec92` |

- The separate native wake route is verified in installed Desktop 26.1016.62342 and in three cached newer bundles. Cached-source inspection is not runtime proof for those versions or a public API stability guarantee.
- TraoDoi must remain running until queue completion within the observer's 30-second deadline. Closing it earlier or exceeding that deadline can omit the supplemental wake; there is no catch-up daemon or retry.
- A narrow race remains if Desktop quits after process verification but before LaunchServices handles the open request. Absent Desktop is not deliberately started by this helper.
- E1 verifies the ordinary installed-view path with a real native TEST chat. It does not establish every audit/launch UI workflow or fix dormant Windows chats. No Windows runtime was deployed.
- At Claude's 19:06 production check, no ordinary production-chat wake had yet used the new helper. The first naturally occurring production wake remains unobserved; no fake owner input or additional replay was sent to manufacture that evidence.
- Claude noted a 109-second interval between the E1 not-loaded recheck artifact and queue creation that its embedded Desktop log excerpt did not independently cover. The causal conclusion also uses C1 and D1; the excerpt alone is not proof that no resume occurred anywhere in that interval.
- Desktop can show its ordinary turn-complete notification. There is no direct internal `thread/resume` RPC receipt; conclusions use queue identity, native events, Desktop logs and sampled foreground state.
- Source checks, package identity, installed identity and native receipt are distinct evidence levels. No `SENT`-to-received/read inference is made.
