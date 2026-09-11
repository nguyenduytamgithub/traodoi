# TraoDoi 1.0.1 Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans inline; independent read-only Git recovery and final review may run in parallel. The owner already authorized execution and pushing the current branch.

**Goal:** Deliver a clearly versioned 1.0.1 installer with one current handoff location, protected old releases and a visible application version.

**Architecture:** `traodoi_version.py` owns version identity and formatting. Installer preflight compares incoming and installed versions before mutation; a separate `release_exe.py` publishes verified outputs into immutable version directories and an atomic current directory. GUI details live in a small `traodoi_version_ui.py` module.

**Tech Stack:** Python standard library/Tkinter, unittest, Nuitka 4.2.1, Zig 0.16.0, NSIS 3.12.

## Global constraints

- Approved spec: `docs/superpowers/specs/2026-09-11-versioned-releases.md`.
- Keep `codex/traodoi-thin-v1`; preserve and commit the previous two-file shortcut fix.
- Never install the new release into the live user profile: final installation is the owner's task.
- Test installers only with isolated USERPROFILE, LOCALAPPDATA, TRAODOI_HOME and TRAODOI_DESKTOP.
- CodeGraph and Superpowers remain enabled. Build outputs and machine-specific evidence stay out of Git.
- Operation evidence: `D:\Codex_Operations\Sessions\2026\2026-09\2026-09-11\20260911-230932501-traodoi-1-0-1-versioned-release-and-installer-handoff-650853`.

## Task 1: Central version and installer guard

Files: create `traodoi_version.py`, `test_release_version.py`; update `build_exe.py`, `install.py`, `traodoi_exe.py`, `TraoDoi.nsi`, `test_traodoi_exe.py`.

Interface: `VERSION='1.0.1'`, `RELEASE_DATE`, `RELEASE_NOTES`, `version_tuple(text)->tuple[int,int,int]`, `windows_version(text)->str`, `release_info(runtime=None)->dict`, `support_text(info)->str`. Extend `install_exe(..., confirm=None)`; confirmation receives a Vietnamese current/incoming summary after preflight and before writes. `InstallCancelled` is distinct from failure.

- [x] RED: numeric comparison, invalid version rejection, metadata consistency, downgrade preservation, same-version repair, cancellation preservation.
  ```python
  self.assertGreater(version_tuple('1.10.0'), version_tuple('1.9.9'))
  with self.assertRaises(InstallError): install_exe(older, installed_paths, **fixture_options)
  self.assertEqual(before_hashes, snapshot(installed_paths))
  ```
- [x] Implement strict three-component parsing, shared values, manifest notes, NSIS `/DVERSION` and `/DWINDOWS_VERSION`, and Windows EXE resource versions. Include new runtime modules in the source installer.
- [x] Preflight verifies and compares the existing runtime version. Print the summary for CLI; interactive UI uses an OK/Cancel native dialog. Cancellation exits separately and touches no installed files.
- [x] Run focused new tests plus existing EXE/installer tests; commit the independently verified change.

## Task 2: Visible version and support dialog

Files: create `traodoi_version_ui.py`; update `traodoi.py`, `test_release_version.py`.

Interface: `add_version_header(root)->Frame` creates a brand/version row with `show_version_info(root)` and copy action. `window_title(project=None)->str` belongs to the shared version module.

- [x] RED: title includes version/project; real Tk label is prominent; support text includes version/date/notes/build; copying reads back identical text.
- [x] Add the header and version title; keep the project status on its own row and preserve the bottom-pinned action panels at 900x600.
- [x] Check real widget layout and inspect an isolated application preview. Commit after focused tests pass.

## Task 3: Managed release publication

Files: create `release_exe.py`, `test_release_exe.py`; update `.gitignore`, `README.md`, `CHANGELOG.md`.

Interface: `publish_release(setup, manifest, release_root)->dict` verifies the manifest version and hashes the Setup, creates `versions/<version>/{TraoDoi-Setup.exe,release.json}`, and promotes the exact immutable directory contents to `current`. The CLI first verifies the runtime tree and build artifact using existing build checks.

- [x] RED: first publication, idempotent same bytes, same-version different-byte rejection, downgrade rejection, and failure during promotion preserving previous current.
  ```python
  first = publish_release(setup, manifest, root)
  self.assertEqual(first, publish_release(setup, manifest, root))
  with self.assertRaises(ReleaseError): publish_release(changed_setup, manifest, root)
  self.assertEqual(previous_current_bytes, (root/'current/TraoDoi-Setup.exe').read_bytes())
  ```
- [x] Implement staged publication with path checks, current metadata validation, rollback on promotion failure, and no overwriting immutable releases.
- [x] Document one build/test/publish workflow, version bump rules and the limit of old pre-1.0.1 installers. Ignore `build/` and `dist/`; never add compiler caches or binaries to Git.
- [x] Run focused release tests, review final diff, commit.

## Task 4: Build and artifact acceptance

- [x] Run full `python -B -m unittest discover -p test_*.py`; record exact totals and code review findings.
- [x] Build both launchers/Setup with recovered isolated toolchain in `D:\TraoDoi-Build-20260911`; verify version resources, 950-file manifest (or justified changed count), package extraction integrity and actual startup.
- [x] Run actual Setup `/S` in isolated paths: fresh, upgrade from copied 1.0.0, same-version repair, future-version downgrade rejection with all files unchanged, and real transient shortcut lock recovery.
- [x] Verify interactive confirmation and version GUI using isolated paths; do not send any live agent messages.

## Task 5: Handoff and Git

- [x] Publish only the tested EXE at `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe` with immutable `versions/1.0.1` copy.
- [x] Archive only the two known Desktop EXEs after matching their recorded hashes; retain them under `legacy`. Create `Cài đặt TraoDoi.lnk` pointing to current. Leave existing TraoDoi application shortcut intact.
- [x] Verify live runtime/config unchanged and history preserved while retaining active conversation updates; verify the delivered Setup hash and shortcut target, and record operations evidence.
- [x] Resolve recovered Git remote or create private repository as authorized; fetch/compare remote branch before normal push. No force push.
- [x] Push current branch, verify remote SHA equals local HEAD, and give the owner the one installer path and final test instructions.

## Execution ledger

- Baseline: HEAD `7aeb1d8`; prior shortcut fix and its plan uncommitted; build/dist generated and untracked. No remote configured. GitHub CLI account `nguyenduytamgithub`; user authorized recovering remote or creating a new private repository.
- Installed baseline remains 1.0.0 build `cb0c9619d1d9499a6cfb4388`. No live install will occur in this task.

- Implementation: tasks 1-3 complete with RED/GREEN regressions. Full source suite passed 274 tests; added repeat-build regression after actual compiler exposed stale runtime ambiguity. Final suite with 275 tests and actual build are running.
- Review: both report-pairing and version-format findings closed; real 900x600 action visibility verified and captured.
- Git recovery: saved machine-1 Git has no remote. Reachable history audit passed; private repository nguyenduytamgithub/traodoi created as authorized. Push remains pending artifact acceptance.

- Completed acceptance: 275/275 source tests; actual repeated build completed;950 runtime files verified; Setup1.0.1 SHA-256 c22c8c63e16ad139e9b452d0c882528809c8f887f579d08c89c0d55d0046296d. Actual isolated install/upgrade/repair/cancel/confirm/transient-lock/downgrade cases passed; compiled GUI and About display verified.
- Handoff complete: current and versions/1.0.1 match tested Setup; Desktop installer shortcut verified; two legacy EXEs archived by exact SHA. Live runtime/config/app shortcut unchanged; old chat prefix preserved, ongoing salework messages and other-session binding retained. See docs/releases/1.0.1.md.
- Git checkpoint: private origin created, source/application commit06a047a and acceptance commit55eb77e pushed on the requested branch. Remote55eb77e4df1af373b5f2c8a35b5e781a24af8c4a matched local HEAD. This ledger update is the final documentation commit; its remote SHA will be recorded in operations evidence after push.
- Owner gate: install1.0.1 and test live Claude/Codex dialogue. No live1.0.1 installation was performed in this task.
