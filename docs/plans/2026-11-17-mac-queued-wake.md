# Mac queued wake after inactivity

Owner17/11/2026 authorizes diagnosing and finishing the nearly28minute Mac wake delay with Claude and Codex Mac, autonomously. Baseline4.0.9/f215bc9; prior CHOT381 acceptance stays frozen. This change does not alter Windows dispatch, agent authority, binding, cursors, snapshots, wake text, or Desktop settings.

## Evidence and cause

At12:01:09 queue had exited0; native task started12:28:59, immediately after Desktop resumed the same thread from needs_resume. The historical queue ID is unavailable, so timing is not an invented ID correlation. Current source sends queue only. Installed Desktop26.1016.62342 has a separate codex://threads/wake/UUID route: list queue, resume if nonempty, no navigation. The renderer may release inactive threads after3hours. A loaded/busy control is separate from a dormant reproduction.

## Narrow implementation

Use one shared queue launcher at ordinary, launch and audit call sites. Keep the actual CLI Popen/argv/return object. On macOS only, a daemon completion thread waits outside the GUI. Only a real int exit0 may request one background protocol wake. No retry for queue, open, observer failure or restart. Existing persisted attempt guards continue to own notification deduplication. A sidecar per immutable attempt records queue observation and native intent/result separately; it is never a read/delivery receipt.

Find the running current-user Desktop by process executable plus Info.plist. Require one unambiguous com.openai.codex bundle, numeric version at least26.1016.62342; three staged newer Mac versions also retain the wake handler. Older/unparseable versions retain queue behavior. Validate canonical UUID. Invoke /usr/bin/open -g -a EXACT_APP codex://threads/wake/UUID once after recording intent. Never use normal thread navigation or start an absent app deliberately. A quit between process check and LaunchServices remains a narrow external race. Closing TraoDoi or queue taking longer than the30second observer deadline can leave nudge pending; do not invent a retry/daemon to conceal that boundary.

Review corrections: failure to create diagnostics for a new attempt must preserve the original queue and skip only its observer. An already existing exact-attempt intent is different: it may have sent input, so it still refuses replay even if the primary cache disappeared. Neither this journal nor queue exit0 proves receipt/read. Tests use a synthetic UUID, never a work chat SID.

## Ledger

- [x] Isolated worktree f215bc9; baseline66tests OK,4platform skips.
- [x] CodeGraph source/call paths; installed bundle/module hashes; review with Claude.
- [x] RED: real queue child exit0 causes no background wake in old bridge.
- [x] Shared helper, three integrations, package inventory.
- [x] Regression: ordering, once, failed/unknown CLI, native failure, absent/ambiguous/unsupported app, UUID, Windows argv, unchanged binding/cursors. Final snapshot1604: Windows84tests OK/36.115s; Mac full1789tests OK/332.901s,184platform skips. Earlier full snapshot1554 had one test cleanup race, fixed by joining its owned observers before removing the temporary home; no runtime change for that test repair.
- [x] Native component C1: dormant queue remains pending30.012s before wake; exact queue ID/client ID/hash becomes one native turn247.435ms after candidate protocol completion. Settings/processes unchanged, MAIN16checks and Mac21checks. Foreground/installed-view proof remains below, not inferred from this component result.
- [x] Claude source review of complete snapshot1604:354file hashes match,8changed files,166related tests OK/12skips and independent failure probes. No remaining source finding. All three staged Desktop versions retain separate wake routing and callback; static compatibility only.
- [x] Claude candidate/package and C1+D1 review accepted. Clean source dc8db65fdc0eaf3ffc7a1f78cdc009f942605ce2 packaged and installed once with rollback backup; all55 installed files match. Original production channel/sessions restored and protected settings/bindings/cursors unchanged.
- [x] Installed ordinary-view E1 completed: queue-exit to native task440.878ms, native-open exit to task277.809ms; one matching message, completed turn and nonce POST. MAIN30/30 and independent Codex Mac45/45 checks pass.444foreground samples, no observer errors. Final evidence and limits recorded in the linked acceptance note.

Completion evidence as of17/11/2026 19:00:56 UTC+7, plus Claude's independent E1 review delivered19:07:37, is recorded in [Mac queued wake acceptance](../diagnostics/2026-11-17-mac-queued-wake-acceptance.md). The installed runtime remains4.0.9+dc8db65; subsequent documentation commits do not change that installed identity. E1 ran a real ordinary view from the installed runtime with an isolated TEST home; production source/process/channel identity was verified separately. MAIN, Codex Mac and Claude checked E1. A naturally occurring production-chat wake remains unobserved; no synthetic owner input was sent to production.

Detailed raw evidence and coordination receipts: C:\Users\Admin\.traodoi\investigations\20261117-mac-wake-delay-fix. Native fixture evidence: /Users/tam/.traodoi/evidence/mac-wake-delay-fix. Component-native and isolated integration checks do not imply every audit/launch UI workflow was rerun.

Known limits: the Desktop wake route is verified in installed/cached bundles, not a published stable API. Windows behavior is unchanged and this change does not repair dormant Windows threads. If the primary wake cache disappears but a native attempt journal survives, the existing intent refuses replay and the view can report WAKE_ERROR even if the earlier queue succeeded. These are not delivery/read receipts.
