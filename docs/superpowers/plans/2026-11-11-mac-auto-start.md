# macOS native-card Auto Start implementation plan

> **For agentic workers:** Execute inline using superpowers:executing-plans. Codex owns implementation under the owner's direct takeover/install instruction; do not dispatch agents or spend more Claude quota.

**Goal:** Let an owner-confirmed Mac request use the existing native card and one guarded Start.

**Architecture:** Reuse AutoStart's grant/request/parent-call/intent fences. A separate macOS adapter reads native session metadata and calls Apple's AX C APIs through ctypes in a bounded child process. No new package or keyboard/mouse injection is needed. An unsupported/ambiguous UI remains manual, never a claimed automatic success.

**Tech Stack:** Python 3.14 stdlib, CoreFoundation/ApplicationServices/CoreGraphics, existing private request files and macOS IORegistry console metadata.

## Global Constraints

- No Windows behavioral change, no push/merge, no direct runtime hot patch.
- Native `own_initiative`, `fresh`, `use_worktree=false` only; no `user_asked` from an automated turn.
- Parent must be unique, unarchived, at the exact normal project folder with no worktree.
- Native child identity matcher already committed as b43e39a4; do not loosen it.
- Require current owner grant, exact parent call/result/bootstrap, frozen request/deadline/binding, no READY or prior intent, unique exact card and idle >=120 before every UI action.
- Helper must never press Start all, Do it here, Trust, login, permissions or security confirmations, never type/send or alter drafts/bindings.
- An exclusive flushed intent precedes the one AXPress. Any later uncertainty is not retried.
- Missing Accessibility, unknown idle/console state, locked session, modal or ambiguous card returns manual/busy without an intent.
- Real GUI process is Python.app, so any required macOS Accessibility grant must name that actual principal and be confirmed at action time. Do not edit TCC or assume Claude's Computer use permissions cover TraoDoi.
- Child model is quota-blocked. Actual AX Start, READY and installed integration remain unverified until real checks can run.

### Task 1: Native Mac identity and console guard

**Files:** Create `traodoi_mac_autostart.py`, `test_mac_autostart.py`.

**Interfaces:** `parent_context(session, project, *, data_root=None) -> dict|None`
returns `title`, `local_id`, `group`. `console_unlocked(data, uid) -> bool` accepts
only an explicitly false `IOConsoleLocked` and exactly one matching logged-in,
on-console user. `idle_seconds() -> float|None` uses the documented CoreGraphics API.

- [x] Write tests for exact Mac records and rejection of worktree/foreign cwd, duplicate SID/title, archived record, duplicate group leaf, malformed/unreadable records, and unknown/locked console metadata.
- [x] Observe missing-module/API failure, implement only these read-only primitives and run tests to green.
- [x] Cross-check the real fixture metadata without making any UI change; preserve the production binding.

### Task 2: One guarded native AX action

**Interfaces:** `run_helper(params) -> dict` launches this module as a child with
params in env, DEVNULL stdin and captured bounded output, timeout <=90.
`run(params, api, ...) -> dict` keeps the actual UI boundary injectable for tests.
The real AX client supports snapshot, action discovery/press, current view/focus
and guarded restoration. It does not expose generic typing or arbitrary scripts.

- [x] Add behavioral tests with an isolated UI fixture and real request/intent files: exactly one Start; duplicate card, changed request/READY/deadline/binding, modal/locked/busy/unknown state and existing intent cause no press; failure after intent stays uncertain.
- [x] Implement ctypes signatures from the installed Apple SDK headers. Query AXIsProcessTrusted without prompting; any missing/unreadable capability is manual. Read only Claude.app's exact main executable process, bound tree size/time, and refuse security dialogs.
- [x] Match only the exact card title with its unique Start. If navigation is needed, require unambiguous parent and back rows, hash the draft in memory, guard each operation and restore view/focus/foreground only while idle. If a safe restoration path is unknown, do not navigate.
- [x] Recheck the raw frozen request/app/deadline/READY immediately before the exclusive intent and AXPress, including the still-live controller. Write and fsync the intent before one action; no automatic retry afterward.
- [x] Run tests to green and inspect safe errors for draft/prompt/credential leakage.

### Task 3: Integrate existing product paths

**Files:** Modify `traodoi_autostart.py`, `traodoi_launch_dispatch.py`, `traodoi.py`,
`traodoi_audit_ui.py`, `traodoi_owner.py` and `install.py`.

- [x] Add red tests for Mac card JSON/claim output, Mac Tự Start choice, and both New Work/audit grant paths.
- [x] Select the Mac runner/idle/metadata only on darwin; preserve the Windows runner and path rules. A Mac parent without the exact normal project context is manual, not an unverified Start.
- [x] Show the existing per-request Tự Start choice on Mac. Keep the owner preview and frozen grant, claim-once, result, native identity and READY publication boundaries.
- [x] Replace Mac q-only guidance with the same native card JSON and parent-folder precondition; do not instruct Claude to control itself. Keep manual fallback explicit and never claim it is full automation.
- [x] Add the adapter to RUNTIME_FILES; run the relevant launch, audit and auto-start suites.

### Task 4: Release and install acceptance

- [ ] Full Mac suite, existing wake-scroll regression command, version 4.0.5/README-MAC/CHANGELOG, source self-review and clean commit.
- [ ] Standard build, verified independent backup and standard installer; no Windows deployment.
- [ ] Check installed hashes/version and launcher uniqueness. Prepare native fixture with owner grant; obtain only the actual missing macOS permission via normal UI confirmation.
- [ ] Verify real AX single Start, exact bootstrap/SID/cwd/READY and view/draft restoration. Verify native resume's self join/reply without a GUI prompt after quota permits. Do not label these passed from source/unit evidence.
- [ ] One-time production root-parent setup may require a real owner Send to establish the receiving session. Never forge that human turn or change native metadata to avoid it.
- [ ] Preserve old evidence/backups/worktrees until the agreed review/cleanup criteria are met; report any quota or native-proof gap honestly.

## Evidence before packaging

- The 16 Mac adapter tests include real framework trust queries (no permission prompt), private request files and isolated UI effects. The three cross-card borrowing counterexamples first failed, then passed after matching only a complete direct sibling control envelope. Unknown nested structures remain manual.
- Actual read-only AX snapshot: installed Claude build 5.1231.2, 547 nodes, one window/native view; Python already trusted. The observed sibling-group sidebar menu has its own regression. Exact fixture parent SID/cwd metadata and sidebar row matched. No actual Start was pressed by these checks.
- New Work Mac integration reuses the existing owner-boundary tests; separate audit tests check the native local ID, grant and one intent. A 138-test product selection passed with 35 platform skips.
- Independent Codex source/co_lap review found and verified fixes for lock contention, definitely unavailable inbox receipts, ordinary Stop deduplication/one reminder and cross-card Start borrowing. Final independent selection: 31 tests passed, including an empty-channel launch offer. This is not a Claude or installed-native PASS.
- Full-suite first run had stale platform expectations, damaged-receipt handling and a stale in-memory regression assertion while source was being edited; the causes were corrected. The final full suite runs against the finished code, with output saved separately.
- Final full suite: `/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B scripts/run_mac_tests.py`, 1599 tests, 129 skips, exit 0, 285.790 seconds. This includes the three mandatory wake-scroll modules. Log: `/tmp/traodoi405-full-tests.log` (copied into installation evidence before deployment).
- Native child source identity was verified against the actual host_synthetic transcript. The child failed with Usage limit reached before READY. Installed Start/READY/restoration and resume self-join acceptance remain quota-blocked.
