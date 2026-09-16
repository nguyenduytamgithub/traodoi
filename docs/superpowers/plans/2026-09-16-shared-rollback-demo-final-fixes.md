# Shared rollback and DEMO final fixes — implementation plan

> Use systematic-debugging, TDD, independent code review and verification-before-completion. User explicitly authorized fixing both channels and asked not to stop at another list of bugs. Continue without another design/permission question. Use existing official checkout/current branch and existing linked DEMO worktree; installed runtime is separate and must be preserved.

**Goal:** Fix the shared failed-replacement review loss plus all three findings from the final DEMO r2 audit, verify both branches and build official 1.0.4 / DEMO 0.0.4 candidates, push both private source branches.

**Architecture:** Keep the existing JSONL history, review rules and two trial modules. Restore exact pre-operation history for a failed replacement under the same locks that exclude other writers; do not revive ordinary closed reviews by adding special grant metadata. Use the existing trial checkpoint at final wake/bind admission and preserve the existing output writer. No framework, dependency, license server, service, database or history-schema change.

**Tech stack:** Python standard library/Tk; existing Nuitka/Zig/NSIS toolchain.

## Scope and design decisions

- Official base `495cf7188bd6cfc99c0b3c000960ac913234002d` on `codex/traodoi-thin-v1`; DEMO base `419fa00bf60559765dd1f13c1dbc13a5ea2028cc` on `codex/traodoi-demo`.
- Official version becomes 1.0.4 because published 1.0.3 bytes remain immutable. DEMO stays unpublished 0.0.4; candidate folder r3 distinguishes internal verification only.
- Do not install over owner profile, publish/change current links, SSH, erase history or trial state. Continue using the separate fixture homes. No default WindowsTrialIO in tests: constructor guard, fake IO and mocked Windows calls.
- Do not change Unicode widget, brand, actual-close invalidation, assignment/snapshot/review authorization or the supported modest-deterrence limits.
- For rollback, reject the alternative of interpreting an ordinary close+reopen as a restored review. Instead lock project replacement then affected threads in canonical order. Because all mutation is append-only, preopen existing files, record byte offsets and persist a small recovery-offset manifest before mutation. On handled failure truncate only operation-appended tails; remove a new target only after exclusive creation established ownership. Attempt every restore, retain the recovery manifest and surface original plus rollback errors if restoration fails. Do not erase unrelated/concurrent history or claim crash-atomicity across files. No full-history copying or new recovery framework.
- New and reopen share the operation boundary. Validate target/conflicts under locks before close. Keep trial final admission before the first mutation; do not hold its storage lock across conversation IO or subprocess calls.
- Review all failure stages: close append/output, new target creation/append, reopen append, rollback failure, ordinary close/reopen and an authorized report arriving around the operation. Preserve single-active-work semantics.

## Task 1 — DEMO deferred effects and diagnostics (independent worker)

Files in DEMO only: `traodoi.py`, `traodoi_bridge.py`, `traodoi_demo_trial.py`, focused test modules. Do not touch replacement helpers/callback sections; coordinator ports the shared fix afterward.

- [x] Turn the r2 audit reproductions into checked-in failing tests: expired/unavailable during GUI/history queue preparation must not invoke runner; late hook input must not bind; inactive join must use supplied writer through EXE wrapper; unavailable/expired errors must choose actual reason before no-GUI advice.
- [x] Use optional admission predicate at the actual queue submission boundary if a GUI-only precheck still leaves preparation gaps; default bridge callers retain behavior. Check binding immediately before its side effect and hook wake before output as appropriate. No new polling loop/thread or trial lock spanning bridge operations.
- [x] Reorder diagnostic selection, retain error code/support information. Preserve preview/no-cursor and original assignment/report behavior.
- [x] Run RED then GREEN focused tests with native constructor guard; give diff and evidence to coordinator, no commit/build/push.

## Task 2 — shared replacement rollback (coordinator)

Files: `traodoi.py`, new `test_work_replacement.py` on official, then equivalent integration/tests on DEMO. No change to `traodoi_review.py` unless a reproducible requirement proves necessary (currently not expected).

- [x] Add regression assertions for pre-existing pending review, exact history bytes and target state across new/reopen close-output and write failures. Negative control: actual close/reopen must still invalidate review.
- [x] Implement project/affected-thread locking and exact rollback of operation-owned writes, using bounded existing lock machinery and recovery offsets. No schema/grant override or broad rewrite framework.
- [x] Verify caller/control/draft behavior; port to DEMO after worker releases its files, preserving late-trial denial semantics and worker fixes. Confirm no cross-branch trial code on official.
- [x] Test replacement success, rollback, no overwrite of concurrent reports and no deadlock due to nested/reordered locks. Review ordinary commands that share thread locks.

## Task 3 — versions, complete checks and independent review

- [x] Bump official version/docs/tests to 1.0.4 only; DEMO stays 0.0.4 with updated release notes. Keep two download channels distinct.
- [x] Review source diff with a fresh reviewer and targeted negative tests. Fix valid findings before completion, do not settle for a passing count alone.
- [x] Run complete official suite in isolated home and complete guarded DEMO suite plus adapter suite. Verify clean diff, exact intended files and owner-runtime/data preservation; commit only reviewed source.

## Task 4 — build and delivery

- [x] Build candidates from clean commits with PYTHONPATH, NUITKA_CACHE_DIR and Zig PATH explicitly set. Preserve source input hashes, prior released bytes and failed-attempt evidence. Never open `scons-debug.py`.
- [x] Verify package hashes/manifests/PE/compiled modules and source binding; run installer fixtures for same-version reinstall, 1.0.3→1.0.4, DEMO→1.0.4 and downgrade rejection. Do not open DEMO native GUI on owner account.
- [x] Update release proof/ledger, push both current private branches, read remote SHA back. Final answer separates source/candidate proof from unrun native trial acceptance and installed owner version.

## Ledger

- Start: both worktrees clean at stated bases; direct root join once returned no actionable metadata. Previously confirmed r2 audit is `.worktrees/demo/.local-test/demo-004-final-independent-r2/FINAL-REVIEW.md`; its probes are evidence, not a green release verdict.
- Task1: 17 regressions RED then GREEN; worker's 184 scoped checks passed. Three long-path fixture failures reproduced at unchanged baseline; final full suites use short isolated TEMP paths without exclusions.
- Task2: original 8 regressions had 5 failures and 1 error before repair; exact history/target rollback, actual-close negative control, real competing process report and two-new-work serialization now pass. Additional exclusive-ownership and rollback-failure recovery tests pass. Reviewer found output UnicodeError lost draft despite successful history rollback; normalized bounded output errors and added encoding/closed-stream regressions (13 shared tests total).
- Official full source suite: 316 tests, zero fail/error/skip, 106.035s. DEMO full guarded suite and independent final reviews in progress; do not interpret source green as installed/native DEMO acceptance.
- Final review caught wake receipt cleanup poisoning when admission is denied and deletion fails. Fixed with existing atomic-write staging: checkpoint after temp flush/fsync before publishing receipt+submit; denial leaves committed receipt and attempted unchanged even if temp cleanup fails. Four subcases RED→GREEN; independent fsync/cleanup probes passed. Final DEMO full suite: 388 guarded +27 mocked adapter =415 PASS, no skip/fail/error; independent focused review 28 PASS and no blockers. Shared independent review 13 PASS per branch, no blockers.
- Clean source builds: official `3527867167abf656729fc8bb55955ce097bb59a3`, DEMO `36c69b43a3961a26923066ce1bfb8ce0c2635e42`. Official setup SHA `0a4c89f190380159b71a4b80a868898630e224f3d1fb90306a40f103acefaf83`; DEMO r3 SHA `838b01f99cf035697a773e2a189ec11746219859d3cff261e69d3311dd27f233`. 36/45 source inputs unchanged, each runtime 953 files verified. Compiled official review acceptance 2 PASS; 10 Setup fixture transitions all matched expected exit codes with protected history/binding/config unchanged.
- Host protection: six runtime/config hashes and seven historical baseline hashes unchanged; production trial file/HKCU absent. Private repo verified; current public tags still v1.0.3/v0.0.3. No installation on owner, native trial GUI, SSH, sleep/reboot/live conversation or public/current promotion performed.
- Delivery: both private branches pushed atomically and remote readback matched official `9f8b4d7` / DEMO `5397458`; subsequent ledger-only completion commits retain the same source inputs and Setup bytes. Candidate receipts identify build source separately from documentation HEAD. Implementation/build/fixture scope complete; next stage is owner-arranged native acceptance on another machine.
