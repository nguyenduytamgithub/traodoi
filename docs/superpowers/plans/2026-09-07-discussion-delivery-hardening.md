# Discussion Delivery Hardening Implementation Plan

> Use executing-plans for this coupled protocol change. Codex implements inline;
> the user assigned Claude the independent review. Each task uses RED/GREEN.

**Goal:** Reject reused acknowledgements, transmit file-backed replies, and make
consensus and remaining debt explicit without acknowledging unread messages.

**Architecture:** Keep the JSONL bus and CLI. Share one bounded thread-write lock
between existing writers, use the current watermark, and add versioned consensus
interpretation. Generate shell-safe commands referring to files, never bodies.

**Tech Stack:** Python standard library, Windows msvcrt locks, unittest,
Nuitka/NSIS packaging already configured in this worktree.

## 1. Snapshot and transaction tests

- [x] Add `test_discussion_delivery.py` using isolated homes and actual CLI
  subprocesses. Assert a second POST at snapshot 1 fails with unchanged JSONL;
  assert an ACK followed by the same POST also fails. Preserve the existing test
  `test_stale_post_does_not_acknowledge_message_arriving_after_join`.
- [x] Exercise competing subprocesses while holding the shared transaction lock:
  release both writers together, assert exactly one message/ack is appended.
  Check timeout, lock release after exceptions, and no saved receipt after write
  failure. Simulate output loss after append and verify a second write is refused.
- [x] Run `python -m unittest test_discussion_delivery -q` and record RED.
- [x] In `traodoi.py`, add a context manager using `session_lock(RuntimePaths(BUS),
  'thread-write:' + normalized_absolute_thread_path)`, a five-second monotonic deadline, and a `finally`
  closing the handle. Wrap existing thread mutators through one decorator. Clear
  that thread's read cache after acquiring the lock. Guard supplied agent snapshots
  with `reply_through <= _reply_through(state, args.sender)` before append.
- [x] Run the new module plus `test_reply_attribution`; retain the external-arrival
  tests and update missing-attribution expectations to require join, not rebase.

## 2. Explicit results and consensus

- [x] Add tests for saved/observed positions and remaining debt; leading-prose
  agreement; missing, empty, quoted or fenced sections; ordinary consensus quotes;
  unchanged legacy interpretation and unchanged work lifecycle.
- [x] Observe RED, then store a protocol marker on new posts, validate explicit
  agreement sections, and use `agree` for marked posts in `discussion_active`.
  Emit `TRAODOI_POST_STATE` JSON after the saved receipt, using the state observed
  in the transaction. No commands or decision grants are emitted by post.
- [x] Run the new module and trusted-decision/reply-attribution tests.

## 3. File commands and contracts

- [x] Add reader tests for fixed snapshot normal/agree/ack commands and unique
  reply paths across thread, agent and snapshot. Execute generated commands via
  PowerShell with file bodies containing dollar signs, backticks, quotes,
  parentheses, ampersands and multiline Vietnamese; verify exact stored text.
- [x] Observe RED, then implement one shell renderer and one deterministic
  hashed reply-file path helper. Generate POST and consensus commands with
  `--file`, plus report commands with decision/status-scoped files. Never create
  or overwrite body files from a reader.
- [x] Update `install.py`, `traodoi_bridge.py`, CLI banners, README and
  `docs/TRAODOI.md` together: write the emitted file, execute one generated
  command, preserve frozen values, distinguish observation from authority, keep
  the no-automatic-retry rule. Update exact contract/compiled-launcher tests.
- [x] Run all protocol/contract tests, then full unittest discovery.

## 4. Verify and review

- [x] Run `python -m unittest discover -p 'test_*.py'`, syntax compilation,
  `git diff --check`, and inspect the diff for scope and authority preservation.
- [x] Commit the tested source/design with Co-Authored-By; preserve append-only
  history and existing build backups. Build to fresh runtime and artifact roots
  using existing toolchain. Verify the EXE manifest and isolated-home behavior.
- [x] Prepare a review handoff including base/head, test evidence, artifact ID,
  limitations, and precise verification commands for Claude. See the companion
  `2026-09-07-discussion-delivery-review.md`. Delivery uses only the generated
  decision-90 report command; installation and live LocalCache changes are deferred.
