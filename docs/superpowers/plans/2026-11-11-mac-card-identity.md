# Mac native card identity implementation plan

> **For agentic workers:** Use superpowers:executing-plans in the current session. Do not dispatch more agents; the owner asked Codex to take over because Claude is near quota.

**Goal:** Verify the observed Mac start-card input without accepting unrelated SDK prompts.

**Architecture:** Keep the existing exact bootstrap, Desktop source, cwd, SID and freshness verifier. Add one narrow notes-root/source branch to the card envelope matcher; preserve Windows byte contracts.

**Tech Stack:** Python 3.14, unittest, existing native JSONL identity verifier.

## Global Constraints

- Work in the existing `mac/404-local` checkout; no push/merge.
- Product permission comes from the owner's direct takeover/install request, not peer consensus.
- No changes to binding, cursor, permissions or the installed runtime in this task.
- Real sample: `/Users/tam/.traodoi/evidence/405-native-card-probe-20261111/child-native-input.json`.
- This task proves source identity validation only; quota-blocked child has no READY.

### Task 1: Accept only the observed Mac envelope

**Files:** Modify `test_launch_claude_native.py`, `traodoi_launch_native.py`.

**Interfaces:** `verify_claude_desktop_context(project, session, *, bootstrap_text, created_at, deadline, claude_home=None, software_input=None)` keeps its arguments and result. `_claude_card_input(row, content, bootstrap_text)` remains a boolean, never an authority grant.

- [x] Add a test using `promptSource='sdk'`, `turnOrigin='host_synthetic'`, exact fixed background/escaped task tags, and notes rooted at `/Users/fixture/Library/Application Support/Claude/side-session-notes/local_122b16dd-ab70-494a-8057-7f5ffe76ec9a`.
- [x] Run `python3 -B -m unittest test_launch_claude_native.ClaudeNativeLaunchTests.test_mac_start_card_native_envelope_proves_identity`; observed ValueError from the missing Mac envelope support.
- [x] Add a Mac-only branch to `_claude_card_input`, retaining `sdk/sdk` with the existing valid LOCALAPPDATA path for Windows. Match only the current home notes root plus one lowercase local UUID. Keep exact background/task bytes and existing roster parser.
- [x] Add negative cases for foreign home, traversal, extra suffix/newline, changed bootstrap/background, incorrect promptSource/turnOrigin and wrong cwd/SID; retain existing platform and replay guards.
- [x] Run `python3 -B -m unittest test_launch_claude_native test_launch_native test_launch_claude_wait`; 40 tests passed. The first combined command referenced a nonexistent `test_launch_codex_native`; corrected the module name and reran the complete selection.
- [x] Re-run the real stored child input against the actual verifier with its original bootstrap and timestamps. Proof saved at `/Users/tam/.traodoi/evidence/405-native-card-probe-20261111/source-identity-proof.json`; no runtime readiness claimed.
- [x] Commit source, tests and design/check notes. Do not install this partial change on its own.
