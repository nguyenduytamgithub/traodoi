# TraoDoi review and compose reliability

User authority: direct request to investigate both failures and patch TraoDoi, followed by explicit instruction to install on the main PC and secondary PC 1, then provide incident and patch reports for another agent to review. Preserve the existing 2.2.1 changes. No Salework edits or real report replay.

Goal: reject malformed reviews before a one-shot send and let a fresh verified human turn replenish exactly one read-only proactive turn under project ON.

Design: keep all six report sections mandatory. Generate frozen report check commands using the same files, authority and artifact snapshot. Check performs validation without appending reports/importing attachments/advancing cursors. Only failures known to precede append get saved=false diagnostics. Keep uncertain persistence failures ambiguous.

Direct-owner activity: record only an envelope verified from the native agent transcript/hook, with session/project/turn identity, no prompt content. A repeated turn does not replenish quota. Wake/scheduled/subagent/unknown origin cannot replenish. Activity is a separate event, never an owner message/decision; it cannot change execution/review phase or recipient ownership. OFF/STOP/stale app remain enforced.

Existing isolated checkout: C:/Users/Admin/.codex/worktrees/traodoi-telegram-v2/traodoi; branch codex/traodoi-review-compose-fix. Prior dirty files copied to the session artifact directory traodoi-fix/baseline with patch and hashes.

- [x] Investigate first failure with source and installed EXE. Capture original rejected report and receipt.
- [x] Read remote May-phu-1 diagnostic files through SSH; verify quota denial and direct owner activity gap.
- [x] Sync CodeGraph and inspect compose/report/hook paths, existing tests and branches.
- [x] Add regression tests first: native owner turn after spent compose, duplicate same turn, background/unknown/OFF/STOP and authority preservation.
- [x] Implement owner-activity handling in traodoi_prompt.py + traodoi.py; verify stale pre-upgrade turns, scoped worktree resolution and explicit malformed origin rejection.
- [x] Add report check regression: old rejected body, valid body, no report/attachment/cursor writes, frozen snapshot and uncertain post-append write safety.
- [x] Implement check mode, generated check commands and clear pre-append rejection metadata; update agent guidance and release notes.
- [x] Run targeted tests then full source suite; review complete diff against baseline and synchronize CodeGraph. Final targeted 57 tests OK / 293.067s. Broad run 888 tests / 1238.162s, 3 GUI/input failures and 5 skips; NOT a green full suite. Narrow recheck 3 tests: 2 pass, 1 Unicode failure also reproduced using the saved pre-patch 2.2.1 core.
- [x] Build 2.2.2 runtime/Setup, verify manifest and exercise both regressions with EXE in temporary homes. Final EXE 12 tests OK / 79.006s; build cbaa48fb788c962157764071. Independent source review repaired and rechecked worktree/unknown-origin findings.
- [x] Prepare concrete result/source/runtime evidence for owner before installation.
- [x] Back up and install the exact 2.2.2 Setup on the main PC; verify runtime, GUI identity and protected history/configuration. DESKTOP-KGCHMET: Setup/CLI/GUI verify exit 0; 74 protected files unchanged; GUI PID 10824, correct Salework channel, fresh heartbeat; installed EXE 12 tests OK / 73.853s.
- [x] Install the same SHA256-verified Setup on secondary PC 1; verify independently and preserve its project, binding and execution policies. DESKTOP-TJU00GG: Setup/CLI/GUI verify exit 0; 14 protected files unchanged; GUI PID 21604, correct TANGTHUNHAP channel; temporary Interactive/Limited task exit 0 removed; execution policy unchanged.
- [x] Prepare incident report, patch report and complete source/test/install evidence for external review in C:/Users/Admin/Desktop/TraoDoi-2.2.2-review-20261018. Both hosts final CLI/GUI manifest checks exit 0 with identical binary SHA256. Secondary1 agents resumed naturally: original history prefix intact and cursors only advanced; no reset. Final response hands over the reports/archive.

Scope limits: existing broad-suite GUI/input failures remain outside these two fixes; image/audio-only native owner turns without text remain unverified/rejected. Keep branch and worktree; no merge/push/publication or real KT-16 report replay. Installation is now explicitly authorized on the two named machines.

Commands for targeted checks: python -B -X utf8 -m unittest test_direct_owner_compose test_report_preflight test_proactive_compose test_evidence_integration test_autonomy_policy test_worktree_diagnostics test_direct_worktree_handover test_greeting_handover.
Full source suite: python -B -X utf8 -m unittest discover -p "test_*.py".
Runtime check: reuse regression fixtures with command_prefix pointing to the verified candidate EXE; all homes temporary.

Progress/evidence ledger: session artifact directory C:/Users/Admin/.codex/visualizations/2026/10/18/01a14cf9-dd60-7f32-a1c4-9964ec4a82b3/traodoi-fix. Keep current files, test outputs, build receipt and source manifest there for resume.

Installation receipts/backups are in C:/Users/Admin/Downloads/TraoDoi-2.2.2-20261018-review-compose on each host. Main backup 154520, secondary1 backup 154653. Review handoff folder C:/Users/Admin/Desktop/TraoDoi-2.2.2-review-20261018. Old hook listeners were preserved and are not claimed reloaded. Real KT-16 report remains unsent after its rejection; no retry authorized here.

## Independent review and narrow 2.2.3 clock repair

The owner directly authorized the second reviewer to repair proven remaining bugs and build/install both machines. Independent source and installed2.2.2 probes demonstrated older native activity incorrectly replenishing a turn when it preceded POST within the same second: native timestamps retained fractions but POST at was truncated to seconds. All probes used disposable homes. No KT16 report retry is authorized or performed.

Repair: new proactive POST records preserve microseconds; legacy seconds-only records require a native turn beyond the whole recorded second. Preserve accurate ordering for both older and genuinely newer same-second turns against new precise records. Normal message timestamps and every report/ownership fence remain unchanged.

Five regression checks were added before the fix: legacy same-second rejection and proactive timestamp precision were RED; legacy next-second acceptance and precise before/after ordering already passed. Source2.2.2 preserved under the independent review baseline and original packet. Release2.2.3 will be frozen, verified and built before backed-up installation/readback on May_Chinh/May_Phu_1. Current execution details remain in C:/Users/Admin/.codex/visualizations/2026/10/18/01a13444-6896-7480-9306-ebf9025f814b/traodoi-222-independent-review/PROGRESS.md.

Compiled GUI acceptance found a second real boundary defect before installation: a bare PowerShell call to a GUI-subsystem EXE prints its refusal but leaves LASTEXITCODE unset, so the encoded launcher exits0. Three refused GUI generated actions reproduced this. A Windows GUI-subsystem OS fixture (WScript, only sleep/exit7) reproduced the same failure through PowerShell and Git Bash before the fix. Add Out-Host to the native command pipeline so PowerShell waits and captures the exact process exit code; keep arguments/snapshots/body files untouched. Preserve candidate1 logs/build; freeze a separate candidate2 for full source and CLI/GUI acceptance before any installation. Both fixes remain release2.2.3 because no2.2.3 candidate has been installed or released.
