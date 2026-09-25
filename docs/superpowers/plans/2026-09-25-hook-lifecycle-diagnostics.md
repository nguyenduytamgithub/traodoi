# Claude Desktop hook lifecycle investigation

User reports no live waiter after normal Stop on installed 1.0.7 and asks for minimal lifecycle logging plus a real Claude test delayed 1–2 minutes. Do not equate a manual hook payload or an isolated suite with the Desktop session.

- [x] Verified installed session has GUI but no waiter; transcript at 10:17:56Z has Stop hook summary with no output/errors. Current hook configuration uses exec args, timeout 32400 and asyncRewake. No Claude debug log is enabled for that session.
- [x] Installer source has no hook process kill; interactive and CLI success already instruct restarting Claude. Prior owner upgrade helper closed the exact GUI and waited for old hooks to exit; verified zero before Setup. This cannot by itself explain a new Stop two hours later.
- [x] Add small best-effort hook lifecycle log: entry before parsing, event/session/project/active-stop, lock acquired/busy, waiting, terminal reason, exception type/stack location. Never log prompts, payload bodies, environment or credentials. Existing wake behavior unchanged. Log rotates at approximately 2 MiB and keeps one previous file.
- [ ] Test logging/exit paths including malformed input, lock contention, binding loss, timeout, wake, exception and logging I/O failure. Version and build an official diagnostic update without declaring root cause fixed.
- [ ] Back up and install verified runtime; preserve history/config. Obtain one real Desktop turn, inspect its child hook and wait 1–2 minutes, then observe the requested test message and wake receipt/transcript. Native Desktop control is unavailable in this Codex session; request the minimal owner action when instrumentation is ready.
- [ ] Use runtime evidence to choose the smallest repair, verify it on real Claude, then push private source and accurate release evidence. If blocked on owner interaction, report that boundary instead of claiming fixed.

Authoritative reference: https://code.claude.com/docs/en/hooks documents asyncRewake + exit 2 and recommends --debug/--debug-file for hook lifecycle. A one-shot `claude -p` teardown can cancel background hooks, so that is not a substitute for the user's persistent Desktop session.

## Verification ledger

- RED: seven new diagnostic cases failed on 1.0.7 because no log existed; existing wake-on-log-failure behavior remained intact. GREEN: 29 focused tests passed, then added owner-change and log-rotation coverage.
- Aggregate suite stopped inside the native input test with Python 3.14 `PyEval_RestoreThread` in Tk `update`; retain `.local-test/hook-lifecycle/full-tests.log`. All ten native input tests passed in a separate process. Remaining suite ran 343 tests: 342 passed and the old hardcoded release assertion expected 1.0.7. Updated that assertion for 1.0.8; all seven release tests passed on recheck. All 353 distinct tests are covered by passing results across these runs; the crashed aggregate run is not a pass.
- Owner runtime/config/history backup: `D:\TraoDoi-PhatHanh\rollback\1.0.7-before-1.0.8-20260925-173927`. No install performed yet.
- Source repository privacy was freshly verified private. No public DEMO or download changes are in scope.
