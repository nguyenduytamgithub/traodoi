# Vietnamese input investigation and conditional repair plan

> For agentic workers: use systematic debugging and verification-before-completion; execute the approved handoff inline. Keep this ledger current across context compaction.

**Goal:** Reproduce Vietnamese input corruption and repair only a demonstrated cause; otherwise deliver an isolated comparison experiment and report the evidence gap.

**Architecture:** Preserve the existing Tkinter/runtime and all protocol paths. Minimal physical typing reproduced corruption without refresh/Return. The candidate preserves Unicode WM_CHAR at the native window boundary, gated by the chat focus; other suspected paths remain unchanged.

**Tech stack:** Python, Tk 8.6, current Nuitka/Windows runtime, UniKey Telex, Computer Use native key input.

## Final installation update

Owner confirmed correct physical Vietnamese typing on the portable EXE, requested installation, then authorized closure/reopen. Exact Setup succeeded after gracefully closing old/trial GUI windows: exit0 at16:32:16. Installed1.0.2 build566ff2409702db114034bc56 verifies950files; all5history files, bindings and Claude/Codex configuration remain byte-identical. Desktop shortcut uses the real home. GUI PID54792 reopened salework-auto with the same selected channel. Local current release promoted to1.0.2;1.0.1 archive retained. Operation20260913-161246398-install-accepted-traodoi-1-0-2-preserving-real-history-98f1f3 holds backup/receipts/recovery. This later direct installation authorization supersedes the initial no-install scope below.

## Scope and starting state

- Approved handoff: `C:\Users\Admin\.traodoi\handoffs\20260913-vi-input-scope.md`, read completely.
- Start: clean `codex/traodoi-thin-v1`, HEAD `a94edaca37e05871beca23033e3340ec478dbfde`; retain this branch as previously authorized.
- User confirms UniKey Telex and corruption visible before sending.
- Installed GUI PID52768: `C:\Users\Admin\AppData\Local\TraoDoi\app\TraoDoi-GUI.exe`, window `TraoDoi v1.0.1 — salework-auto`. UniKey PID36528, executable under `unikey43RC5-200929-win64`.
- Evidence/fixtures go in ignored `build/vi-input/`; no live join/bind/cursor/channel writes, external wakes, Salework actions, install or restart of the live GUI. Do not read or rewrite the live draft.
- Framework/runtime upgrade and text normalization are outside scope. Closed chat remains locked even while focused. Generated protocol snapshots and history remain untouched.

## Tasks

- [x] Read full handoff, refresh CodeGraph, locate input/send/refresh/state control paths, confirm actual running process and user input method.
- [x] Verify all 950 installed manifest hashes and actual loaded DLLs; identify matching build interpreter. Baseline identity in ignored `build/vi-input/baseline.json`.
- [x] Open installed baseline in isolated home/project; obtain owner physical typing on the matching minimal Tk runtime. Preserve screenshots and exact code points. Tool-driven physical typing unavailable; no substitute claim from injected text.
- [x] Minimal Tk without refresh/Return reproduces the same symptoms. Narrow to the CP1258 decoding boundary; do not implement speculative refresh/Return changes. First Text-only hook missed delivery; root-inclusive owner A/B remains pending.
- [x] Add message-level regression for replacement, combining/surrogate preservation, focus isolation, disabled/reopened draft, callback lifetime and real Shift+Return state on the test thread. Add real GUI source round trip comparing expected/widget/payload/JSONL and one send.
- [x] Owner confirmed physical Telex displays correctly on candidate EXE and authorized installation. Root A/B superseded. Remaining manual subcases (long typing/editing/paste/send) are recorded as unconfirmed, not fabricated passes; native/source regressions cover the touched contracts.
- [x] Full repository discovery: 291 tests PASS, 227.954s, exit 0 (`regression-all-final.log`). Initial version fixtures/fake GUI native boundary failures corrected. Old layout fixture left a Tcl timer; isolated layout+input reproduced the warning, then fixture cleanup was fixed. Final 28 related tests PASS with no background Tcl errors (`regression-acceptance-final.log`). No further product change.
- [x] Independent review: no remaining findings after final 28-case receipt. Build candidate 1.0.2 from cfd9f90173d97725c0e7a5447305685064ed79d3; build 566ff2409702db114034bc56; CLI/GUI verified, 950 hashes match. Portable GUI smoke passed; physical typing remains owner acceptance.
- [x] Record source/version/build/hash, isolated smoke results, rollback steps and owner test instructions. Source/tests pushed on existing branch (`cfd9f90`); documentation follows on the same branch. No promotion or installation. Owner physical typing remains the only open acceptance task above.

## Evidence notes

- Initial CUA surface did not provide native control. The separate Computer Use `@oai/sky` entry point was discovered and its `list_windows` succeeded; therefore native key testing is available. Earlier tentative unavailability statement was corrected immediately.
- Registry snapshot at `HKCU\Software\PKLong\UniKey` is saved configuration only, not proof of the currently active typing mode. User confirms Telex; verify actual transformation in the isolated input surface before attributing native results.
- Loaded DLLs for real GUI PID52768 are Python3.14.5 and Tk/Tcl8.6.15. All950 manifest hashes passed. Relocated interpreter `D:\TraoDoi-Build-20260911\Python314\python.exe` has identical Tk/Tcl DLL hashes. Its former venv entrypoint is stale; use the relocated base interpreter and process-local PYTHONPATH for existing Nuitka4.2.1/zig0.16.0 packages.
- Computer Use window inventory/accessibility works, but screenshots fail `SetIsBorderRequired: 0x80004002`, and clicking fails `coordinate input geometry is unavailable`. No synthetic native typing occurred. Owner performs the clearly labeled disposable typing trials; sample logs are local only.
- Owner typed the sample into `VI-INPUT-MINIMAL` and confirmed corruption before sending; attached screenshot corroborates `đă, gơ, th́, ḱ, rất ḱ lạ`. `minimal-events.jsonl` preserves exact widget code points and Tk key events. No TraoDoi refresh or Return-to-send exists in that fixture. This demonstrates the corruption does not require either suspected GUI path; do not patch them speculatively.
- Exact signature: U+00E3 (ã) decoded as CP1258 is U+0103 (ă); U+00F5 (õ) becomes U+01A1 (ơ); U+00EC (ì) becomes U+0301 (acute). Tk8.6.15 `win/tkWinX.c` standalone WM_CHAR branch treats values<256 as bytes; `win/tkWinKey.c::TkpGetString` decodes those through keyInputEncoding. Microsoft specifies WM_CHAR on Unicode windows carries UTF-16 code units.
- First A/B candidate hooked only each Text HWND; both typed trials failed. The hook recorded no WM_CHAR messages, so it was at the wrong native delivery point. Preserve `winchar-events.jsonl`; do not claim this candidate succeeded. Current root-inclusive A/B probe also watches the toplevel handles, gates forwarding by focused Text, and logs raw native code points (`winchar-root-events.jsonl`). Owner result pending.
- `test_traodoi_input.py` first needed mapped/focused disposable windows and real keydown/up for Backspace/Return (WM_CHAR control characters alone are a different test input). Valid red log `regression-red-valid-keys.log`:5 failures show the exact expected corruption,1 combining/surrogate pass. Candidate module preserving Unicode at the native window boundary passes6 cases (`regression-candidate.log`). This is message-level regression, not owner live typing acceptance.
- General refresh/Return diagnostic tool was not implemented once the minimal native typing reproduction narrowed the cause; its temporary unimplemented test scaffold was removed. Source candidate is now 1.0.2; installed/stable 1.0.1 remains unchanged.
- Real GUI round-trip fixture initially selected the decision Text because both fields have width=1. Selecting the composer through its chat LabelFrame corrected the fixture; no corresponding product lifecycle defect was found. Nine native cases and this source GUI round trip pass (`regression-native-final.log`); full discovery records final cleanup and release fixture changes.
- Independent review in `build/vi-input/review-findings.md` closed callback teardown/partial-install coverage, focus routing and actual Shift+Return test gaps. No new source finding. Review is not physical typing acceptance.
- Candidate in `D:\TraoDoi-PhatHanh\candidates\1.0.2`; `THU-GO-TIENG-VIET.lnk` opens runtime GUI with isolated test-data and project. GUI PID66920 opened successfully, no view error at check, both sessions null. Installed PID52768 and current/archived 1.0.1 unchanged. Setup built/verified but not executed as installation. Full identity and hashes in diagnosis and candidate source-build.json.
- Root-inclusive A/B received no owner typing before packaging. It is superseded by the direct portable EXE acceptance step; do not claim a successful physical trial. Minimal/first A/B evidence retained in ignored logs.
