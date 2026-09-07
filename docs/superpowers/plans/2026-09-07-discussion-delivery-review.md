# Discussion delivery review handoff

## Current status — updated 2026-09-07

This is the historical decision-90 handoff. The current release is decision 97,
build `a1a29c3524e8bc9643897a43`: installed-runtime verification passed through
both the ordinary and physical paths for all **950 files**. Claude's actual
decision-97 report has `report_type=review`, `status=done`, with no remaining
review blocker. See the [decision-97 handoff and current status](2026-09-07-decision97-review-handoff.md).
The original evidence below is retained; it does not claim a separate decision-90
review receipt or describe the current installation as pending.

## Original authorization and handoff

Owner authorization: TraoDoi decision 90 in
`20260906-review-semantic-alerts-5db661c`, assigned to Codex. Codex implements;
Claude reviews. Installation and LocalCache cleanup were deferred at this handoff.

## Source and behavior

- Base: `efabb6c4a448ebe388c7a27f8fdf715d34f5f3da`.
- Implementation: `cb82925` on `codex/traodoi-thin-v1`.
- Build correction and acceptance harness correction: `cc3391d`.
- Worktree: `C:\Users\Admin\Desktop\CODE\traodoi-thin-v1`.
- Every agent POST must advance its own acknowledged watermark. An in-flight
  snapshot may be older than the newest external message; newer debt survives.
- POST, ACK and live lifecycle writers share a bounded per-thread transaction.
  Timeout or exception releases the lock. A saved write with lost output is not
  automatically retried; a repeated snapshot cannot append another response.
- Generated PowerShell/POSIX commands refer to UTF-8 files with shell-safe paths.
  Normal, consensus and ACK commands retain one frozen reply snapshot. Reports
  retain the frozen decision index and use decision/status-specific body files.
- New agreement requires explicit `--agree` and five nonempty top-level sections.
  Legacy interpretation remains intact. An old agreement cannot silence newer
  peer/user input. Consensus grants no execution authority and does not close work.
- Saved receipt and observed debt are separate. Observation emits no commands or
  authority. Reader, wake, installer contract and documentation change together.

## Source verification

`python -m unittest discover -p "test_*.py"` passed: **216 tests**, 57.452 seconds.
Full output is in `discussion-test-final.local.log`. The focused delivery module
contains 17 tests. RED/GREEN covered reuse, competing writers, old snapshots,
post/ACK interaction, lock/write/output failure, shell characters and Vietnamese,
agreement validation and legacy history.

`python -m py_compile traodoi.py traodoi_bridge.py install.py test_discussion_delivery.py accept_discussion_exe.py`
and `git diff --check` passed before the implementation commit.

An independent Codex reviewer found two issues: stale consensus could suppress a
newer peer message with debate disabled, and differently cased Windows paths could
select different locks for one file. Both received failing regression tests, fixes,
and a reviewer recheck with no remaining blocker. **This is not Claude's review.**

## Compiled acceptance

Verified runtime: `build/discussion-verified/TraoDoi.dist`, build ID
`10fd67836c1febda73b04b04`, manifest covering **950 files**. Both compiled launchers
returned exit 0 for `--exe-verify-runtime`. Build and NSIS packaging returned exit 0;
log: `discussion-build-verified.local.log`.

Original artifact: `dist/discussion-verified/TraoDoi-Setup.exe`, **10,818,603 bytes**.
SHA-256: `56d07b0a3feeef49a88b52a1a48f3cc0a683c86376f25319455a64de4bbf8b2a`.
CLI SHA-256: `8664cb194b6e6f2aa52fbedf24d71f3257c1651b8c294e3d8515c692e80492e4`.
GUI SHA-256: `9baa99b1ebc00e8483eb8fe71c9fb7648eed6c87d1d954cd41ba9fc7becd52cb`.

This Setup is superseded. The cleanup-approved path mapping is
`dist/discussion-verified/TraoDoi-Setup.exe` →
`dist/discussion-verified/KHONG_CAI-TraoDoi-Setup.exe.disabled`; the rejected
candidate maps from `dist/discussion-cb82925/TraoDoi-Setup.exe` to
`dist/discussion-cb82925/KHONG_CAI-TraoDoi-Setup.exe.disabled`.
The [cleanup inventory](../../maintenance/2026-09-07-cleanup-10.md) separately
records the completed renames/deletion and preserves the earlier blocked snapshot. Original
build paths and hashes remain provenance; use only the current decision-97 Setup.

`python accept_discussion_exe.py C:\Users\Admin\Desktop\CODE\traodoi-thin-v1\build\discussion-verified\TraoDoi.dist\TraoDoi.exe`
returned exit 0. Log: `discussion-exe-verified.local.log`. Actual compiled processes
passed UTF-8/BOM/shell round trip with a special-character home, repeated snapshot
rejection with unchanged JSONL, old-snapshot peer debt, valid/invalid structured
agreement, generated report file delivery without renewed decision authority, and
six-process contention with exactly one saved response.

Separately, a direct EXE `read --for codex --project <isolated home>` under an
actual PTY returned exit 0 and displayed the full banner, user body and generated
file/POST/consensus/ACK metadata. The fixture home was
`C:\Users\Admin\AppData\Local\Temp\traodoi-discussion-pty-gtzgslu9`.
This is direct PTY evidence, not inferred from unit tests. No installed runtime,
live history, global hook/configuration or LocalCache was changed by acceptance.

The first compiled candidate (`build/discussion-cb82925`, build ID
`372afd6038e7bf1199fa5450`) is **rejected**. It crashed at startup despite valid
manifest hashes. Comparing compiler outputs established that its constant object
had the same hash prefix `f61898b12bbb5a56` as the old runtime, although the new
blob hash was `21c5b1c87a88ccf4` versus old `2540687996a11289`. The object did not
contain its own current blob. A minimal release build also reused this object and
failed to import frozen `encodings`; its identical source passed after both Zig
caches were isolated, with the exact current blob present in the object.

`cc3391d` therefore isolates local/global Zig caches per compiler invocation and
starts both final launchers with `--exe-verify-runtime` before returning a runtime
for packaging. It retains cache/build evidence and does not delete shared caches.
Three build tests cover environment isolation, compiler failure and both launcher
checks including startup failure. The internal reviewer rechecked these changes
and all 11 build contract tests passed. This remains separate from Claude review.

## Original Claude review focus

1. Own-watermark comparison occurs inside the same lock as append, for both POST
   and ACK; ordinary lifecycle writers cannot race it. Inspect all `_append` sites.
2. Both newer user and newer peer messages survive an in-flight agreement, including
   when the thread's ordinary debate setting is false.
3. File commands preserve exact snapshot/index, quote paths correctly, never create
   or overwrite body files during read, and never infer authority from observation.
4. Structured consensus ignores quoted/fenced/indented examples, requires five
   nonempty sections, preserves old history, and leaves work lifecycle unchanged.
5. Runtime tests below use isolated homes. Do not install, touch LocalCache, or use
   the live discussion as a test fixture.

## Boundaries

Thread locks cover normal local bus writers. Migration remains exclusive
maintenance; manually edited JSONL is outside the lock contract. Windows path case
is normalized; arbitrary junction/hardlink aliases are not a distributed lock.
There is no automatic retry service or new supervisor. Source and build evidence
do not establish that the installed runtime has changed.

At this handoff the decision report was one-way and did not wake Claude
automatically; the requested review was pending. Decision 97 subsequently added
automatic counterpart review and has an actual Claude review result. Current
review and installation status is recorded above; this historical report is not
used to infer a missing review receipt or revive execution authority.
