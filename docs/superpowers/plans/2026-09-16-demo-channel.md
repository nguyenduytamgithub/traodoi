# Demo channel implementation plan

> Execute sequentially with Superpowers executing-plans; use an isolated demo worktree. The owner approved implementation/publication and requested no further permission questions.

**Goal:** Deliver separate stable public links for DEMO 0.0.3 and official 1.0.3 while keeping code private and the owner's installation intact.

**Architecture:** Existing Python/Tk/NSIS application; private release branches and separate public downloads repositories. No new framework, activation or service.

**Baseline:** Official source `cead629`, app/version 1.0.3, build `b0d0e120e743eeb105437555`, Setup SHA-256 `5b8bd0868786e68c291828a5897462c0d1dae5f09d3ba37c3433ecfb06dd102f`.

## Ledger

- [x] Inspect version/parser, installer numeric downgrade guard, release publisher and existing distribution evidence. Record approved design before code changes.
- [x] 1. Add regression tests to `test_release_exe.py`: reject official promotion into a populated demo root without changing any file, reject the reverse direction, and allow demo 0.0.3 → 0.0.4 with old archive intact. Observe the missing guard, implement in `release_exe.py`, run publisher tests, document branch/root/link mapping in `docs/RELEASING.md`, commit shared tooling.
- [x] 2. Create ignored `.worktrees/demo` on `codex/traodoi-demo`; change only demo identity/UI/Setup copy and customer documentation. Set VERSION=0.0.3, display `DEMO v0.0.3`; preserve technical identities and shortcut. Update existing version/UI tests for deliberate identity changes, run related and full suites, record source diff and commit.
- [ ] 3. Build from clean committed demo source using existing Python 3.14/Nuitka 4.2.1/Zig 0.16.0/NSIS 3.12. Store candidate under `D:\TraoDoi-PhatHanh\demo\candidates\0.0.3`; verify manifests, versions, private artifact policy, no trial modules, and source hashes.
- [ ] 4. Run exact demo Setup fresh/reinstall, upgrade the same isolated profile to the existing official 1.0.3 Setup, reject reinstalling demo over official. Verify synthetic history/bindings/settings, runtime and shortcut at each stage; compiled demo GUI smoke in a separate synthetic profile. Owner's live app and official release remain unchanged.
- [ ] 5. Promote demo using separate local root. Create public demo downloads repository with customer-only files; publish `v0.0.3` Setup/SHA256SUMS/release.json. Update official public README/description to clearly label its own channel; retain all existing release bytes.
- [ ] 6. Anonymous download of each channel: HTTP success, expected version metadata, matching SHA-256. Verify source private/download repositories public and remote branch SHAs. Complete docs/evidence ledger and deliver exactly two labelled download links.

## Commands and artifacts

Tests: `D:\TraoDoi-Build-20260911\Python314\python.exe -B -X utf8 -m unittest discover -p test_*.py`. Focused publisher: `-m unittest test_release_exe`; related demo checks: `test_release_version test_community_brand test_traodoi_exe test_release_exe`. Logs go under ignored `.local-test/demo-channel/`.

Use existing `build_exe.py` functions with isolated BUILD_ROOT/DIST_ROOT overrides and clean-source hash capture as in the accepted 1.0.3 build harness. Public demo Setup is a byte-identical named copy of accepted internal `TraoDoi-Setup.exe`; checksum file must name the public filename. The internal runtime product remains TraoDoi.

Exact Setup acceptance uses USERPROFILE/LOCALAPPDATA/TRAODOI_HOME/TRAODOI_DESKTOP pointed under the candidate's synthetic profile directory; no real agent sessions. `0.0.3 → 1.0.3` must keep protected hashes. Official → demo rejection must preserve both the installed manifest and those files.

## Progress / next action

Publisher guard red/green verified: 11 tests pass. Demo identity native UI/metadata tests updated; full suite 302 tests passed in 104.214s. Initial focused command used a nonexistent test_install name and one old metadata expectation; evidence retained, corrected before the full discovery pass. Core app/protocol/Unicode/installer code unchanged. Official live runtime baseline verified 953 files, build b0d0e120e743eeb105437555 and official Setup hash unchanged. Independent review found an archive-only publication edge case plus channel wording issues. Added a failing regression, then validated the archive guard and labelled installer dialog: 91 related tests pass (11.740s); official publisher tests 12 pass. Customer publish instructions and generic in-app help corrected. First candidate 1f4a2599547ae75cf6763413 passed all five actual Setup steps but will not be published; rebuild reviewed source into candidates/0.0.3-r2 and repeat acceptance. First build attempt lacked recovered PYTHONPATH; logs retained, using existing pinned tool packages with no installation.
