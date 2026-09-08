# Product package evidence — 2026-09-08

The offline-runtime package has been built, internally verified, and passed real
standard-account A/B installation/reinstallation. Final Claude review is pending.
This record does not claim interactive Setup, upgrades or Claude/Codex integration
were exercised with this package.

## Saved results

| Check | Recorded result | Evidence |
|---|---|---|
| Full source suite | **540 tests, 100.612 s, OK** | `.local-test/final-product-suite-green.log` |
| Latest scoped packaging regression run | **72 tests, 0.946 s, OK** | Root's recorded run after the narrow privacy-scanner change; separate from the 540-test log |
| Compiled CLI internal verifier | `TraoDoi.exe --exe-verify-runtime`: **exit 0** | Successful checked-subprocess sequence in `.local-test/product-package-build.log` |
| Compiled GUI internal verifier | `TraoDoi-GUI.exe --exe-verify-runtime`: **exit 0** | Same build log; this is not a GUI interaction test |
| Setup compilation | NSIS 3.12 `/WX /INPUTCHARSET UTF8`: **exit 0** | Same build log and `.local-test/product-package.json`; this is compiler success, not an installed-Setup result |

The source suite uses injected access/state for protocol tests; native fixture
tests are identified separately below. The 72-test run does not imply a second
full-suite run after the scanner change.

| Saved file | SHA-256 |
|---|---|
| Full 540-test log | `6f111b8a367782f4e10a9e555619c672d2017c90ca86b28b6c5b5d402bd4304f` |
| Package build log | `4338c274e7c154d4a2c6d69398ae82578a8fdc9a9f2b192a857c6446079f9561` |
| Package JSON receipt | `f6b6271296f173710a166969741d3dc91d0720fc3c66b2e293213de60f90382a` |

## Artifact identity

- Build ID: `3d2f1119652159ca5e67c4df`; runtime manifest covers **955 files**.
- Setup: `dist/exe/TraoDoi-Setup.exe`, **14,142,749 bytes**,
  SHA-256 `29b5433cba46e3807c9985906cb95edb2d2c86bb3a99ea07e120fd4b41162849`.
- CLI SHA-256: `548231a99026e0ae67c7b352eed83091daa4ddb8b116b7b37a9bd16724784d23`.
- GUI SHA-256: `e927a8906d762410017097d7f532d0af2267c81b1004ebfdbf37fca84ffdcae8`.
- Manifest SHA-256: `f6b5bfcd67f45dcc959296c9e73f76a9ef35949e89fc77251ae10a7197e9b31e`.

Read-only PE metadata inspection of all three executables confirms product name
`ClaudeGPT - MÃI LÀ ANH EM`, company `NDT`, file version `1.0.0.0` and copyright
`© 2026 NDT — cho các phần do NDT phát triển.` CLI/GUI descriptions equal the
display name; Setup's description adds `Setup`. Technical filenames, manifest
product `TraoDoi`, app/home paths and `TRAODOI_*` protocol names remain unchanged.
The NSIS console log's lossy display of some Vietnamese text is not used as
Unicode UI proof; this record reports the actual PE resource strings above.

## Privacy scan and notices

There is one exact upstream-wheel scan exception: runtime-relative
`cryptography/hazmat/bindings/_rust.pyd`, SHA-256
`813b101f70efb79c388239ce82ac891e195a1e19eeaeb43c32d9bf425e7b51b8`
(9,907,712 bytes). Only for that path **and** whole-file hash, the ASCII prefix
`C:\Users\runneradmin\.cargo\registry\src\index.crates.io-1949cf8c6b5b557f\`
is removed from the temporary scan input. The shipped wheel bytes and manifest
are unchanged. Every remaining path/thread/private-PEM check still runs; there
is no generic `C:\Users` exemption. Regression tests in `test_packaging_brand.py`
cover changed bytes, wrong relative path, appended private data and continued
checks after normalization.

`CAI-DAT.md` and `THIRD-PARTY-NOTICES.txt` are inside the manifest/runtime/Setup
and copied beside Setup. Owner instructions, issuer, private keys and source-only
test helpers are outside the customer allowlist. The completed CLI report has
419 module entries, external distributions `cffi` and `cryptography`, and no
pycparser, issuer or `test_*` modules.

Notice SHA-256:
`60661285c6e3ce675e6b4cbc0e2ed3494f1f3288cf2aa3409ecda864448d53ef`.
[Notice inventory](2026-09-08-third-party-notice-inventory.json) records exact
versions, primary archive URLs, hashes and selected permissions: 39 Rust SBOM
entries, including seven internal cryptography components and 32 registry
crates; 61 reproduced license/notice texts verified against those archives.
It also records local licenses, both OpenSSL 3.0.20/4.0.1, and conservatively
includes build-only Rust entries. `self_cell` uses its Apache-2.0 alternative.
The customer notice additionally contains zlib and Nuitka runtime permissions.
This is a dependency/notice inventory, not an exhaustive legal review.

## Original plan §6 coverage

The [decision](../plans/2026-09-08-offline-trial-decision.md) supersedes the
original sleep wording: sleep/hibernate time is excluded. In this table **S**
means source tests with injected clock/state, **N** means native Windows/Tk
fixtures or earlier standalone probes, and **P** means this compiled package.
Named tests below are existing tests, not new runs made for this document.

Aliases: **M** = `test_trial_meter.MeterTests`; **L** =
`test_traodoi_license.LedgerTests`; **I** = `test_traodoi_license.IdentityTests`;
**R** = `test_traodoi_runtime.RuntimeTests`; **E** =
`test_traodoi_exe.ExeInstallTransactionTests`.

| Plan case(s) | Existing named test/evidence and boundary |
|---|---|
| Open 2 h, closed 10 h, open 3 h | **S** M.`test_open_two_hours_close_ten_open_three_totals_five`; injected time, not a 15-hour observation. |
| Idle/minimized 2 h; Help opens/closes | **S** M.`test_idle_minimized_and_help_have_no_activity_gate`; `GuiLicenseTests.test_only_root_destroy_closes_and_cancels_timer_once` in `test_traodoi_gui_license.py`. |
| Two simultaneous 2-hour windows; A 0–20/B 10–30; A closes while B remains | **S** M.`test_two_simultaneous_windows_two_hours_count_two`, `test_overlapping_windows_count_union_once`, `test_final_close_persists_while_lifetime_is_still_held`. |
| Sleep/hibernate while open | **S** M.`test_sleep_excluded_by_injected_awake_clock`; **N** [sleep evidence](2026-09-08-sleep-evidence.md): 63,460.2264 ms excluded, 12,525 ms awake union. Original runner remains failed for its late participant assertion; no claim of exact S3 or a 20-second wake. |
| Closed across reboot | **S** M.`test_reboot_reanchors_with_lower_or_higher_new_uptime`; **N** [reboot evidence](2026-09-08-reboot-evidence.md), earlier standalone probe, not this package. |
| PID reuse / old instance identity | **S** `LifetimeTests.test_nonce_generation_collision_cannot_recreate_or_adopt` in `test_traodoi_lifetime.py`; **N** `NativeLifetimeTests.test_genuine_child_owned_then_crash_retained_object_abandoned_then_missing` and [A/B mutex evidence](2026-09-08-mutex-evidence.md). Unique mutex lifetime replaces PID identity; no forced PID-reuse experiment is claimed. |
| System clock changes | Trial meter consumes awake time, not UTC; **S** M.`test_clock_rollback_with_any_live_window_blocks_without_write` rejects an invalid decreasing awake clock. No live OS wall-clock change test is claimed. |
| 172,799,999 ms + 1 ms | **S** M.`test_at_threshold_latches_and_never_overflows`; R.`test_gate_checks_threshold_before_user_callback`. |
| Reinstall/upgrade/display rename preserve state | **S** L.`test_reinstall_and_new_adapter_keep_47_hours_and_expiry`; E.`test_same_build_rerun_is_idempotent_and_new_build_updates` uses temporary payloads and mocked subprocesses. **P** actual A/B install/reinstall passed below; no separate old-version upgrade claim. |
| One copy missing | **S** L.`test_missing_either_copy_recovers_same_ledger_without_reset`. |
| Schema/DPAPI/write failures | **S** L.`test_denied_corrupt_wrong_type_and_unknown_schema_never_enroll`, `test_uncertain_shared_write_with_unreadable_readback_keeps_mirror`; **N** `WindowsAdapterNativeFixtureTests.test_machine_dpapi_roundtrip_invalid_ciphertext_and_unbiased_clock` in `test_traodoi_windows.py`. |
| Shared/mirror usage differs | **S** L.`test_newer_whole_checkpoint_wins_including_anchor_and_members`, `test_conflicting_copies_preserve_bytes_and_max_usage_diagnostic`, `test_committed_shared_and_failed_mirror_returns_pending_not_rollback`. |
| Second Windows account | Earlier DPAPI/lock/mutex probes are component evidence, including [main-machine preflight](2026-09-08-main-machine-preflight.md). **P** fresh A/B Setup and shared product-state acceptance passed below. |
| Missing/sample UUID; MachineGuid errors | **S** I.`test_both_sources_invalid_fail_instead_of_shared_default_id`, `test_registered_source_cannot_fallback_after_loss_or_change`, `test_registered_fallback_does_not_switch_when_uuid_later_appears`. |
| Wrong-machine/tampered key | **S**, real crypto operations with ephemeral keys: `KeyTests.test_wrong_product_or_device_is_rejected_even_if_signed`, `test_tampered_payload_wrong_signature_and_wrong_trusted_key_are_rejected` in `test_traodoi_keys.py`. |
| Reimport old key | **S** R.`test_reimport_same_key_never_adds_duration_or_changes_epoch`. |
| Expired while agent still reports | **S** `AccessHandlerTests.test_unread_preexpiry_assignment_delivers_after_expiry_and_reports_after_close`, `test_late_execution_done_enables_only_exact_current_review` in `test_traodoi_access.py`. Native Tk fixture with injected runtime: `NativeViewLicenseTests.test_expired_view_keeps_history_help_activation_close_but_blocks_new_work`. No packaged live-agent acceptance claimed. |
| Setup fails midway | **S** E.`test_failure_after_promotion_keeps_recoverable_state_and_rerun_finishes`; temporary fixture transaction, not a real failed Setup installation. |
| Unicode/spaces in paths | **S** `ExeShortcutTests.test_exe_shortcut_round_trips_unicode_target_and_arguments` now mocks PowerShell; E fixture paths contain Vietnamese/spaces. **P** PE metadata verified; interactive shortcut/agent integration still pending. |

## Actual package acceptance

The first precheck stopped before creating accounts because the acceptance stage
inherited broad write rights. Only that exact test stage was changed to a
protected ACL: SYSTEM/Administrators full control, Users read/execute. The
harness mask also incorrectly included READ_CONTROL; its corrected `0x000D0156`
allows RX and rejects all eight write/delete/ownership rights in pure tests.

The first actor run (`product-run-84c261859ba940f19c0e46dc13589818`) failed:
both actors timed out waiting for Setup. Its receipt SHA-256 is
`48d6db9ac530bf9cec0be0996fa3946f54186d0b00126d0412d38cf86d3a00a3`.
The harness had passed quoted `"/S"`; NSIS 3.12 recognizes only a raw `/S`
followed by a space or NUL, so the installer took its interactive path.
This explains the waiting behavior; no live dialog capture is claimed.
The exact `/S` token is now unquoted, with all path handling preserved.
The source regression was red first; 41 pure/offline harness checks now pass.
The failed run removed both tasks/accounts/batch rights; loaded profiles were
deferred. It produced no GUI/counter acceptance and is not counted as a pass.
The compiled product and package hashes did not change for either harness fix.

The next run (`9752b9dcd8dd47ccb38214fc5d0abf1f`) installed Setup, verified
the manifest and ran CLI help with exit 0 for both actual standard accounts.
It stopped when the harness rejected an initial GUI process-identity observation.
The rejected field was not recorded, so a null image path was a hypothesis,
not an observed fact. The child now preserves invalid primitive observations
and retries only a missing image on the same retained, otherwise valid process.
The GUI had accrued 5,046 ms before forced test cleanup. That product state
was preserved and its exact blob hash pinned for subsequent acceptance.

Run `71e750b2330e4ba19af3d96b86502793` reached real GUI overlap and normal A
closure. Its four valid continuously-open snapshots had used time
6,241 → 16,302 → 18,436 → 21,330 ms and the identical
`last_awake_ms - used_ms = 7,407,956`, demonstrating once-only accumulation.
The harness nevertheless failed its arbitrary minimum: a seven-second wall wait
saw only 2,894 ms between persisted checkpoints, below its 3,000 ms assertion,
while both actual deltas matched exactly. Its first one-member sample also
mistook the old stale member for fresh A enrollment. The revised readiness
requires a fresh revision/member and waits, bounded to 30 seconds, for an actual
five-second continuation checkpoint. These failures are retained as failed runs;
they do not supply reinstall acceptance. No product binary or ledger was patched.

Final run `product-run-587648e561c348a8a13d733c9b8eca9d`: **PASS**, operator
transport exit 0, `success=true`, `cleanup_ok=true`, `failure=null`.
Its copied receipt is at `.local-test/product/` under that run directory,
SHA-256 `df749a1b2c82a42a907dbf6aaf33ab570ee356b62995bbff18a9392875debfdc`.
An independent read-only audit checked 55 JSON records, all 16 child command
exits (all 0), exact package/helper identities and matching saved state snapshots.

The two genuine standard accounts had distinct SID suffixes 1035/1036. Each ran
real Setup, installed manifest verification and CLI help, real GUI startup and
normal WM_CLOSE, the same Setup again, repeated verification/help, and CLI list.
Both were password-logon tasks in Session 0. Codex PATH discovery used an inert
fixture, not a real agent exchange.

| Snapshot | Members | Used ms | Awake ms |
|---|---:|---:|---:|
| Retained state before opening | 1 stale | 26,361 | 7,434,317 |
| Fresh A enrolled | 1 | 26,381 | 7,876,591 |
| A+B overlap | 2 | 28,125 | 7,878,335 |
| Later overlap | 2 | 38,177 | 7,888,387 |
| A closed, B remains | 1 | 40,304 | 7,890,514 |
| B continues | 1 | 48,230 | 7,898,440 |
| Both normally closed | 0 | 48,342 | 7,898,552 |
| Both reinstalled; CLI list completed | 0 | 48,342 | 7,898,552 |

The stale member was gone before the first accepted sample. Every continuously
open sample has `awake - used = 7,850,210`; B alone adds exactly 7,926 ms.
Total added usage is 21,981 ms. Closing/reinstalling preserves the exact shared
blob `29bf480c642a84713ac394328bd1ed43ca837badc982f3e4761c9dad1482bf0b`.
Each account's own mirror is also byte-identical before/after reinstall; they
are not identical to each other (A's last own checkpoint is 40,304 ms, B's 48,342).
Ledger/device identity stays unchanged. No activation or counter seeding occurred.

All owned tasks, accounts and temporary batch rights were removed. The two final
profiles, plus nine from earlier component/failed attempts, remain Windows-loaded.
A guarded cleanup pass on 2026-09-08 11:53:21 UTC found all 11 still loaded,
removed none and reported `complete=false`, `deferred_count=11`, `failure=null`.
It preserves exact names/SIDs/paths in `.local-test/product/cleanup-pending-profiles.ps1`.
The main console currently reports an active Admin session; an optional restart
for profile cleanup awaits the owner's choice. This deferral does not reset the
retained product ledger. It is not a claim that every test profile was deleted.

- Interactive Setup/upgrade/Claude-Codex integration claims require their own
  explicit evidence; they are not supplied by the internal verifier.
- Final counterpart **Claude review: pending**. Codex spec/quality reviews and
  green automated tests do not substitute for that review.

The original generated execution-report command was used once after these
checks. It exited 0 and saved `from=codex decision=22 status=done` at
2026-09-08T18:57:09+07:00 in the existing owner work item. This is an execution
report receipt, not evidence that Claude has already reviewed the work.
