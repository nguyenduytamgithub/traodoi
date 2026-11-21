# Fast installers implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:executing-plans inline. Codex implements; the existing Claude MAIN session reviews independently. Do not create subagents.

**Goal:** Deliver the agreed Windows x64 and Mac Apple Silicon installers through native installation and private Release, preserving the delivered wake hotfix.

**Architecture:** Keep the Windows NSIS/standalone entrypoint and add a scoped install transaction and view lifecycle. Package the same Python/Tk application with Nuitka on Mac; all subprocess entrypoints become native bundle commands. Build and install evidence is tied to exact clean commits and signed bytes, with Claude review before release.

**Tech Stack:** Standard-library Python, CPython3.14, Nuitka4.2.1, NSIS, existing Tk/TkDND and native OS APIs. No new runtime framework.

## Global constraints

- Source baseline459a56766a54133bd3bee7d40926e16a530a80f5, containingdc8db65fdc0eaf3ffc7a1f78cdc009f942605ce2. Existing isolated worktree, new branchcodex/fast-installers-20261117; do not change the delivered hotfix branch.
- Exact agreed SPEC: docs/superpowers/specs/2026-11-17-fast-installers.md. Original SHA256834d72c26e39e210c3e5c2771b08e63afc59f9b1259fd5e8cf656b2d0bdbb0b4 (17560bytes). Claude agreement2026-11-17T19:58:54+07:00. Owner directly authorized implementation; no additional CHOT required.
- Windows10/11x64; MacM1+. Windows MAIN stays untouched. Native targets PHU1 DESKTOP-TJU00GG and existing MacBook.
- Graceful close only. View+Telegram drain75s before promote; never terminate workers/hooks/listeners, delete locks or rewrite offsets.
- Install confirmation→new view heartbeat≤120s; subsequent launch≤10s. Record OS consent/download/build/login separately; targets are not current results.
- No Python/compiler/dependency download on recipient; no identity/session/token/history copied. Preserve binding/cursors, measure before probes.
- Stable Mac bundle identity/signing key; no key export, root trust, Gatekeeper/TCC bypass or paid DeveloperID setup.
- Build1 listeners must survive build2. Stage whole bundles and rename; preserve any retired bundle still used.
- Keep changes proportional. Tests exercise actual transaction/file effects and native boundaries; do not test source spelling.
- Durable evidence directory: C:\Users\Admin\.traodoi\investigations\20261117-fast-installer-spec-codex. No production fault injection.
- Staged publication per SPEC9: Windows4.0.10 first if ready; eventual joint4.0.11, otherwise one joint4.0.10. Recheck unused tags. Review exact artifact before publish.

## Ledger

- [x] Shared SPEC agreed with Claude; source baseline96testsPASS/8skip using3.13.
- [x] Existing Windows build interpreter verified: D:\TraoDoi-Build-20260911\tools\py314\Scripts\python.exe,3.14.5,Nuitka4.2.1.
- [x] Task1 Windows rollback transaction. Four new red regressions, then33transactiontestsPASS and78module testsPASS on CPython3.14.5. Native installation remains untested.
- [x] Task2 scoped view lifecycle and Windows native adapter. Latest55focusedtestsPASS, including the actual Tk WM_CLOSE fixture. Read-only MAIN4.0.9 recognition finds exactly the view and excludes its same-image Telegram worker. Clean-candidate full suite and Claude review remain Task3.
- [ ] Task3 Windows candidate, full suite, build and Claude source/artifact review.
- [ ] Task4 PHU1 native upgrade, isolated fresh install, performance and review.
- [ ] Task5 Mac native commands, self-contained package and install transaction.
- [ ] Task6 Mac native migration, two-build upgrade and permission proof.
- [ ] Task7 exact release(s), Git, checksums and final independent review.

### Windows review correction checkpoint

Claude independently reviewed clean99c45be and ran220focusedtestsPASS/13skip in a separate archive. F1 reproduced: reading a closed work item before upgrade caused the reopened default Open selection to time out and roll back incorrectly. Added actual JSONL regressions; the two positive cases failed first. Accept only the captured selection or the exact existing default Open selection for that project (including empty when none), log the change, and never write bindings/cursors. Reject foreign-project and unrelated-closed selections. F2's20s reopen bound will be assessed from PHU1 cold native timing; F3's inaccessible other-account process is a documented fail-closed limit.

The99c45be full suite was deliberately stopped after848.7s to repair F1; it is NOT a PASS. Windows candidate now has version4.0.10. Build/full validation will use its frozen clean checkout so independent Mac implementation can continue without changing those tested bytes. Mac Tk feasibility compiled in75.69s; adding the omitted vendor dylib without changing its hash and signing the outer probe again passed deep/strict verification and native Tk9.0.3/TkDND2.10.3. No product installation has occurred.

After F1 correction:126testsPASS in22.722s (test_install_session, test_traodoi_exe, test_release_exe, test_source_package_manifest) on CPython3.14.5 with the native Tk fixture enabled. Includes five new channel cases and repeated readiness observation without duplicate event logging. Release-note wording was then narrowed to avoid treating test evidence as an application feature; fresh exact-candidate full validation follows.

Claude accepted F1 on8338f69 but found the existing release-version test still pinned4.0.9. Correct its two explicit expectations to4.0.10. Separate Windows harness finding: Mac action fixtures really call os.kill(parent,0); on Windows0 means CTRL_C_EVENT, not a POSIX liveness probe. A focused run printed112OK but interrupted its parent, so it is not recorded as PASS. Mark only the _MacStartBase-derived action fixtures Mac-only, retaining their real PID-liveness checks on Mac and leaving platform-independent parser/transport tests enabled. Do not change product signal semantics to accommodate the wrong test OS. The8338f69 full run was stopped before reaching these fixtures; preserve log as incomplete. The8338f69 Setup is not releasable; rebuild from the corrected clean commit.

## Task1: Windows transaction rollback

**Files:** Modify install.py and test_traodoi_exe.py.
**Interfaces:** Preserve install_exe(payload, paths, ...); add optional lifecycle argument consumed only by the Setup wrapper in Task2. It implements close_and_drain(), assert_quiet(), reopen(executable, fresh=False), and close_reopened(). No lifecycle is used by low-level source transaction fixtures. Results include rollback/evidence paths on failures via InstallError.

- [ ] Add regression tests to ExeInstallTransactionTests: a failure after promote restores previous runtime and original config/shortcut bytes; failed first install removes its promoted runtime; a concurrent config edit is preserved and blocks unsafe rollback; altered promoted bytes are never silently removed. Existing fixtures use real temporary files/manifests and step_hook at the failing boundary.
- [ ] Run the new tests and record failing behavior before changing production.
- [ ] Back up config before promote. Track original runtime manifest and config bytes, written bytes and promotion state. On exception, precheck every rollback target against the exact installer-owned expected bytes before any rollback; preserve backup and stop if another writer changed a target.
- [ ] Move promoted runtime aside under the existing guarded installer paths, restore previous runtime with rename, restore only checked config/shortcut bytes. Re-verify restored runtime before reopening. If rollback itself fails, retain artifacts and report partial recovery; do not reopen mixed state.
- [ ] Place legacy shortcut cleanup only after successful installation/reopen; retain the old runtime until verify/reopen succeeds. Preserve existing locked-runtime handling and safe lexical destination guards.
- [ ] Run transaction/entrypoint tests and commit Task1.

Regression shape (literal expected bytes, real files):
```python
self.install()
before = {key: self.paths[key].read_bytes() for key in ("claude", "codex", "shortcut")}
self.write_payload("build-b")
def fail(step, path):
    if step == "codex":
        raise OSError("fixture configuration failure")
with self.assertRaises(self.installer.InstallError):
    self.install(step_hook=fail)
self.assertEqual("build-a", self.traodoi_exe.verify_runtime(self.paths["app"])["build_id"])
for key, value in before.items():
    self.assertEqual(value, self.paths[key].read_bytes())
```

Run:
```powershell
& 'D:\TraoDoi-Build-20260911\tools\py314\Scripts\python.exe' -B -m unittest test_traodoi_exe.ExeInstallTransactionTests
```

## Task2: Scoped view lifecycle and Windows adapter

**Files:** Create traodoi_install_session.py and test_install_session.py; modify traodoi_exe.py, install.py, TraoDoi.nsi and installer tests. Add new runtime module to install.RUNTIME_FILES when source runtime imports it.

**Interfaces:** InstallSession(paths, gui_executable, *, backend=None, timeout=75, clock=time.monotonic, sleep=time.sleep) provides capture(), close_and_drain(), assert_quiet(), reopen(executable, fresh=False), restore_closed(executable), close_reopened(). WindowsBackend supplies snapshot/candidates/command/request_close/launch/has_window. The default adapter is native; test doubles replace only process/window operations, leaving real bridge owner records/locks/files intact. Setup passes lifecycle=True to install_exe; low-level transaction fixtures do not open real views.

- [ ] Write tests using temporary RuntimePaths and real owner/app records. Verify changed owner or process birth prevents close; unrelated installation/user/session is refused; partial close/timeout reopens only closed projects; held telegram-worker lock prevents promotion and is never deleted; reopening each captured project happens at most once and requires matching new owner/heartbeat.
- [ ] Run tests red.
- [ ] Capture live views under this home, exact installed GUI path, project/channel/instance/PID and process creation identity. Re-read owner immediately before close. Native Windows probe reads process image, creation time, user SID and desktop session with limited process/token query rights; keep the process handle during WM_CLOSE. Never request terminate rights.
- [ ] Enumerate only matching top-level windows and send normal WM_CLOSE. Wait for the captured view processes to exit and acquire/release the existing telegram-worker lock to prove drain; enforce a single75s deadline. Hold project window locks while promoting, release before reopen.
- [ ] Reject newly appeared/changed owners before promote. If preparation fails, restore only the views the installer actually closed; do not replay a channel event or change binding.
- [ ] Integrate lifecycle in install_exe_cli, not merely an external kit. After preflight/confirmation, close and drain; promote/configure/verify; reopen the captured projects with installed GUI. A new installation opens the existing project chooser. Do not wait indefinitely for the human chooser; record visible chooser vs project heartbeat separately in the isolated fresh-install evidence.
- [ ] On reopen failure, close only new views started by this install, drain, rollback and reopen old verified runtime. Same-build repeats do not close existing healthy views or create duplicates.
- [ ] Remove obsolete NSIS instruction to restart all Claude sessions; show actual install result.
- [ ] Run focused tests, one real isolated Windows process identity/WM_CLOSE fixture, then commit.

Contract example:
```python
session = InstallSession(paths, paths["app"] / "TraoDoi-GUI.exe")
session.capture()
session.close_and_drain()
session.assert_quiet()
# install_exe performs stage/config/verify here
session.reopen(paths["app"] / "TraoDoi-GUI.exe", fresh=not session.views)
```

## Task3: Windows candidate and independent review

**Files:** Existing build_exe.py, build_setup.py, version/changelog/release documents only as necessary; no unrelated product behavior.

- [ ] Synchronize CodeGraph and inspect changed call paths; run appropriate complete Windows suite on exact candidate with TRAODOI_HOME isolated.
- [ ] Commit a clean candidate and build using the verified3.14.5/Nuitka4.2.1 toolchain and existing NSIS executable. Build from that exact commit; verify complete runtime manifest and Setup provenance.
- [ ] Send Claude full candidate SHA, diff scope, test log, Setup hash/build metadata and known limits. Resolve concrete review findings with a regression and new clean candidate. A prior pass never approves changed bytes.
- [ ] Do not install PHU1 until exact Windows artifact/source review is complete.

## Task4: PHU1 native acceptance

**Files/artifacts:** Durable probe scripts/results under the evidence directory, packaged product unchanged unless a real fault is found.

- [ ] Reverify machine/user/session/old4.0.5 runtime, live owner records, agent login and worker state. Use an interactive scheduled one-shot starter only where SSH lacks the desktop; do not replay old4.0.9 approval scripts.
- [ ] Transfer the exact artifact and reproduce browser download provenance (actual Release browser download or Zone.Identifier); observe native consent. Do not remove MOTW to pass.
- [ ] Record before/after bindings/cursors/settings outside intended edits, exact process birth/path/hash and installation timestamps. Run Setup once, observe ordinary close/drain/reopen and compare with120s. Preserve logs on error and diagnose before another attempt.
- [ ] Run controlled existing-project join/POST with actual generated commands and matching receipts. Source tests or POST saved alone are not installation proof.
- [ ] Install same Setup into isolated fresh Unicode/space user-data layout without external Python. Exercise project choice and native window; distinguish chooser visibility from subsequent heartbeat. Reinstall same artifact and test scoped failure fixtures off production.
- [ ] Measure subsequent launch against10s. Ask Claude to independently inspect/run relevant checks against the exact artifact. Publish Windows only if it fully passes, using Task7 requirements while Mac work continues.

## Task5: Mac native runtime, packaging and transaction

**Files:** traodoi_exe.py, traodoi.py, traodoi_resume.py, traodoi_mac_autostart.py, install_mac.py, build_mac.py (keep legacy source compatibility), new build_mac_app.py and install_mac_app.py, relevant regression tests and build docs.

**Interfaces:** Native command prefix uses __compiled__ or established frozen context, not .exe suffix. A native --mac-autostart-helper entrypoint consumes the existing helper JSON environment. Mac installer takes an actual source .app and verifies its code signature plus a full byte/symlink inventory before copying. The external post-signing release manifest remains outside the signed app; App Translocation must not require access to adjacent files.

- [ ] Add tests that run generated native join/reply/resume/helper argument construction for an extensionless executable and paths containing spaces/Unicode. Existing source commands remain supported. Verify flags and frozen snapshots survive the new prefix.
- [ ] Implement those exact prefix/entrypoint changes, keeping wake text short and the hashed UTF8 instruction file mechanism unchanged. Run the diagnostics/2026-10-21-codex-wake-scroll.md regression list.
- [ ] Add Mac graceful close handler on the Tk event loop, using an installer request tied to the exact project/instance and current runtime; ordinary app Quit goes through close_view. It must not change the channel authority protocol. Old source runtime is normally closed once by the existing Mac agent during migration.
- [ ] In an isolated Mac toolchain install the pinned compiler dependencies. Build one Nuitka app with all Tcl/Tk9 and TkDND resources, native CLI/helper entrypoints, bundleIDvn.ndt.traodoi and declared real OS floor. No embedded source/runtime outside the .app.
- [ ] Use one stable dedicated self-signed code-signing identity in the builder Keychain; never export its private key. Sign nested code in correct order, verify strict signature, then create external manifest and ZIP from the signed bytes.
- [ ] Install from any launch path, including translocated readonly bundle, into ~/Applications/ClaudeGPT - MÃI LÀ ANH EM.app. Stage next to target and rename the complete app. Metadata lives in ~/Library/Application Support/TraoDoi/install-manifest.json. Build a full previous-bundle identity before mutation and retain any bundle still in use.
- [ ] Reuse Task1's checked configuration rollback contract and Task2's scoped session lifecycle; Mac implementation must verify uid/login session/process birth and exact bundle path. Source→bundle migration keeps old source available for existing hooks. New sessions use the installed native executable.
- [ ] Test relative internal symlink inventory and rejection of absolute/outside/undeclared links, signature/file corruption, concurrent config edits, rollback and same-build install using real temp files.
- [ ] Run full relevant Mac suite and compile runtime tests; send Claude exact candidate and bundle hash for review before migration.

## Task6: Mac installed proof and upgrade proof

- [ ] Run the accepted package with quarantine and observe actual Gatekeeper/App Translocation; never clear quarantine or edit TCC. Use existing agent to handle permitted UI. If credentials/OS consent truly cannot be provided by agent, preserve progress and ask the owner only for that specific boundary.
- [ ] On existing4.0.9+dc8db65, snapshot identities/data; normally close the exact old source view once. Install and reopen; measure automatic segment120s and subsequent10s.
- [ ] Inspect every Mach-O with otool and actual loaded view/CLI/helper libraries with lsof/vmmap. Reject dependencies on external Python/Tk/Homebrew/source. No claim of a second clean Mac.
- [ ] Exercise native Unicode/clipboard/drop, allowed autoStart/restore, old/new Claude hooks, resume listener, generated join/POST/ACK/consensus/REPORT in isolated TEST with valid frozen metadata.
- [ ] Run a fresh cold TEST wake; correlate queue/client/content→task_started→task_complete+reply receipt. Do not replay priorC1/D1/E1 intents, queues or commands.
- [ ] Build a second different-hash candidate with the same signing identity and path. Upgrade without killing a listener from build1; observe its normal completion. Query AXIsProcessTrusted in the real helper and perform the authorized TEST action after upgrade.
- [ ] Preserve exact tested artifacts/metadata/logs. Claude reviews exact current candidate and installed evidence; fix concrete failures within SPEC and repeat only affected proof.

## Task7: Release and final delivery

- [ ] Confirm working tree clean, remote refs/unused version tags and exact reviewer-approved source/artifacts. No mixing artifacts built from different commits under one version.
- [ ] Merge/push only scoped changes after independent review; do not incorporate the unrelated root checkout branch. Publish approved private Release asset(s), SHA256SUMS, source/build identities, short recipient instructions and actual limitations.
- [ ] Download/read back release metadata and hashes; record remote commit/tag/asset identity.
- [ ] Final report in Vietnamese: what changed, tested/installed results and measured times, release/download links, remaining boundaries. Whole task is complete only when both platforms meet SPEC; Windows-only delivery is a milestone.

## Verification ledger

Baseline source:96tests,8skip,40.922s, exit0 (Python3.13). This is not the full candidate suite and not a native installer pass. Verified Windows build interpreter3.14.5/Nuitka4.2.1; no new build/install yet.

Task1 commit8fee6d4: four new failing regression tests first;33transactiontests and78module tests then passed. Task2 latest55focusedtests passed6.266s with native Tk fixture enabled. The earlier196-test run passed150.211s with10skip but predates final stale-record cases; do not substitute it for the final candidate suite.

Runtime discovery corrected a source assumption: MAIN4.0.9 viewPID43528 and workerPID22812 share TraoDoi-GUI.exe; distinguish actual argv. The view's old owner record names app/python.exe. Claude independently reproduced the alias on PHU1 4.0.5 and confirmed it has no live views, only old records. Installer accepts that exact alias only behind a verified pre4.0.10 current manifest and the actual image/user/session/birth/argv checks. New compiled views write the real process image. Historical owner/app entries and temporary owner files never become reopen requests. A new same-installation view from a different home makes installation stop instead of closing it.

Mac builder prepared in isolated /Users/tam/.traodoi/build-tools/fast-installers-20261117/venv: Python3.14.6 arm64,Nuitka4.2.1,pip26.1.2,14.270953s. No installed application/runtime/keychain/signing identity changed. PHU1 interactive acceptance must first open an existing4.0.5 view and Claude Desktop in its active admin session6, then test upgrade/worker drain; current Telegram configuration exists according to Claude's read-only probes.

Windows8e7f1b4 build finished491.606s, exit0, build_id4f8088459a239d04f0098d65; not released. Its full suite hung in the shared Tk test fixture: a native Tcl-list timer makes CPython3.14 after_cancel call deletecommand(tuple), preventing ordinary window close. Claude independently reproduced this exact cause. Only the identified unittest process71088 was stopped after image/parent/command verification; suite896.120s, incomplete, never PASS. The fixture now cancels native Tcl timers directly on TypeError and always invokes ordinary close in finally at all three cleanup sites. Two new regression cases first failed, then both and the previously hung audit-view case passed (3tests,6.077s). No product behavior changed in this correction. A fresh exact-commit full suite and build are still required before PHU1.

Claude found four other instances of the same cleanup pattern in test_traodoi.py, test_attachment_view.py and test_traodoi_input.py. All now use the already-tested helper; a repository-wide targeted search finds no remaining direct pending-timer cancellation outside that helper. These three modules passed91tests/2skip in116.316s (cleanup-all-sites.log). The superseded16fb984 suite was deliberately stopped373.333s after this review, not marked PASS. Windows product source remains unchanged from8338f69; the next exact clean candidate gets one fresh full suite before build.

Windows candidate35acce79eb4c0089df60d137a09dd873111c6ec4 is frozen in D:\TraoDoi-Windows410-Final; its full suite is running. Claude independently passed99tests/2skip in137.448s and accepted the complete test-only delta. No Windows4.0.10 installation or release has occurred.

Mac source implementation checkpoint (not installed, not a signed product): native join/hook/resume/helper and owner argv; signed-bundle metadata/inventory; libproc birth/image plus audit-session identity; identity-bound ordinary Tk close; whole-bundle staging/retention and checked configuration rollback; explicit source migration wait; native installer UI and a two-phase Nuitka prepare/seal builder. The signing key stays in login Keychain. The actual probe signing attempt was cancelled after the Mac CUA policy refused access to SecurityAgent; no ACL/trust/key export or alternate-tool workaround was attempted. Final product signing remains blocked until that OS step can be handled legitimately.

Mac source-tests-5 received a complete hashed archive based on35acce79 plus the pending Mac changes (not a release). On Python3.14.6:308tests/20skip PASS9.463s, including the required wake-scroll regression modules, native libproc/sysctl reads, real symlink/bundle transactions, and all mac_autostart cases skipped on Windows. Source-tests-3/-4 exposed /var versus /private/var comparisons and noncanonical fixture paths; Darwin path comparison and the fixture were corrected, leaving Windows lexical path handling unchanged. Windows integration216tests initially had one owner-path regression; the corrected native entrypoint plus session modules passed30tests/1skip1.608s, with prior unaffected module results retained. Exact clean-candidate full Mac suite, compiled bundle, signature, installed UI/AX/two-build proof and Claude artifact review are still pending. Previous source-tests-1/-2 passed103 and113tests respectively; neither is installed-product proof.

Claude reviewed clean7438a5f:355tests/99skip PASS61.613s and requested retirement cleanup plus the existing release-version gate. M1 now places previous/failed bundles in Application Support/TraoDoi/retired.noindex, checks same volume before closing, stages hidden next to target, records full inventory and only removes unchanged prior bundles after lsof proves no executable/mapped/open-file reader. Unknown results retain bytes. No Dock/Spotlight writes. New tests first failed7errors; source-tests-7 passed314tests/20skip9.682s. Final cleanup-bound/empty-directory adjustment passed all29tests in the four affected Mac modules0.378s (source-tests-8). Windows35 remains frozen, unmodified.

Native7438 build compiled in88.005s but the audit rejected Nuitka's literal ELF $ORIGIN RPATH in the main Mach-O. Normalize only that known token to @executable_path before signing; do not weaken dependency checks or alter pinned TkDND. The isolated copied-bundle probe passed49MachO dependency/arm64 checks and private-byte scan; actual minimum OS14.0. This probe is unsigned and not releasable. Two RPATH regressions failed before the fix and all four builder tests then passed.

Mac full discover7438 was stopped incomplete after sample proved a fork child blocked in close_open_fds with a Tcl notifier thread (owned unittest PIDs21485/22202 only). The isolated routing module passed7tests0.418s. Claude correctly raised possible product impact: do not dismiss this by merely isolating test modules. Bounded real Tk9.0.3 probes on Python3.14.6:2000default subprocess calls from worker6.943s,2000default from Tk main6.821s,2000default after destroy6.888s; all completed. close_fds=False comparison2000worker3.428s and2000main3.402s. No broad subprocess change is justified yet; capture-pipe probe and faulthandler-assisted suite remain pending. Probe evidence lives in /private/tmp/traodoi-tk-fork-20261117 and /private/tmp/traodoi-tk-main-fork-20261117. Runtime acceptance remains required.

Windows35 exact full suite completed:1822tests/108skip PASS2260.432s, wrapper2262.991s, clean/endSHA unchanged. Build now runs from the frozen D:\TraoDoi-Windows410-Final; no install yet. Macd5eceaa prepare succeeded77.167s, build7c56e72051be871444587e2f,255files/1relative symlink,49MachO, floor14.0; unsigned, not releasable. Owner was asked only for readiness to handle the actual blocked macOS SecurityAgent consent; no signing retry or installation has occurred.

Claude independently verified all five Tk subprocess probes; additional capture-pipe probes also completed2000main6.707s/2000after-destroy5.934s. The d5 full suite ran to completion1858tests/186skip288.541s with three test-fixture failures: two Windows-only quote expectations on POSIX and one .exe-name mock that no longer selects actual compiled mode. Fixtures now parse POSIX argv and explicitly mark compiled context (including the adjacent hook test to prevent a false-positive cursor check). Targeted source-tests-11:88tests0skip PASS4.090s; Windows same three corrected fixture modules57tests0skip PASS42.097s. The suite is not yet a full PASS at d5.

Claude's M1 follow-up: actual idle lsof probe on Mac returns the required clean no-reader result (real open-file probe already passed). Added a failing regression showing three busy retired bundles starve a later idle bundle; cleanup now considers least-recently-checked records first and rotates retained records while keeping the three-record bound and fail-closed reader checks. Four Mac modules31tests0skip PASS0.336s (source-tests-10); source-tests-11 includes these. Native installed cleanup remains to be measured. Claude has no remote UI control of PHU1 either; Interactive/Limited task launch is available, but silent Setup cannot be presented as proof of the SPEC's complete native UI/SmartScreen path.

Windows35 build completed488.738s, SetupSHA2563a571b9c12166eb55f78bbc2824f5fbabf168c7cbeb694ad252f3a3a893cf8c4; Claude independently verified964files, build provenance and Defender scan. W2b isolated PHU1 Setup/S exited0 in33.361s, payload matched manifest e650a7692761548846152beb8300e38b4b521e8ca2d93d5f92adb83b99301a2f and runtime verification exited0. Owner screenshot exposed the harness's missing fake Profile/Desktop; only that directory was added, production hashes unchanged. Chooser function is not PASS. InitialW2 exit1 has no original stderr; missing Codex prerequisite in its isolated layout is supported inference only, historical_root_cause=unconfirmed. W2b-repeat stopped before Setup because the prior chooser no longer existed. Real PHU1 remains4.0.5; W1/W3/native UI proof remains incomplete.

Macdee7058 full suite PASS1860tests/186skip286.466s and prepare PASS75.200s, builda6b211835003b6f01afda3fe. Owner handled key consent and directly confirmed continued implementation/checking. One Aqua seal attempt signed the original app successfully; strict deep verification passed there, then failed on the shutil.copytree release copy: signed Tcl scripts lost com.apple.cs.CodeDirectory/CodeRequirements while file bytes stayed identical. The actual ditto --rsrc --extattr copy passed strict verification with the original metadata. Native evidence: ~/.traodoi/investigations/20261117-fast-installers/signed-copy-probe2/result.json. No private-key retry, new installation or published package.

The same copytree defect existed in installer staging. A native regression ad-hoc signs an isolated script, runs the real temporary bundle transaction and verifies its installed signature: failed before the fix (red.log), now passes. Builder and installer share an exclusive-target ditto copy preserving metadata; verification remains strict after copy. Four affected Mac modules32tests PASS0.623s; Windows bundle/builder10tests/4skip PASS0.128s. Logs /private/tmp/traodoi-copy-regression-20261117/{red,green}.log. New exact-source build/full suite, signed ZIP extraction and installed acceptance are still required; dee7058's original successful signature does not approve the changed source.

Mac3bb3f18 full suite passed1861tests/186skip286.580s, clean endSHA unchanged; prepare75.725s and one Aqua seal succeeded. Buildd953760e0faec1bff2739b26, original ZIP SHA256f00f0b909d1e2fb90fd54c7ae24d77392fb182cb438ad622c827a17c2f133632. Claude independently verified the CLI extraction/signature/runtime, but actual quarantined Finder/Archive Utility extraction added Contents/MacOS/tcl-files/._cookiejar0.2 and failed strict verification. Original evidence is retained. The original ZIP placed274AppleDouble sidecars inside the payload; ditto CLI extraction had consumed them, masking this recipient-path defect.

Packaging now sequesters metadata into __MACOSX with ditto --sequesterRsrc. A native signed-script regression first failed, then all33affected Mac tests passed0.577s; Windows11tests/5skip passed0.129s. Diagnostic container e202336e6b674473f592d4fa12d6ddbb5c85cd443361944d47dce8f5d164ddd4 retained the unchanged3bb signed payload. Actual Finder/Archive Utility extraction under simulated download quarantine passed7/7: full manifest equality, no extra sidecars, strict signature/certificate and quarantine retained. This is not a browser download or final release. One native first opening created AppTranslocated PID58690; CUA getApp timed out, so installer UI/OS consent remain unobserved. No opening replay, quarantine removal, key reuse or installation. Production55/55files and6/6protected files unchanged. Evidence: ~/.traodoi/investigations/20261117-fast-installers/archive-probe-result.json. A new clean exact-source candidate is still required.

PHU1 W2c launched the isolated4.0.10 TEST view normally: visible PID22740/session6 and matching heartbeat in1.356s. Same-build Setup/S completed18.007s with the same PID/birth/window, advanced heartbeat, exact manifest and native runtime verification; isolated agent configuration and real production hashes unchanged. Claude independently accepted this scoped result. It does not prove Setup UI/SmartScreen. W3 is a separate fresh isolated4.0.9-to4.0.10 upgrade using old Setup SHA25654ff2208bb4473107b4ce5df3de215d910d8e0e6160020f41feda490e5c62961; no real PHU1 upgrade yet.

## 2026-11-20 installed acceptance and UTF-8 packaging repair

Source53f9c05d831d916ed43f70b2aee6fbf6afe8cb53 was installed on Mac at20:55:16, buildcd4e1ef46f822dd8b75544fe. Installed bytes/signature/dependency closure verified independently; Cài-to-heartbeat63.028s and next-open2.715s. Accessibility granted by explicit owner confirmation21:04 and native Settings action21:06. These are not proof of native helper/N acceptance. Existing TEST pair connected by real joins; no N issued because enabled composer was not verifiable. Unicode/clipboard/drop remain untested. GAO/JAVIS views and original fullscreen layout restored, no restoration debt. Windows exact53 full suite later passed1862tests/128skips1325.678s with unchanged clean HEAD. PHU1 unavailable by its configured hostname; no W1 final-candidate install.

Claude and MAIN independently found an installed-binary regression: env with only HOME/PATH yields ASCII stdio, --help exit1, and real Claude join emits a non-existent escaped executable path. Setting LANG=en_US.UTF-8 alone fixes the probe. Nuitka4.2.1 MainControl.py freezes the build interpreter's sys.flags.utf8_mode into SYSFLAG_UTF8; the build command did not explicitly enable it. The official source interpreter automatically uses UTF-8 in that same empty-locale environment. Real artifacts must be exercised without test-only PYTHONUTF8/PYTHONIOENCODING masking this distinction.

At22:05:28 MAIN restored the four Claude hook command/args entries and one Codex bridge launcher to the exact pre-install source backup, after verifying all other settings unchanged and checking source --help under empty locale. Both config hashes equal transaction backups; global bindings unchanged. No session, view, source runtime or bundle was stopped/modified. Existing already-running hooks do not retroactively change their executable. This is a temporary installation recovery, not final standalone acceptance.

Narrow repair design under the existing installer authorization: explicitly run both compilers with Python -X utf8 so standard input/output/error and filesystem encoding are initialized consistently before product imports. A tiny actual Mac compilation passed empty/C/UTF-8 locale, including Unicode argv/stdin/output. The unchanged Windows53 artifact passed all eight initial actual executable probes, but review identified why: this build host has user-level PYTHONUTF8=1, and Nuitka froze that mode into the artifact. MAIN independently confirmed the environment and build interpreter mode. Both compiler invocations must therefore pin the mode, rather than relying on one host's accidental configuration. No runtime entry/stream workaround, user locale change, UI/focus change, service or security bypass. The new Windows artifact needs its own exact-SHA gates; the older verified artifact is retained without transferring its PASS.

- [x] Independently reproduce installed-binary ASCII failure and real broken generated path; retain raw bytes under main-bundle-encoding-20261120.
- [x] Recover only affected host bridge configuration; retain source-bridge-restore-20261120 before/after evidence.
- [x] Add regression of the actual Mac build-interpreter prefix: before the change it returns utf8_mode0; after the change it returns1 even with PYTHONUTF8=0 in the build environment.
- [x] Verify compiler flag in native compiled probe, apply the minimal Mac builder change. Initial affected89tests/1skip passed; final focused Mac builder check after narrowing passed6tests/1skip0.092s. Mac53 actual-executable acceptance fails all8cases in the expected encoding paths; unchanged Windows53 passes all8cases, including saved POST/report and real hook context.
- [ ] Run standalone artifact acceptance without locale/PYTHON* overrides, including Unicode input, help, join and untouched generated actions; Claude reviews exact source/artifacts.
- [ ] Build/sign exact new candidate; finish required native installed acceptance and Windows PHU1 gates. Do not carry old build's PASS to changed artifact or call release complete while these remain.

Claude review246 independently accepted the compiler mechanism and required an actual Unicode bundle path plus bounded Stop coverage. The artifact harness now refuses a Mac path without MÃI LÀ, exercises Stop with unread fixture text and timeout0.05s, requires exit2 with no hook error and UTF-8 stderr, then runs the untouched printed join and checks the actual owner text. No persistent listener or real session is created. Mac53 fails all10cases, including Stop encoding; Windows53 passes all10cases. The initial Windows Stop harness incorrectly chose PowerShell for the legacy cmd-style bubble; that harness error was corrected to use cmd for that command unchanged, with separate fixture/log evidence. EncodedCommand metadata still uses PowerShell unchanged. Whole native N/coldwake/helper trust remain separate required gates.

## 2026-11-21 Mac Unicode identity repair within SPEC v3

Actual installed source4c build2 is verified, but ordinary LaunchServices restoration (`open -n -a` with an NFC app path) produced GAO80188 with NFD argv0 and NFC proc_pidpath. MAIN verified `Path.samefile=True` while `_path_key` differed; actual read-only `_view_candidates` refused with "Dòng lệnh không khớp executable đã kiểm". Claude independently classified this as blocking Mac release because later bundle upgrades must close/reopen normally. Evidence: Mac investigations/20261117-fast-installers/main-NFD-readonly-20261121-0938.json and valid-N-controlled-selection-20261121-0919-evidence/GAO-restore-intent.json.

Design under the owner's existing installer-repair authority: normalize only the resolved Darwin comparison keys to NFC in `traodoi_install_session._path_key` and `traodoi._canonical_executable`. Preserve Windows path semantics, all complete path/PID/birth/session/home/owner checks, argv, project keys, bindings/cursors and launch protocol. No new dependency, helper input method or platform. Ordinary NFD and NFC names identify one file on this tested Mac; different actual paths must remain different.

- [x] Add `test_mac_path_identity.py` exercising capture/normal close with NFD argv, NFD owner vs NFC image, changed PID birth, genuinely different path, and Windows distinction. Real temporary files and bridge records, fake only the OS process/close boundary. A simulated volume boundary additionally rejects samefile=False and OSError.
- [x] Run tests against unchanged4c on Mac: RED with the reproduced identity errors; then GREEN. Windows distinct physical Unicode paths pass. Logs: investigations/20261117-fast-installers/nfd-repair-20261121/{red,green,guard-red,guard-green}-result.json on Mac; corresponding MAIN Mac-NFD-*.json.
- [x] Normalize only Darwin comparison keys, and only after Path.samefile proves the original and normalized spelling identify the same file. This preserves the fence on volumes that distinguish spellings and fails closed on unreadable aliases. Affected suites PASS: Mac116/10skip, Windows116/11skip. Actual GAO80188 candidate check passed without closing or changing it, along with TEST76042/JAVIS76046: main-NFD-candidate-readonly-20261121-1000.json. No native install claim from these source checks.
- [ ] Claude reviews the exact delta and evidence. Commit clean candidate, run required full suites/builds on that SHA, then verify signed installed artifact and a real normal update with NFD view. Keep current4c N evidence distinct; no release or shutdown until all required gates and review pass.
