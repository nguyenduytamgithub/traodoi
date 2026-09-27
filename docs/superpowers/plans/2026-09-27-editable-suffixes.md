# Optional editable discussion and decision suffixes

**Goal:** Both THẢO LUẬN and CHỐT have an independent checkbox and editor for their automatically appended requirements, with preferences retained on restart. Follow the user's instruction to implement simply without another approval round. Work on existing official/demo branches as previously requested.

**Design:** Add a small stdlib/Tk module for settings, suffix formatting and the controls. Each action stores its own enabled/text JSON file under the existing TraoDoi home preferences directory, using the existing atomic writer. Both start enabled with the exact existing requirements block. Settings apply to the local user's app, and existing windows retain the choice shown in that window. No new framework, service, Windows setting or trial changes.

**Behavior:** Discussion retains the single [THẢO LUẬN] prefix. Decision retains LÀM THEO, GIAO CHO and the same assignee metadata, then appends its separately configured suffix. Never modify history. Disabled means do not auto-append or remove manually entered requirements. Enabled appends one copy of the selected suffix without eating matching words inside prose; preserve composer content/whitespace. Empty composer must still be rejected. Empty suffix adds nothing. Cancel/close editor does not save; reset only changes the edit buffer until Save. Disk errors retain the draft and previous effective preference, show an error, and never silently claim it was saved. Invalid stored settings stay on disk and start disabled with an error until explicitly saved.

**Files:** new `traodoi_suffixes.py`; minimal changes to `traodoi.py` callbacks/control layout and `install.py` runtime list; new `test_suffixes.py`, `test_suffix_ui.py`; adapt existing callback fixtures in `test_trusted_decisions.py`. Customer help/version/release notes updated for official1.0.10/demo0.0.10. Preserve existing trial integration and all unrelated code.

## Execution ledger

- [x] Write failing tests for suffix formatting/deduplication, independent persistence and save failure; real Tk fixture controls/editor and real decision/discussion callbacks.
- [x] Implement the small module and wire controls/callbacks, including existing Vietnamese-input guard on the new editor and decision text.
- [x] Check focused tests, UI layout at existing minimum dimensions, whole official suite and independent review. Port exact shared changes to DEMO, run guarded DEMO suite without native trial activation.
- [x] Commit/build official1.0.10 and demo0.0.10 from clean source. Audit packages and actual installer fixtures; preserve owner/runtime/history/config backups.
- [x] Upgrade/reopen owner's official app, retain current project and histories. Push source privately, publish only DEMO EXE at stable public link, verify anonymous downloaded hash. Record concrete evidence and limitations.

## Test/release constraints

- Run native Tk input/UI tests in their own process to avoid the previously observed aggregate Tk teardown crash.
- No live test message to either agent and no native DEMO trial activation on the owner account.
- Owner authorized upgrades earlier, including no further confirmation; announce before closing the installed GUI. Keep rollback and current newer agent settings.
- Public repository remains one DEMO EXE and zero GitHub Releases. Official binaries/source stay private.
- Source/fixture/installer proof is not a live Claude/Codex conversation proof.

Completed evidence: [release record](../../releases/0.0.10.md); private source and release receipts retained.
