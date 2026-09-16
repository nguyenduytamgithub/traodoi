# First-work connection 1.0.5 / DEMO 0.0.5 — implementation plan

> Use Superpowers systematic-debugging, writing-plans, TDD, independent review and verification-before-completion. User explicitly approved implementation, pushing both channels and installing/opening official 1.0.5 on this machine; do not ask for design or installation approval again. Reuse the clean official branch and linked DEMO worktree, separate from installed runtime.

**Goal:** With a live project window, greeting Claude/Codex before or after sending the first app message must connect the same exact project/session and deliver the first message.

**Architecture:** Retain the existing per-project binding and heartbeat files. Remember direct interactive sessions even when the live app has no selected work. Distinguish an owned empty channel from an absent/stale/different-session app for the existing Claude listener; wait for the first channel without a new service, thread, dependency or framework. Ordinary read/join stays silent until a real channel exists.

**Tech stack:** Python standard library/Tk, existing Nuitka/Zig/NSIS build and private source/public installer channels.

## Scope and design review

- Official checkout: `codex/traodoi-thin-v1`, base `bc410a1`; DEMO `.worktrees/demo`, `codex/traodoi-demo`, base `88acb49`. Versions become exactly 1.0.5 / 0.0.5; retain earlier shared replacement/review fixes.
- Evidence: `.local-test/remote-console-20260916/DIAGNOSIS.md` and reproduction against official 1.0.3 plus DEMO 0.0.4. App/session projects match; greetings preceded first work. Both session bindings remained null.
- Chosen approach: persist exact session before first work and extend existing wait state. Rejected: force a user order, fabricate an empty conversation, scan/claim arbitrary open sessions, or add another daemon.
- No message delivery or execution grant while GUI is closed/stale; no cross-project binding, no takeover by stale/scheduled Claude hooks. Only direct prompt / explicit join --bind may bind. SessionStart/Stop stay read-only for ownership.
- Handle empty-channel to first-channel and channel to empty to next-channel transitions, reset per-channel wake baseline, preserve listener exclusion/timeout and release locks.
- DEMO must still deny binding/listening/waking at final trial checkpoint; version-specific trial ledger retains older entries and starts the new edition normally. Never instantiate default native WindowsTrialIO in owner tests or reset production trial data.
- Source stays private. Publish only installers/checksums/customer metadata to separate existing download repositories. Preserve published historical bytes; latest points to the matching new channel only.
- Owner upgrade: capture runtime/config/history and project windows, retain rollback Setup/runtime, close only verified TraoDoi GUI, install official 1.0.5 and reopen prior project windows. No Telegram bot change or remote machine upgrade in this task.
- Design self-review: no schema migration, lifecycle permissions remain bounded, no change to Unicode/review/48h policy. Native remote agent conversation and long-duration trial acceptance remain separate evidence from automated fixture tests.

## Task 1 — shared connection regression and implementation

- [x] Add `test_initial_connection.py` using isolated state, real hook/join/wait/queue paths and injected external queue runner. Cover greeting-before-work and work-before-greeting for both agents; no cursor/wake before work; first message queued/read once; channel gaps; stale/missing app; wrong project/session; duplicate listeners; scheduled hooks; final DEMO denial.
- [x] Run new regressions RED on unchanged code and record actual failures.
- [x] In `traodoi_bridge.py`, allow live empty-channel binding; add an ownership-preserving channel lookup with `None` vs empty distinction; keep `active_channel` contract unchanged. Reuse this in the waiter.
- [x] In `traodoi.py`, let exact-owner async Claude hooks arm before first work; keep short SessionStart immediate and scheduled sessions excluded. Preserve DEMO admission guards.
- [x] Port the same change/tests to DEMO without copying official code over trial gates. Run targeted suites GREEN and review diff.

## Task 2 — version, instructions and verification

- [x] Update `traodoi_version.py`, version assertions, in-app/release instructions to 1.0.5 / 0.0.5 and explain either greeting/message order.
- [x] Run complete official suite and guarded DEMO suite + mocked adapter suite in short isolated TEMP homes. No production trial IO.
- [x] Independent review of shared lifecycle, first-message delivery, scheduled/stale ownership, timeout/exclusion and DEMO final denial. Address valid findings and rerun affected checks.
- [x] Commit only intended files on each current branch; capture source hashes.

## Task 3 — build, publish and install

- [x] Build clean candidate versions with existing toolchain/environment. Audit manifests/hash/PE identity, source binding, no source/private data in packages; do not open scons-debug.py.
- [x] Exercise compiled startup-order hook/join flows with fixture homes; official installer upgrade/reinstall and DEMO version upgrade fixtures preserve data. No native DEMO GUI on owner account.
- [x] Push both source branches and read back exact remote heads. Publish immutable versioned releases in the two installer repositories; download assets unauthenticated and compare SHA256, update latest/current channel pointers only after validation.
- [x] Back up owner state/runtime; install official 1.0.5 and reopen prior project windows. Verify installed manifest/hash, running GUI command/project, history/config preservation and no trial activation.
- [x] Record release receipts and final delivery ledger. Clearly separate real installed/runtime evidence from fixtures and unrun remote/48h acceptance.

## Ledger

- Start: both worktrees clean. Direct turn join returned no actionable metadata. Existing source suites previously passed; new reproduction is confirmed on both versions.

- Source complete: 14 shared tests per branch; official 330 PASS, DEMO 404 guarded +27 adapter PASS. Old EXE rewrite mock fixture replaced by real temporary state after it exposed the obsolete lookup mock. Independent review 6/8 PASS, no blockers; default native trial constructor never called.
- Compiled harness against installed 1.0.3 reproduced missing initial binding in a disposable home. Only source-level checks are green until new EXEs are built.

- Delivery complete: official build `57063c7986188a62290a4e87`, DEMO build `6f8ba503aa1a21e28e8d0c37`; 4/4 official compiled cases, 10/10 final installer scenarios, both package audits PASS. DEMO docs-only repack retained identical compiled binaries and repeated final Setup acceptance.
- Both private implementation heads pushed/read back. Separate public releases v1.0.5 / v0.0.5 are latest; three customer assets per release and 12 total anonymous asset downloads verified. Local current/versions match release Setup SHA-256.
- Owner upgraded with verified rollback: official GUI v1.0.5 running, previous project/work restored, 8 history files and 4 config/binding files preserved. No production trial change, Telegram action, remote upgrade or live external-agent trial claimed. Final documentation commit follows without changing build inputs.
