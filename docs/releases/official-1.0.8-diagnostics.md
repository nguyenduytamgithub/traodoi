# Official 1.0.8 — hook lifecycle diagnostics, 2026-09-25

This is a diagnostic update, not a claim that the second Claude Desktop wake failure is fixed. The reported normal Stop at 17:17:56 produced an empty async hook summary; no waiter remained when the owner checked. Existing 1.0.7 manual/isolated hook tests do not explain why that real child disappeared.

## Change and evidence

- Log hook entry before stdin parsing, parsed event/session/project, lock acquisition/contention, waiting, wake revision, exit reason and exception type/location.
- Record binding loss with missing/stale app, changed project or changed session, including heartbeat age. Do not log prompt/message bodies, raw payloads, environment or exception messages.
- Local log: `~/.traodoi/hook-diagnostics.jsonl`, rotated at approximately 2 MiB with one previous file. Logging I/O errors do not discard a wake. Delivery semantics and Claude settings are unchanged.
- No hook-kill operation exists in the installer. Its interactive success message already asks users to restart Claude sessions. The local upgrade helper closes the identified GUI and waits for old hook processes to exit; it does not force-kill them. No matching Windows Application crash/hang event was found in the reported 17:15–17:28 interval; that does not exclude host cancellation.

## Build and installation

- Source commit: `b470b07a5c36bce409dd1161594b8fcc893189d4`.
- Build: `68a151ee5e4ac0cc299468e1`, 953 runtime files.
- Setup SHA-256: `91844182d8ec339c80f3b0dabdebe76fca5c379981abd40ba410d3d198f6abbd`, 11,025,175 bytes.
- Seven diagnostic cases first failed on the previous source due to absent logs; focused tests then passed. All 353 distinct tests are covered by passing results across separated runs. The first aggregate process crashed in a native Tk input test (`PyEval_RestoreThread`); all ten input tests passed separately. The remaining suite had only a stale hardcoded release expectation; the seven release tests passed after updating it to 1.0.8. Failed logs are retained, not counted as successful runs.
- Actual compiled CLI passed wake/diagnostic, review, initial-connection and discussion acceptance. Actual Setup passed fresh install, upgrade from 1.0.7, reinstall and downgrade rejection in isolated profiles. Package audit matched all runtime hashes and checked source/trial/harness exclusion and asInvoker manifests.
- Actual owner Setup returned 0; installed hashes match this build. Eleven history files, bindings and three immediate pre-install configurations were preserved. The newer owner agent instructions were restored after the installer refreshed its older template.
- GUI reopened the same Salework project and work with a fresh heartbeat. The helper's first heartbeat assertion ran before channel selection completed; a subsequent read verified the original channel without reinstalling or changing it.
- Local current installer: `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe`; immutable copy under `versions\1.0.8`. Verified rollback runtime/config/history: `D:\TraoDoi-PhatHanh\rollback\1.0.7-before-1.0.8-20260925-173927`. Preserve newer conversations when rolling back.

## Remaining live verification

The owner was asked to send a short prompt in the existing Claude Desktop session. A bounded read-only observation captured a real UserPromptSubmit at 17:51:05, parent PID 18848: the hook cwd was a linked worktree while the GUI was bound to the parent project and the same session. The hook exited `prompt_no_channel`. The historical 17:17:56 Stop transcript likewise records a linked-worktree cwd; the root-project cwd used in the manual reproduction did not match that failing case. Real Git metadata confirms common repository ownership. An isolated test with the actual 1.0.8 EXE reproduced the missing wake after a worktree cwd change. The scoped repair proceeds as 1.0.9; a delayed wake in the real Desktop still needs verification after installing that repair.

Source and official distribution remain private; the public DEMO was not changed. Detailed receipts are retained in ignored `.local-test/hook-lifecycle/`, `.local-test/official-108/` and the local candidate directory.
