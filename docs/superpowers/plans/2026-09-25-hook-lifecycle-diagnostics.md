# Claude Desktop hook lifecycle investigation

User reports no live waiter after normal Stop on installed 1.0.7 and asks for minimal lifecycle logging plus a real Claude test delayed 1–2 minutes. Do not equate a manual hook payload or an isolated suite with the Desktop session.

- [x] Verified installed session has GUI but no waiter; transcript at 10:17:56Z has Stop hook summary with no output/errors. Current hook configuration uses exec args, timeout 32400 and asyncRewake. No Claude debug log is enabled for that session.
- [x] Installer source has no hook process kill; interactive and CLI success already instruct restarting Claude. Prior owner upgrade helper closed the exact GUI and waited for old hooks to exit; verified zero before Setup. This cannot by itself explain a new Stop two hours later.
- [x] Add small best-effort hook lifecycle log: entry before parsing, event/session/project/active-stop, lock acquired/busy, waiting, terminal reason, exception type/stack location. Never log prompts, payload bodies, environment or credentials. Existing wake behavior unchanged. Log rotates at approximately 2 MiB and keeps one previous file.
- [x] Test logging/exit paths including malformed input, lock contention, binding loss, timeout, wake, exception and logging I/O failure. Built and installed official diagnostic 1.0.8, build `68a151ee5e4ac0cc299468e1`, without declaring root cause fixed. Compiled acceptance and all five Setup fixture steps passed; 953 runtime files verified.
- [x] Back up and install verified diagnostic runtime; preserve history/config. Captured real Desktop prompt hook and historical Stop cwd evidence, identifying linked-worktree mismatch. Native Desktop control is unavailable in this Codex session; requested the minimal owner action for the final delayed-wake test.
- [x] Use runtime evidence to choose the scoped repair and push private source. Official 1.0.9 passed 368 final tests, compiled worktree/review/discussion/connection acceptance, Setup fixtures, package audit and actual owner installation. Eleven history files, bindings and three configs preserved; same project/work reopened.
- [ ] Verify a new real Desktop Stop and a message delayed 1–2 minutes on installed 1.0.9. Awaiting owner interaction; do not claim the compiled fixture completed this step. See [1.0.9 receipt](../../releases/official-1.0.9-worktree-routing.md).

Authoritative reference: https://code.claude.com/docs/en/hooks documents asyncRewake + exit 2 and recommends --debug/--debug-file for hook lifecycle. A one-shot `claude -p` teardown can cancel background hooks, so that is not a substitute for the user's persistent Desktop session.

## Verification ledger

- RED: seven new diagnostic cases failed on 1.0.7 because no log existed; existing wake-on-log-failure behavior remained intact. GREEN: 29 focused tests passed, then added owner-change and log-rotation coverage.
- Aggregate suite stopped inside the native input test with Python 3.14 `PyEval_RestoreThread` in Tk `update`; retain `.local-test/hook-lifecycle/full-tests.log`. All ten native input tests passed in a separate process. Remaining suite ran 343 tests: 342 passed and the old hardcoded release assertion expected 1.0.7. Updated that assertion for 1.0.8; all seven release tests passed on recheck. All 353 distinct tests are covered by passing results across these runs; the crashed aggregate run is not a pass.
- Owner runtime/config/history backup: `D:\TraoDoi-PhatHanh\rollback\1.0.7-before-1.0.8-20260925-173927`. Actual Setup returned 0; 11 history files, bindings and three configs preserved. First GUI heartbeat had not selected a channel yet; fresh read confirmed the same channel and project, with no reinstall/reselection. See [receipt](../../releases/official-1.0.8-diagnostics.md).
- Source repository privacy was freshly verified private. No public DEMO or download changes are in scope.

## Live finding and bounded repair

At 17:51 the installed 1.0.8 hook, parent PID 18848 (the real Claude Desktop Code session), logged UserPromptSubmit from a linked Salework worktree and exited `prompt_no_channel`. The live GUI remains bound to the parent Salework project and the same session. The original 17:17:56 Stop transcript also records a linked-worktree cwd, not the project root used in the manual reproduction. Both inspected worktrees share the parent repository's Git common directory.

- [x] Regression: three source tests and the installed 1.0.8 EXE failed to reach the paired parent from a linked worktree. Added real-Git cases for unrelated repositories, new/other agents and sessions, ambiguous ownership, inactive apps, exact worktree windows, outside worktrees, scheduled markers and receipt continuity.
- [x] Resolve only an existing same-agent/same-session live binding with matching Git common directory, using read-only `.git`/`commondir` metadata. Do not merge project histories or change general project canonicalization. Apply to hook and join so the actual-cwd join instructions also keep working. Preserve scheduled-session guards. Fallback rebinding requires the same existing owner inside the binding lock, preventing TOCTOU takeover; two additional tests failed first, then passed with this guard. 81 focused tests passed.
- [x] Built and installed distinct 1.0.9, `cf9524c454cdb141d2bf34c2`; immutable 1.0.8 retained. Compiled worktree routing, upgrade and preserved data verified. Final real Desktop Stop/delayed wake remains the unchecked step above.

Review: independent reviewer confirmed the new fallback ownership guard runs inside the project transaction and found no further deterministic regression in this diff. The pre-existing possibility of ownership changing after join binding but before output is outside this bounded routing fix; this change does not claim a new atomic delivery guarantee. No framework or global project merge was introduced.
