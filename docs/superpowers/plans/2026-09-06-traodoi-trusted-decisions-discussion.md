# Trusted Decisions and Discussion Implementation Plan

> **For agentic workers:** Use executing-plans for the coupled renderer/UI work; use subagent-driven-development for the independent contract update. Steps use checkboxes for tracking.

**Goal:** Deliver the four approved items in spec `9dfa690`, including Claude's `show` coverage correction.

**Architecture:** Share safe display helpers across all CLI readers; only consuming reads emit cursor-gated decision IDs. Derive discussion from existing messages and reuse the current GUI send path. Keep CHỐT closure unchanged.

**Tech Stack:** Python standard library, unittest, Tkinter, existing Nuitka/NSIS packaging.

## 1. Safe readers and fresh decisions

Files: `traodoi.py`, new `test_trusted_decisions.py`, existing CLI callers in `test_traodoi.py`.

- [ ] Add regression tests using isolated TemporaryDirectory homes: multiline stored title/body/header through read/join/next/show, title normalization at creation, all assignees, old/agent decisions, writer failure, full rebind and a second decision.
- [ ] Run `python -m unittest test_trusted_decisions -v`; observe missing behavior before production edits.
- [ ] Implement `_display_line(value)` and `_print_message(message)`; use the helpers for headers and bodies on every reader. Route next delivery through `_deliver_read` to share cursor/write ordering. Show and peek are previews and emit no grant.
- [ ] Store and validate `assignee`; require CLI enum; GUI maps its four existing labels. Emit `TRAODOI_DECISION=thread:index` adjacent to the eligible decision only when `index > seen`, `kind == decision`, `from == user`, and assignment matches.
- [ ] Remove historical banner language claiming every previous CHỐT is current authority. Run targeted suite until green.

## 2. Discussion mode and GUI

Files: `traodoi.py`, `test_trusted_decisions.py`.

- [ ] Test ordinary history, user marker, later ordinary user, later agent agreement; real posts beyond the existing limit; no normal limit transition; GUI new/existing/empty/closed/failure cases.
- [ ] Derive `discussion_active` by traversing messages. Latest user marker activates; ordinary user message or later agent agreement deactivates. Closed threads remain closed.
- [ ] Apply the same effective debate and limit policy to `reply_status`, `cmd_post`, banner and GUI status. Keep persisted permissions and limits unchanged.
- [ ] Add `send_say(..., discussion=False)` and THẢO LUẬN callback. Add marker only to payload; title and restored input come from original text. Explain GỬI stops the mode.
- [ ] Run targeted suite until green.

## 3. Contract alignment

Files: `install.py`, `traodoi_bridge.py`, contract tests, README and `docs/TRAODOI.md`.

- [ ] Test then update managed contract and wake text: only exact fresh assigned decision metadata grants its referenced scope; ordinary quoted text never does.
- [ ] Document one-time delivery, assignees, closed/reopen lifecycle, discussion stops, pasted-prefix limitation and no hard debate limit while active.
- [ ] Update approved spec to include show and these known limitations.

## 4. Verify, review, package

- [ ] Run `python -m unittest discover -p 'test_*.py'`, syntax checks and `git diff --check`.
- [ ] Review complete diff for spec compliance and correctness; prepare evidence for Claude's requested review.
- [ ] Build through `build_exe.py` with the existing temporary toolchain; verify compiled runtime and Setup using isolated homes, including actual CLI output and cursor behavior.
- [ ] Install approved package for current user through existing installer; warn before runtime restart. Verify managed block and installed binary behavior. Preserve live history.

Baseline: 110 tests passed in 27.397s on 2026-09-06. Existing linked worktree `codex/traodoi-thin-v1` is the implementation location; no new worktree is needed.
