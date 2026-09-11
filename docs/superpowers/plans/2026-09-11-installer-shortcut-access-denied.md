# Installer shortcut access denied investigation

**Goal:** Explain the main-machine WinError 5 at `TraoDoi.installing.lnk -> TraoDoi.lnk`, distinguish environment from product defects, and deliver a verified installer correction if warranted.

**Scope:** User authorized deep diagnosis and a genuine fix on 2026-09-11. Preserve user conversations, existing shortcut, unrelated hooks, CodeGraph and Superpowers. Use isolated probe files before touching live installation. No unrelated remote changes or agent messages.

**Known evidence:** Original recovered Setup SHA-256 `cfe4934cfc0bc84b16ef45f949b752f385ccdf417c4ff5af54fa22a8ac7e17ac`, runtime build `e5ba469cce9222a38969fa64`. User's 19:22 install rewrote Claude/Codex configuration then failed at `install.py:create_command_shortcut` `os.replace`. Existing shortcut bytes equal installer backup; Admin has full ACL access and file is not read-only. No corresponding Defender block events were observed. These facts do not identify a lock owner or prove another installation would succeed.

## Work ledger

- [x] Refresh CodeGraph and locate exact shortcut creation and installer phase ordering.
- [x] Save baseline file hashes, attributes, actual resolved paths, token/access evidence and relevant OS events.
- [x] Reproduce original shortcut creation/replacement with real Shell COM on disposable files on Desktop and a neutral directory; compare new and existing target cases.
- [x] Test the specific hypothesis supported by reproduction; record negative results and distinguish historic machine-1 evidence from current proof.
- [x] If a product defect is established, add a meaningful failing regression, implement the smallest fix in `install.py` and relevant tests, then verify source behavior. If only environment is established, record exact remedy and verify it without weakening security globally.
- [x] Validate installation failure/success reporting and preservation of unrelated data; review the final diff.
- [x] Package the verified implementation if changed and test the actual EXE installation path. Keep source/tests/package/live-use evidence separate.
- [x] Deliver tested EXE or precise environment instructions, complete operations evidence, and state remaining limits.

## Current execution

Run inline. Implementation details will be recorded after root cause is established; no speculative retry, ACL change, antivirus exception or forced process termination is authorized by this plan alone. Direct user authorization above governs necessary repairs.

## Root-cause evidence and bounded correction

Evidence directory: `D:\Codex_Operations\Sessions\2026\2026-09\2026-09-11\20260911-192823555-investigate-traodoi-installer-shortcut-access-denied-ebdb7c\Evidence`.

- Main machine reports build 19045.6466; process token is medium integrity, not elevated. The real Desktop/shortcut resolve to their C: paths. Existing shortcut is Archive-only, has no extra ADS, and opens with DELETE access when idle. Restart Manager reports no current owner; Defender reported no matching block.
- Eight real Shell COM/raw replacement probes passed without changing the live shortcut. Original Setup `/S` passed fresh install and two same-build reinstalls against isolated environment paths; live config/bindings/shortcut hashes stayed identical.
- Opening a disposable existing shortcut with `CreateFileW(GENERIC_READ, FILE_SHARE_READ|FILE_SHARE_WRITE)` makes the original shortcut helper fail with exact WinError 5. It also fails when FILE_SHARE_DELETE is added on this Windows version. Both pass immediately after closing the real handle. This proves the unsupported condition, not the identity of the historical lock owner.
- Correction: retry only Windows access/sharing/lock failures of the final atomic shortcut replacement for at most 3 seconds, with a short bounded wait. Permanent denial remains an installation failure and preserves the previous shortcut. Do not alter ACLs, file attributes, antivirus settings or other processes. Do not retry unrelated errors. Preserve the original error as context and tell the user which shortcut remains blocked and to close users of it then rerun Setup.
- Regression tests in `test_traodoi_exe.py`: transient real Windows handle is released after observing the first real replace denial; verify the new link's target/arguments. Persistent real handle must produce a bounded actionable failure, preserve old bytes and clean the staged link. A missing staged file must remain a normal immediate FileNotFoundError.
- Build using the existing Nuitka/NSIS workflow. Verify the actual packaged installer in isolated fresh/same-build scenarios, including a temporary real lock during install; then an authorized live reinstall with backups. No live conversation messages are test fixtures.

## Source verification and review

- RED: Both new real Windows reader tests failed with the original WinError 5 before the implementation change. GREEN: both passed after the bounded replacement helper was added.
- Full source suite: 253 tests passed in 163.991 seconds (`Logs/source-tests-first.log`). An additional missing-stage regression and the final six shortcut tests passed (`Logs/shortcut-tests-final.log`, 8.070 seconds).
- Independent read-only review found no production blocker. Two test timing concerns were corrected: the release worker now waits until a real denial (and always receives a signal in cleanup), and the persistent-lock duration starts at the first replacement attempt, excluding PowerShell startup. `git diff --check` passed.
- Original recovered EXE acceptance: fresh install, same-build reinstall, transient reader, persistent reader, and recovery after closing reader behaved as expected. Both reader cases fail with exit 1 and preserve the old shortcut; all other cases pass. Live shortcut/config/bindings remain unchanged. Evidence: `Evidence/original-setup-acceptance.json`.
- Packaging toolchain was restored from hash-verified recovery archives to isolated `D:\TraoDoi-Build-20260911`: Python 3.14.5, Nuitka 4.2.1, Zig 0.16.0, NSIS 3.12. Initial build attempts identified missing Dependency Walker cache and compiler PATH; recovered tools and process-local environment resolve these without global setup changes. Logs retain all attempts. No security settings changed.

## Packaged and installed result

- Build completed with exit 0: runtime `cb0c9619d1d9499a6cfb4388`, 950 files; both console and GUI launchers execute runtime verification successfully. NSIS archive test passes all 952 entries.
- Setup SHA-256: `256a7ff5ba3c0267a116e15d5bbc8218f3ff430d315b647aa18256dbaef5fe01`, 10,876,144 bytes. Delivered unchanged at `C:\Users\Admin\Desktop\TraoDoi-Setup-20260911-Fix.exe`; original e5 installer retained.
- Compiled Setup acceptance passes all five cases: fresh, same-build, transient reader released during replacement, persistent reader failure with old link preserved, and recovery after releasing the reader. The temporary reader case which makes the original EXE exit 1 now exits 0. Evidence: `Evidence/patched-setup-acceptance.json`.
- Actual main-machine install using this Setup `/S` completed with exit 0 in 17.619 seconds, without elevation. Both installed launchers verify build `cb0c9619d1d9499a6cfb4388` and all 950 files. Desktop shortcut points at the installed GUI with the correct home and `view` arguments.
- Before live install, 980 backup files were copied and hash-verified under operation `Backups/before-fixed-setup`. Installer also created `.traodoi/backups/install-20260911-195545-af0be8`. Conversations and bindings are byte-identical before/after; Claude settings and Codex AGENTS hashes are unchanged. Evidence: `Evidence/live-fixed-setup.json`.
- Follow-up slow-PowerShell verification (5.5-second staging delay) passes after the reviewer timing correction (`Logs/slow-powershell-test-final.log`).
- Diagnostic Desktop links were moved into operation evidence, preserving them instead of deleting them. Build outputs and source changes remain in this checkout; no merge or push was requested or performed.
- Limitation: the original 19:22 lock owner was not captured, so neither Explorer nor antivirus is established as its cause. A successful installation/runtime verification does not establish a live Claude/Codex conversation round trip; existing sessions must load the current integration before that separate test.
