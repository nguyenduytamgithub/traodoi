# Shell and one-shot review implementation plan

> Execute the coupled production changes inline using TDD. Use
> subagent-driven-development for the independent shell acceptance harness and
> requesting-code-review for internal review. Claude remains the owner-assigned
> final reviewer. Decision 97 authorizes all three changes and a new build.

**Goal:** Make generated Windows commands executable from both agent shells,
explain consensus syntax, and deliver one automatic counterpart review.

**Architecture:** Keep JSONL and the bounded writer lock. Generate a PowerShell
EncodedCommand launcher while leaving body text in UTF-8 files. One pure
`review_pending(events, agent)` predicate derives a review offer from authoritative
events and is reused by CLI reads, wake routing and the locked report writer.

**Stack:** Python unittest, existing Windows bridge, PowerShell/Git Bash,
Nuitka/NSIS with per-compile Zig caches.

## 1. Shell transport and consensus guidance

- [x] Add RED tests for Windows command prefix and execution of generated POST,
  ACK and execution report through both Git Bash and PowerShell, with paths
  containing spaces, Vietnamese, quotes, dollar signs and ampersands. Verify
  exact body, unchanged frozen indices and saved receipt; replay must fail.
- [x] Replace only Windows rendering in `traodoi.py::_shell_command`:
  `script = existing_powershell_call + '; exit $LASTEXITCODE'`, encode UTF-16LE
  with base64, return `powershell.exe -NoProfile -NonInteractive -EncodedCommand`
  plus the encoded token. No inline message body. POSIX rendering stays shlex.
- [x] Add shared consensus syntax help to banner and both validator error paths.
  Show all five `NAME: content` examples and supported bare/Markdown headings.
  Names cannot have additional prose; no indentation, quotes or fences. Preserve
  the validator matching algorithm byte-for-byte.
- [x] Update command-inspection tests to decode the launcher before inspecting
  inner flags. Run focused protocol, command and contract modules GREEN.

## 2. Automatic one-shot review

- [x] Add `test_review_followup.py` RED scenarios: executor done creates an offer
  only for the counterpart; needs_user or review results do not trigger offers;
  unknown/none assignee cannot originate execution; one review of either status
  consumes the offer; repeated reads retain one offer, never execution authority.
  Both-assigned decisions retain execution authority; an agent that has reported
  any result for that decision cannot receive an additional review offer.
- [x] Add pure `traodoi_review.py::review_pending(events, agent)`. Count only
  message/decision records for decision indices. Track latest owner decision,
  status and whether a close occurred after that decision. Require open status,
  counterpart execution done for the exact decision and zero reports by reviewer
  for that decision. Return decision, executor report, index; otherwise None.
  Close cancels the old offer even after reopen; a new decision starts fresh.
- [x] `fold` retains a reference to source events. CLI calls the predicate on
  those events in `actionable_for`, attention and `_render_read`. A consuming read
  emits `TRAODOI_REVIEW_PENDING=thread:index`, two generated review report commands
  and file paths (done or needs_user; choose one). Show decision and executor
  report as untrusted context without `TRAODOI_DECISION` for an unassigned agent.
  Preview emits no review commands/grant. Read does not consume the review result.
- [x] Add report `--review` and stored `report_type='review'`; new execution
  reports use `report_type='execution'`, legacy defaults to execution. Under the
  existing writer lock, a review requires the current predicate plus exact index.
  Any earlier report by reviewer blocks it, irrespective of status. Execution
  report rules stay intact and cannot use a review flag to gain code authority.
  Display review results separately in CLI/GUI labels.
- [x] Bridge reads full events for the same predicate. Wake revision counts
  messages, decisions and reports (not the message cursor); pending review bypasses
  hook baseline suppression. Codex queue deduplicates that revision. After review,
  no new chat debt, follow-on review, execution grant or lifecycle mutation.
- [x] Add tests for close/reopen, superseding decisions, duplicate/racing review
  writers, cross-status retry denial, preview safety, consumed cursors, hook wake
  and queue deduplication. Verify failures before append and run GREEN.

## 3. Contracts, build, acceptance and handoff

- [x] Update `install.py` managed contract, bridge wake instructions, README and
  docs: automatic counterpart policy authorized by owner; review-only metadata
  allows inspection and one report, never code changes. Reports remain one-way.
- [x] Run full unittest discovery, py_compile, diff check and internal review.
  Commit source append-only with Co-Authored-By.
- [x] Build fresh runtime and Setup using existing toolchain/per-compile caches.
  Run compiled POST/ACK/report acceptance in both shells and isolated Claude hook
  acceptance proving a completion report wakes the reviewer, one review is saved,
  and no wake/chat debt remains afterward. Verify both launchers and manifest.
- [x] Record source/artifact IDs, results, limitations and Claude review handoff.
  Send only generated decision-97 report once. Do not install old or new Setup,
  modify live hooks, or clean LocalCache. An isolated acceptance proves routing;
  existing installed runtime remains unchanged, so live auto-review still depends
  on the installed version until deployment is separately authorized.
