# Remove discussion round limits — implementation and delivery ledger

> Execute inline with systematic debugging, TDD, and verification-before-completion. Direct owner authorization: remove the three-turn logic entirely, check carefully, patch and install on main + secondary 1. No additional approval gate is needed for that scope.

**Goal:** Owner-authorized agent exchanges continue beyond three turns, including old threads, until normal owner controls stop them.

**Design:** Remove numeric gating and automatic exhaustion transitions, not merely increase the limit. Keep historical max_rounds/round fields readable but inert. During folding ignore only the legacy auto-limit `awaiting_decision` event whose exact reason is `het vong phan bien`; never ignore owner close/stop/CHOT. Remove extension buttons on desktop and Telegram. Keep old CLI options as explicitly obsolete compatibility inputs, without setting a limit or writing thread events. Reject stale Telegram extend operations with a clear no-limit message.

**Alternatives considered:** Raising the number leaves a future cap; unlimited only in Discussion leaves the diagnosed legacy path broken. Removing enforcement across both existing authorized modes satisfies the request without broadening permission.

**Tech:** Python/unittest, Tk, Telegram controller, Nuitka/NSIS existing pinned toolchain. Version 2.1.1.

## Constraints

- Preserve CHOT, assignment, review/rework, frozen snapshots, replay protection, one proactive turn per new external message, owner permission, and binding rules.
- Do not edit real thread data or manually bind agents. Installation may gracefully stop/restart TraoDoi GUI and its Telegram worker after backing up persisted data; retain backup per host. Do not close Claude/Codex. No push/public release.
- Reuse clean isolated worktree C:/Users/Admin/.codex/worktrees/traodoi-telegram-v2/traodoi from d214ce7; branch codex/remove-round-limit. Root checkout is unrelated.

## Work

- [x] CodeGraph refresh/query, inspect reply_status, compose gate, cmd_post transition, labels, GUI/Telegram extension paths and historical tests.
- [x] Baseline: `python -B -m unittest test_discussion_unlimited test_proactive_compose -v`.
- [x] RED: add test_round_limits_removed.py covering legacy over-cap join/generated POST, wake, bounded compose, old auto-cap recovery, owner boundaries, inert compatibility inputs and output. Add Telegram no-extension case outside Discussion. Run new tests and save failure log.
- [x] GREEN: change traodoi.py gating/folding/creation/output/compatibility/GUI, traodoi_owner.py stale extend rejection, traodoi_telegram.py menu. Update previous tests that explicitly required the removed feature; retain their safety assertions.
- [x] Documentation/version: traodoi_version.py, test_release_version.py, docs/TRAODOI.md, HUONG-DAN.md, CHANGELOG.md. Remove active directions to extend rounds. Historical release notes stay historical.
- [x] Targeted tests, fresh CodeGraph query, inspect diff, independent review and fix findings. Full `python -B -m unittest discover -v`; retain exact source and result.
- [x] Commit source, build with existing D:/TraoDoi-Build-20260911 runtime; inspect --help before invoking build. Verify both launchers and package.
- [x] Compiled acceptance on isolated homes: reuse regression CLI fixture against EXE; continue >3 turns in legacy allowed thread, read/wake, duplicate/stop/close/CHOT guards and no history mutation by compatibility commands. Existing attachment/package acceptance where affected.
- [x] Install same hash-verified Setup on DESKTOP-KGCHMET and SSH may-phu-1/DESKTOP-TJU00GG. Inspect existing Install-Verified.ps1/Verify-Installed.ps1 before adapting. Preserve current CodeGraph/Superpowers integration. Hash-check runtime, data-prefix continuity, app build and fresh heartbeat on each. Remove only temporary test scheduled tasks.
- [x] Receipt docs: exact source SHA/build/setup hash/tests/install verification and remaining limits. Commit receipt; final concise Vietnamese outcome with file links.

## Evidence

Initial source gates: traodoi.py reply_status:803, compose:874, cmd_post:1230 and auto-await:1316; numeric read output:1926 and GUI extension:3116; Telegram _config extension:151. Baseline/RED/GREEN logs under ignored .local-test.

### Source verification progress

- Baseline 23 tests passed. Initial RED: new cap regressions 8 failures; Telegram regular-exchange extension menu 1 failure.
- Additional RED/GREEN boundaries: old manual permission survived close/reopen and owner CHOT after cap removal. Fold now revokes it at both events; only new owner permission resumes the legacy exchange.
- GREEN core: 50 tests / 119.884 s. Remaining governance/owner/release group: 99 tests / 48.299 s.
- Independent reviewer reproduced both boundary findings, rechecked the fixes with 4 passing regressions and found no remaining material issue in the reviewed diff. No numeric production cap remains; compatibility fields are inert.
- Full suite PASSED on frozen production source: 812 tests in 464.828 s; 807 passed, 5 Windows symlink-permission skips, exit 0. Logs in .local-test/round-limit-*.log. Do not edit code while this final suite runs.
- Installation preflight: verified main DESKTOP-KGCHMET session 1 and SSH may-phu-1 DESKTOP-TJU00GG session 5, both running 2.1.0 / 7900d16f542c6897e980a7e9. New helper scripts staged only, not run. PowerShell parser reports no errors. Helpers preserve history prefixes during legitimate concurrent appends and verify external Claude/Codex + MCP configuration.
- Delivery decision follows direct user scope: keep branch/worktree, commit locally, build and install both machines. No merge/push/public release.

### Completed delivery

- Source commit d7cf4802ccfb4861030ab4c62dbd2c6d2405f1d0. Both launchers/build/setup passed. Toolchain needed process-local NUITKA_CACHE_DIR and Zig PATH restored; no source change or dependency upgrade.
- Version 2.1.1, build f2374aeeeccb198e9c0cfdab, Setup SHA-256 1196f3b01cc750bd90bb3597dc085b1eeff7ea91c28cc9abcd974dd6658eaca3.
- Compiled acceptance: 17 round/discussion cases, 10 missed-Claude cases, attachment/GUI smoke all passed. Source clean in receipt.
- Installed and independently verified main and secondary 1, same build, 954 runtime files each, responding GUI in sessions 1/5 and fresh heartbeats. Data and external tool integrations unchanged. Retained backups on each host; removed temporary remote installer task.
- Old remote hook intentionally retained: its wake path has no numeric cap and does not call fold/reply_status; a new join uses the replaced launcher. No synthetic live conversation, rebind, agent-app restart or public release.
- Full receipt: docs/receipts/2026-10-14-round-limits-2.1.1-two-machines.md. Work complete; retain branch and worktree.