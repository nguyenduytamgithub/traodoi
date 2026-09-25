# Official 1.0.9 — existing session worktree routing, 2026-09-25

## Cause and scope

The actual Claude Desktop session's hook cwd moved to a linked Git worktree while TraoDoi's live window and binding remained at the parent project. The original 17:17:56 Stop transcript records the worktree cwd. Diagnostic 1.0.8 captured real UserPromptSubmit processes at 17:51:05 and 18:03:56 from that same Claude host, exiting `prompt_no_channel`. The earlier manual test supplied the root-project cwd, so it did not reproduce the failing condition.

Three source regressions and the actual installed 1.0.8 EXE reproduced loss of preview, Stop wake and join delivery after the cwd change. The installer contains no hook-kill operation; its success screen already asks users to reopen Claude sessions.

The repair resolves a worktree cwd only to a unique, already-bound live project owned by the same agent and session, with the same Git common directory. It reads `.git`/`commondir` metadata per [Git repository layout](https://git-scm.com/docs/gitrepository-layout); it does not launch Git or change repository metadata. An exact live project at cwd takes precedence. Unrelated repositories, new sessions, ambiguous ownership and inactive projects do not borrow a binding. Both hook and join use the same resolution; scheduled markers and wake receipt behavior remain intact. Fallback binding checks the existing owner inside the project lock so it cannot overwrite a newly bound session.

No general project canonicalization, history merge, framework, Windows security setting or trial behavior was changed. Independent review confirmed the atomic fallback guard and found no other deterministic regression in this diff. A pre-existing join ownership-change window after binding and before delivery is not changed or claimed solved by this scoped fix.

## Verified build and installation

- Source commit: `da8e606d6cc9620039019718345ff65a95241c5f`.
- Build: `cf9524c454cdb141d2bf34c2`, 953 runtime files.
- Setup SHA-256: `252fb3ca02b37f77cda43488e14ac71ad85dc1cb538774437e645f82569b6b2f`, 11,030,698 bytes.
- Final unchanged source passed 368 tests: 358 in the main group and 10 native-input tests in an isolated process. This separation avoids treating the earlier 1.0.8 aggregate Tk crash as a pass. The final groups both exited 0.
- Compiled CLI passed the formerly failing linked-worktree Stop and join case, plus wake/receipt/diagnostic, initial-connection, discussion and review acceptance.
- Actual Setup passed fresh 1.0.8, upgrade to 1.0.9, reinstall, expected downgrade refusal and fresh 1.0.9 in isolated profiles. Seven owner artifacts and the existing trial ledger were unchanged by fixtures.
- Package audit matched all hashes; both production launchers compile the expected modules without test harness or trial modules. Runtime/fixture/installer receipts agree; all three PE manifests use asInvoker.
- Owner Setup exited 0. All 11 history files, bindings and three immediate pre-install configs were preserved; the newer owner AGENTS.md was restored after the installer's older template refresh.
- GUI PID 62800 reopened the same project/work and produced a fresh heartbeat. Installed runtime hashes match the accepted build.
- Current local installer: `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe`; immutable copy under `versions\1.0.9`. Rollback runtime/config snapshot: `D:\TraoDoi-PhatHanh\rollback\1.0.8-before-1.0.9-20260925-175722`. Preserve newer conversation data when rolling back.

## Live boundary

The actual Desktop hook supplied the evidence that identified the cwd mismatch. A new real Desktop Stop followed by a message delayed 1–2 minutes has not yet been observed on installed 1.0.9. The owner was asked to send a short direct prompt because native Desktop control is unavailable in this Codex session. Manual payload and isolated compiled acceptance are not claimed as completion of that live check.

Source was pushed to the existing private branch `codex/traodoi-thin-v1`; public DEMO downloads were untouched. Detailed test/build/install evidence remains local under `.local-test/official-109/`, `.local-test/official-109-final-tests/`, `.local-test/hook-lifecycle/` and `D:\TraoDoi-PhatHanh\candidates\1.0.9`.
