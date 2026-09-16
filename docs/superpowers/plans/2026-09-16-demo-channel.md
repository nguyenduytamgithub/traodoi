# Demo channel implementation plan

> Execute sequentially with Superpowers executing-plans; use an isolated demo worktree. The owner approved implementation/publication and requested no further permission questions.

**Goal:** Deliver separate stable public links for DEMO 0.0.3 and official 1.0.3 while keeping code private and the owner's installation intact.

**Architecture:** Existing Python/Tk/NSIS application; private release branches and separate public downloads repositories. No new framework, activation or service.

**Baseline:** Official source `cead629`, app/version 1.0.3, build `b0d0e120e743eeb105437555`, Setup SHA-256 `5b8bd0868786e68c291828a5897462c0d1dae5f09d3ba37c3433ecfb06dd102f`.

## Ledger

- [x] Inspect version/parser, installer numeric downgrade guard, release publisher and existing distribution evidence. Record approved design before code changes.
- [x] 1. Add regression tests to `test_release_exe.py`: reject official promotion into a populated demo root without changing any file, reject the reverse direction, and allow demo 0.0.3 → 0.0.4 with old archive intact. Observe the missing guard, implement in `release_exe.py`, run publisher tests, document branch/root/link mapping in `docs/RELEASING.md`, commit shared tooling.
- [x] 2. Create ignored `.worktrees/demo` on `codex/traodoi-demo`; change only demo identity/UI/Setup copy and customer documentation. Set VERSION=0.0.3, display `DEMO v0.0.3`; preserve technical identities and shortcut. Update existing version/UI tests for deliberate identity changes, run related and full suites, record source diff and commit.
- [x] 3. Build from clean committed demo source using existing Python 3.14/Nuitka 4.2.1/Zig 0.16.0/NSIS 3.12. Store candidate under `D:\TraoDoi-PhatHanh\demo\candidates\0.0.3-r2`; verify manifests, versions, private artifact policy, no trial modules, and source hashes.
- [x] 4. Run exact demo Setup fresh/reinstall, upgrade the same isolated profile to the existing official 1.0.3 Setup, reject reinstalling demo over official. Verify synthetic history/bindings/settings, runtime and shortcut at each stage; compiled demo GUI smoke in a separate synthetic profile. Owner's live app and official release remain unchanged.
- [x] 5. Promote demo using separate local root. Create public demo downloads repository with customer-only files; publish `v0.0.3` Setup/SHA256SUMS/release.json. Update official public README/description to clearly label its own channel; retain all existing release bytes.
- [x] 6. Anonymous download of each channel: HTTP success, expected version metadata, matching SHA-256. Verify source private/download repositories public and remote branch SHAs. Complete docs/evidence ledger and deliver exactly two labelled download links.

## Commands and artifacts

Tests: `D:\TraoDoi-Build-20260911\Python314\python.exe -B -X utf8 -m unittest discover -p test_*.py`. Focused publisher: `-m unittest test_release_exe`; related demo checks: `test_release_version test_community_brand test_traodoi_exe test_release_exe`. Logs go under ignored `.local-test/demo-channel/`.

Use existing `build_exe.py` functions with isolated BUILD_ROOT/DIST_ROOT overrides and clean-source hash capture as in the accepted 1.0.3 build harness. Public demo Setup is a byte-identical named copy of accepted internal `TraoDoi-Setup.exe`; checksum file must name the public filename. The internal runtime product remains TraoDoi.

Exact Setup acceptance uses USERPROFILE/LOCALAPPDATA/TRAODOI_HOME/TRAODOI_DESKTOP pointed under the candidate's synthetic profile directory; no real agent sessions. `0.0.3 → 1.0.3` must keep protected hashes. Official → demo rejection must preserve both the installed manifest and those files.

## Completion evidence

Completed 2026-09-16. Final demo source `06ef7e640857edc399c0550b74c97f18e7da214c`, build `a92645b0a326e117c9b46c96`; final full suite 303 tests / 116.865s OK, focused review checks 91 OK, official publisher 12 OK. All four independent review findings closed.

Exact final Setup passed fresh/reinstall/demo-to-official upgrade/official-to-demo rejection/second fresh profile. Four protected synthetic files unchanged; compiled demo GUI opened and closed normally. Owner's official runtime953 files and existing Setup remain byte-identical.

Demo public v0.0.3 published 15:32 +07 in its own repository. Both channels' three assets downloaded anonymously at15:33 +07 with matching hashes and distinct version metadata. Private source branches pushed; public repositories contain customer files only. Detailed evidence and limitations: [0.0.3 release](../../releases/0.0.3.md). Final documentation commits do not change compiled sources.

No pending implementation or publication work. Keep the demo worktree/branch for later feedback; do not merge its channel identity into the official branch.
