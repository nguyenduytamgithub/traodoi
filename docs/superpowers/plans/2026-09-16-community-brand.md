# ClaudeGPT community release implementation plan

> Execution: sequential implementation using Superpowers executing-plans; bounded independent read-only review when useful. The owner approved the design scope and execution; no additional permission round is required for the listed work.

**Goal:** Ship ClaudeGPT - MÃI LÀ ANH EM 1.0.3 from stable TraoDoi with author/help/contact information and no trial licensing, preserving working data and rollback.

**Architecture:** Retain existing Python/Tk/NSIS delivery. Add `traodoi_brand.py` and `traodoi_help.py`; extend `traodoi_version_ui.py`. No framework, service, crypto or protocol changes.

**Baseline:** current branch `codex/traodoi-thin-v1`, clean `ad18a7b`; installed 1.0.2 build `566ff2409702db114034bc56`. Work in the owner's requested current branch; builds, installer acceptance profiles and runtime probes stay isolated from the live app/home.

## Ledger

- [x] Inspect current source and offline-trial design/implementation; identify license coupling and stable fixes missing from the old branch.
- [x] Record approved design, detailed execution order and rollback before editing implementation.
- [x] 1. Baseline full suite; regression tests for display identity/UI/shortcut migration/package boundaries; observe expected failures.
- [x] 2. Implement minimal branding, About/Help, metadata, safe shortcut migration and customer documents. Keep technical identities unchanged.
- [x] 3. Full suite, focused native UI/Unicode checks and independent review; fix only findings in scope.
- [x] 4. Build candidate 1.0.3 with existing pinned tools. Verify launchers, PE metadata, included modules, privacy checks, notices and manifest.
- [x] 5. Exercise exact Setup in isolated profile: fresh, upgrade from 1.0.2, rerun, downgrade rejection; verify existing history/bindings/settings and safe shortcut behavior. Native compiled UI smoke.
- [x] 6. Record Windows operation; snapshot verified live runtime and durable user data, close app normally, install exact accepted Setup, verify and reopen same project. Owner explicitly authorized closing/upgrading without further draft questions after screen reading failed. Restore runtime/shortcut if necessary without overwriting history.
- [x] 7. Promote current release, retain 1.0.2 rollback, update evidence/docs, commit and push current source branch; compare remote SHA.
- [x] 8. Publish public downloads repository with customer docs and release assets only; verify downloaded Setup hash. Keep source private. Operation evidence and recovery instructions retained for final journal closure.

## Implementation and verification details

### 1-2: source changes

- `traodoi_brand.py`: constants `DISPLAY_NAME`, `PUBLISHER`, `PUBLISHER_LINE`, `COPYRIGHT`, `CONTACT_URL`, `CONTACT_LABEL`, purpose text. No imports or initialization side effects.
- `traodoi_help.py`: Unicode static help, no 48-hour/key instructions. Mirror installation guidance in `docs/CAI-DAT.md` and `docs/HUONG-DAN.md`.
- `traodoi_version.py`: 1.0.3/date/release notes; use display name in window/support text. Keep manifest product checking `TraoDoi`.
- `traodoi_version_ui.py`: extend `show_version_info`; add `show_help`; keep return API from `add_version_header` compatible by returning the action frame. Test minimum 900x600 and larger layouts, no grab/extra mainloop/timer, and existing root usable after closing dialogs.
- `install.py`: source payload includes current Unicode module and new static/UI modules; branded shortcut; exact owned-legacy migration after successful new shortcut save. Test owned, foreign, changed and locked legacy links, preserved backup and repeated runs.
- `build_exe.py`, `TraoDoi.nsi`, `traodoi_exe.py`: display metadata only, customer-document allowlist, exclude trial modules/tools, keep version and technical launcher identities. Require real packaged-module inspection.
- `test_community_brand.py`: layout, lifecycle, side effects, contact fallback, shortcut migration and customer-only build contract. Existing `test_release_version.py` assertions updated only where the approved visible name changes. No weakened protocol/Unicode assertions.
- `THIRD-PARTY-NOTICES.txt`: reuse upstream notice text only for actual shipped Python/Tcl/Tk/runtime components, document exact sources/versions. Do not bring crypto runtime into this release.

Run tests with `D:\TraoDoi-Build-20260911\Python314\python.exe -B -X utf8 -m unittest discover -p test_*.py`. Save logs under ignored `.local-test/community-brand/`; preserve failed runs. Never run old machine-changing acceptance scripts.

### 3-5: candidate

Use existing Nuitka 4.2.1 / Zig 0.16.0 / NSIS 3.12. Keep candidate in `D:\TraoDoi-PhatHanh\candidates\1.0.3`. Record source SHA/hashes, Setup SHA/size, runtime build/manifest hashes, compilation report and exact acceptance outputs. Synthetic projects have no live agent bindings, so smoke tests do not send messages to real agents.

Reject before promotion on any metadata/manifest/privacy/Unicode/installer preservation failure. Do not replace 1.0.2 `current` until verified.

### 6-8: delivery and recovery

Operations ledger holds baseline/after hashes, backups and recovery steps. Desktop branded shortcut targets the same installed GUI with the same real `--home`. Preserve custom shortcuts. Setup must exit 0; every runtime file must match manifest; real threads and bindings remain unchanged across install. Display-only changes must not rewrite Claude/Codex config. Retain latest history during recovery, restoring only runtime/owned shortcut.

Public repository contains a concise Vietnamese README, install/use guides and matching dependency notices. Release `v1.0.3` contains `TraoDoi-Setup.exe`, SHA-256, and public release metadata. Use the stable latest-download URL; do not upload the private source, internal plans, test logs, user data or owner tools. Verify public visibility only for the new downloads repository and retain private visibility for source.

## Completion evidence

2026-09-16: baseline 291 tests passed (98.381s); nine new tests failed before implementation. Full suite after implementation: 300 tests passed (104.106s). Independent read-only review found one customer prerequisite wording issue; corrected to Claude Code plus Codex; final focused suite 16 tests passed (4.377s).

Built from `569beb8348dc764877762e75995dc460c145d8c9`, build `b0d0e120e743eeb105437555`. Exact Setup passed isolated fresh/upgrade/reinstall/downgrade-rejection acceptance. Installed at 14:08 +07; all 953 runtime files verified, seven real history files plus bindings/configurations/selected work unchanged. Reopened the same `salework-auto` project. Promoted `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe`; retained verified 1.0.2 rollback.

Implementation commit pushed and remote SHA matched on `codex/traodoi-thin-v1`. Public downloads release `nguyenduytamgithub/traodoi-download` / `v1.0.3` published at 14:16 +07; all three assets downloaded without authentication at 14:17 and matched accepted hashes. Private source visibility and public downloads visibility verified. Final documentation commits do not change compiled sources.

Full evidence and limitations: [release acceptance](../../releases/1.0.3.md). Logs: `.local-test/community-brand/`. Operation: `20260916-135259389-release-claudegpt-community-branding-without-trial-licensing-294c8a`. No further implementation work; physical typing/live dialogue on another user's machine remains a user acceptance step, not a claimed automated result.
