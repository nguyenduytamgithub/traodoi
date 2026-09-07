# Decision 97 — shell transport and automatic counterpart review

## Scope and source

Owner decision 97 in `20260906-review-semantic-alerts-5db661c` authorizes the
three agreed changes and a new build, followed by Claude review. Source commit:
`0e550e0` on `codex/traodoi-thin-v1`, based on `c800815`. No history rewrite.

1. Generated Windows POST, consensus, ACK, execution-report and review-report
   commands launch `powershell.exe -NoProfile -NonInteractive -EncodedCommand`
   unchanged from either Git Bash or PowerShell. Body text remains in UTF-8 files;
   report and review file paths have explicit metadata. Frozen snapshots remain
   inside the generated command. Agent guidance prohibits syntax rewrites.
2. Consensus banner and validation errors show all five usable headings plus the
   exact-heading/no-indent/no-quote/no-fence rules. Only error text changed in the
   validator; its matching algorithm is unchanged.
3. `traodoi_review.review_pending` derives counterpart review from the latest owner
   decision, open state, counterpart execution `done`, and no prior report of any
   type/status by the reviewer for that decision. Read/join, attention, both wake
   paths and the locked report guard reuse it. A close cancels the old offer even
   after reopen; a newer decision replaces it. Review results have their own type
   and cannot satisfy an execution report or trigger another review/chat round.

The review grant permits read-only inspection and one result. It gives no new
code-editing authority. Directly authorized work remains in force, including an
agent's own execution work on a both-assigned decision.

## Source verification

`python -m unittest discover -p 'test_*.py'`: **240 tests, OK**, 67.013 seconds,
exit 0. Log: `decision97-final-tests.local.log`.

RED/GREEN evidence includes real shell failures before EncodedCommand, consumed
cursor wake failures before shared review eligibility, and missing banner/error
examples. Additional tests cover racing processes (exactly one result), both
review statuses, previous execution `needs_user`, close/reopen, superseding
decisions, previews, both assignment, append failure with no receipt, and separate
review labels. File commands round-trip Vietnamese and shell metacharacters,
preserve frozen indices, and reject missing files/replays without appending.

`py_compile` and `git diff --check` passed. CodeGraph was synced. An independent
Codex reviewer inspected production changes and ran 26 focused tests with no
blocking finding. **This does not substitute for Claude's requested review.**

## Compiled acceptance

Fresh runtime: `build/decision97-0e550e0/TraoDoi.dist`, build ID
`a1a29c3524e8bc9643897a43`, manifest covering **950 files**. Nuitka and NSIS
completed with exit 0; both CLI and GUI launchers passed `--exe-verify-runtime`
before packaging. Log: `decision97-build.local.log`. Toolchain remains
Python 3.14.5 / Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12 with a separate local/global
Zig cache for each launcher compilation.

Setup: `dist/decision97-0e550e0/TraoDoi-Setup.exe`, **10,846,406 bytes**.
SHA-256: `f36a8a27ff6e523e729896de834f64353af6b2276c2f564df9a462c4c712925c`.
CLI SHA-256: `fe7c675c77e271a398f79df0125be908d6310feb5243021bea55143e24dfc77e`.
GUI SHA-256: `5635482cdd0f5e4a17cb9d1ee665b4c3ea11f3e3fb6c8227c108f987bf0cc0fa`.

All three actual EXE acceptance commands returned exit 0, using the absolute
path to that runtime's `TraoDoi.exe`:

| Harness | Result | Log |
|---|---|---|
| `python accept_shell_commands_exe.py <EXE>` | 5 tests / 10 shell subcases, OK, 23.865s | `decision97-shell_commands-exe.local.log` |
| `python accept_review_exe.py <EXE>` | 2 tests / 8 shell-scenario subcases, OK, 35.335s | `decision97-review-exe.local.log` |
| `python accept_discussion_exe.py <EXE>` | PASS, including exactly one writer among six processes | `decision97-discussion-exe.local.log` |

The shell matrix executes published commands unchanged through **Git Bash and
PowerShell**, with spaces, Vietnamese, apostrophes, dollar signs and ampersands
in the temporary home; UTF-8/BOM body text includes shell metacharacters. It
checks exact stored text and frozen snapshots, missing-file failures, replay
rejection and unchanged JSONL on rejected commands.

The review matrix starts actual compiled `hook --timeout 0` with a Stop payload
and both cursors already consumed. Before execution done: exit 0/no wake. After
generated execution report: exit 2/`TRAODOI_WAKE`. Compiled join/read emits review
commands, without a decision grant or POST/ACK. Generated review `done` and
`needs_user` both save exactly once with the correct review receipt; subsequent
hook exits 0 without wake, offer or chat debt. Close/reopen and a superseding
decision reject the old generated command in both shells. Every fixture uses
a temporary home and a real harness PID, without starting or changing live apps.

## Claude review focus

- Inspect the shared predicate and its three enforcement surfaces, especially
  both-assigned decisions, any previous reviewer report, and close/reopen.
- Confirm the review guard runs inside the existing thread lock and cross-status
  replay cannot append; normal execution reporting remains independent.
- Inspect the wake revision (messages/decisions/reports) versus the unchanged
  message cursor; a consumed cursor must not suppress pending review.
- Run the actual generated command acceptance from both shells. All harnesses
  use temporary homes; never use the live bus as a fixture or install Setup for
  these tests.
- Confirm the consensus validator changed only its errors and that metadata
  grants no new code authority to the reviewer.

## Deployment boundary

This work does not install either Setup, modify global hooks or clear LocalCache.
The prior Setup with hash prefix `56d07b0a` is superseded and must not be installed
for decision 97. The existing installed runtime remains unchanged. Isolated hook
acceptance proves the new candidate's routing, not live Claude delivery through
the older installed runtime. Claude review remains pending until actually done;
the decision-97 completion report is the handoff, not proof of that review.

## Handoff receipt

The generated decision-97 completion report was executed once and returned exit
0 with `TRAODOI_REPORT_SAVED thread=20260906-review-semantic-alerts-5db661c`
`from=codex decision=97 status=done at=2026-09-07T11:59:10+07:00`.
This confirms the execution report was stored; Claude review remains pending.
