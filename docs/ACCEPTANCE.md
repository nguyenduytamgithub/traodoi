# TraoDoi connected bridge acceptance

Acceptance was executed 2026-09-04 on Windows with Python 3.14. “Automated”
means the named regression ran against a disposable runtime. After independent
review approval, the reviewed checkout was installed, relaunched and exercised
once through the real Codex queue. No campaign, Playwright or Firebase code was
invoked.

## T01–T14 matrix

| ID | Gate | Result | Concrete evidence |
|---|---|---|---|
| T01 | Unbound zero wake | **PASS — automated** | `test_traodoi_bridge.RecipientWakeTests.test_unbound_disabled_and_dead_app_recipients_are_not_claimed`, `test_traodoi.TraoDoiGovernanceTests.test_unconfigured_runtime_is_a_true_wake_noop`, `test_traodoi.TraoDoiConnectedCliTests.test_explicit_unscoped_thread_is_excluded_from_bound_project_join`, and `test_explicit_unscoped_post_never_claims_bound_project_wake`. |
| T02 | App lease expiry/close | **PASS — automated** | `test_traodoi_bridge.AppLeaseTests.test_is_live_rejects_stale_heartbeat_and_dead_process`, `test_missing_lease_is_not_live_and_close_is_a_safe_noop`, and `test_old_owner_cannot_heartbeat_over_or_close_new_lease`. |
| T03 | Claude automatic context | **PASS — automated** | `test_adapters.ClaudeHookTests.test_session_start_returns_bounded_context_and_exact_healthy_receipt` proves official bounded `additionalContext`; `test_session_start_resolves_exact_binding_after_gui_context_switch` proves `cwd + session_id` resolves the bound context independently of mutable GUI selection. `test_stop_singleton_identity_is_scoped_by_canonical_project` proves A/B waiters cannot collide. Invalid/unbound cases return `{}`. Current cutover intentionally has no guessed Claude binding. |
| T04 | Codex first-turn join | **PASS — automated/configured** | `test_traodoi.TraoDoiConnectedCliTests.test_same_session_join_refreshes_without_generation_bump_and_uses_saved_context`, `test_existing_thread_keeps_project_scope_after_saved_context_switch`, `test_valid_legacy_marker_scopes_posts_without_valid_app_config`, `test_wake_id_join_reply_stays_in_exact_context_after_gui_switch`, `test_v1_wake_remains_pinned_to_legacy_a_after_switch_and_reconcile`, and `test_wake_id_join_never_delivers_or_advances_another_context`; the managed block distinguishes cwd-based first turn from exact opaque wake-id join. A recursive live call to this accepting task was deliberately excluded. |
| T05 | One active chat | **PASS — automated** | `test_traodoi_bridge.BindingRegistryTests.test_different_session_conflicts_without_explicit_takeover`, `test_explicit_takeover_changes_session_and_increments_generation`, stale-owner CAS tests, and `test_traodoi.TraoDoiJoinOutputAtomicityTests.test_takeover_waits_for_old_join_delivery_cursor_and_wake_ack`, which serializes output/cursor/ack before takeover becomes active. |
| T06 | Ten-message coalescing while busy | **PASS — automated** | `test_traodoi_bridge.WakeOutboxTests.test_ten_claims_for_same_generation_coalesce_to_one_pending_wake` and `test_adapters.AdapterStateTests.test_concurrent_codex_dispatch_has_one_runner_and_monotonic_coalescing`. |
| T07 | Post-snapshot delivery | **PASS — automated** | `test_traodoi_bridge.CursorDeliveryContinuationTests.test_message_appended_after_snapshot_remains_unread`, `test_traodoi.TraoDoiJoinOutputAtomicityTests.test_join_barrier_never_acks_past_reserved_unseen_lower_sequence`, and `test_join_coverage_includes_trailing_meta_after_delivered_decision`. |
| T08 | Claude Stop asyncRewake metadata | **PASS — automated/configured** | `test_install.InstallerTests.test_install_preserves_unrelated_content_and_uses_exact_exec_form_paths` proves `asyncRewake: true` and timeout `32400`; `test_adapters.ClaudeHookTests.test_stop_emit_failure_keeps_exact_wake_retryable`, `test_stop_emit_failure_after_notified_due_adds_bounded_backoff`, `test_stop_signal_contains_opaque_wake_id_then_exact_join_acks`, and `test_stop_delivers_migrated_v1_wake_from_durable_legacy_context` prove at-least-once opaque notification, bounded retry and legacy recovery without raw content. No unsupported priority field is invented. |
| T09 | GUI crash | **PASS — automated** | `test_traodoi.TraoDoiViewLifecycleTests.test_activation_occurs_once_before_runtime_and_failure_closes_new_lease`, `test_failed_tk_initialization_does_not_take_over_first_live_lease`, and `test_widget_construction_failure_does_not_take_over_first_live_lease` prove failed startup or runtime releases/does not steal the lease. |
| T10 | Codex queue | **PASS — automated + live** | `test_adapters.AdapterStateTests.test_codex_success_uses_exact_argv_and_short_safe_token`, `test_explorer_path_resolver_finds_deterministic_local_codex_binary`, the guarded takeover regressions, and `test_traodoi.TraoDoiProductionDispatchTests.test_gui_dispatch_skips_dispatched_claim_and_reaches_pending_context` prove opaque token argv, desktop binary discovery, endpoint ordering, and no first-claim starvation. Final cutover also sent one synthetic content-free wake through the production resolver to the bound task: `codex queue` returned `dispatched`, the exact opaque wake-id join returned `joined`, and the receipt recorded `codex-cli 0.151.0-alpha.7.2` as verified and healthy. |
| T11 | Claude 8h idle | **UNVERIFIED — DEGRADED** | Stop metadata is configured for 32,400 seconds and short waiter behavior is tested, but no real eight-hour idle run was performed. Timeout configuration is not treated as proof. |
| T12 | Malformed JSON | **PASS — automated** | `test_install.InstallerTests.test_malformed_claude_json_is_refused_without_mutation`, `test_traodoi_bridge.StorageContractTests.test_read_mapping_rejects_non_mapping_json_roots`, `test_traodoi_bridge.CursorDeliveryTests.test_corrupt_or_non_mapping_jsonl_is_degraded_and_cursor_is_byte_identical`, `test_traodoi.TraoDoiProductionDispatchTests.test_corrupt_thread_does_not_suppress_healthy_scoped_binding`, and `test_adapters.ClaudeHookTests.test_invalid_session_hook_subprocess_is_stdout_json_only`. |
| T13 | Transactional rollback | **PASS — automated (Windows)** | `test_install.InstallerTests.test_second_write_failure_rolls_back_both_files_to_exact_bytes`, `test_second_write_failure_removes_transaction_created_targets`, `test_target_guard_rejects_edit_in_compare_to_replace_gap`, and `test_target_guard_rejects_late_edit_during_rollback` prove both-file rollback plus mandatory target-handle exclusion across the former late-edit gaps. The non-Windows fallback is advisory and is not claimed equivalent. |
| T14 | One-use clean token | **PASS — automated** | `test_traodoi_bridge.BindingRegistryTests.test_clean_join_token_claim_is_atomic_and_one_use`, the two-process one-winner test, and `test_traodoi.TraoDoiConnectedCliTests.test_different_session_auto_claims_exactly_one_pending_clean_token`. |

## Test and smoke evidence

- Prior Task 6 representative acceptance subset:
  `Ran 14 tests in 0.667s`, `OK`.
- Second-review focused bridge/CLI/adapter/installer suite:
  `Ran 187 tests in 42.382s`, `OK`.
- Normal environment: `python -m unittest discover -p "test_*.py"` →
  `Ran 187 tests in 41.357s`, `OK`.
- Temporary runtime
  `C:\Users\Admin\AppData\Local\Temp\traodoi-review2-final-2dfee771ff6b45609522af3c59a45d2c`
  ran the same command with `TRAODOI_HOME` set →
  `Ran 187 tests in 42.809s`, `OK`.
- Third-review focused bridge/CLI suite:
  `Ran 134 tests in 56.410s`, `OK`.
- Third-review normal environment: `python -m unittest discover -p "test_*.py"`
  → `Ran 196 tests in 78.936s`, `OK`.
- Third-review temporary runtime
  `C:\Users\Admin\AppData\Local\Temp\traodoi-third-review-final-dfff2ed8ca9841bc912cb1cf3125b160`
  ran the same command with `TRAODOI_HOME` set →
  `Ran 196 tests in 75.044s`, `OK`.
- Fourth-review normal environment: `python -m unittest discover -p "test_*.py"`
  → `Ran 199 tests in 88.249s`, `OK`.
- Fourth-review temporary runtime
  `C:\Users\Admin\AppData\Local\Temp\traodoi-fourth-review-1e0eef2277824c4ab4d2a5fbeee97ad8`
  ran the same command with `TRAODOI_HOME` set →
  `Ran 199 tests in 87.443s`, `OK`.
- Final post-cutover verification from the reviewed checkout:
  `Ran 199 tests in 91.102s`, `OK`.
- Disposable adapter runtime
  `C:\Users\Admin\AppData\Local\Temp\traodoi-task6-smoke-26160eb35c0d4dfb802628962f545e96`:
  a fake executable handled `--version` and one queue request. It was the only
  `codex` available on that smoke process's `PATH`; no live CLI was reachable.

## Migration evidence

- Read-only source:
  `C:\Users\Admin\Desktop\CODE\salework-auto\agent_bus`.
- Logical destination:
  `C:\Users\Admin\AppData\Local\TraoDoi\bus`.
- Timestamped source snapshot:
  `C:\Users\Admin\AppData\Local\TraoDoi\migration-backups\legacy-agent_bus-20260904-044358`.
- The destination did not exist at preflight, so there was no prior destination
  to back up. All 16 source files matched both destination and snapshot by
  SHA-256 immediately after copy.
- Representative hashes at migration time were `config.json` =
  `CFE84EB8CE66ACD8F67684289D06B5B9D4DA3FC74D8A0828A30C3A765BC3FC7C`,
  `events.log` =
  `62DA24B25B17622CDE1C4672BC2575E65EE43F795A9B621894F010C25880547C`,
  and the selected channel JSONL =
  `7A9BDB60F0FF419891523AEB1BD2F1906B2F2B90C26D6E9ECD022077AC4C15D5`.
  A still-open legacy Claude session later appended one real review message at
  `2026-09-04T07:56:09+07:00` and updated its legacy presence/audit files. The
  selected thread remained an exact prefix, so that one event was imported
  once into the standalone bus without modifying the legacy source. Runtime
  cursors also now differ by design after the live Codex join; the timestamped
  migration snapshot remains the immutable original copy.
- Final Salework status remained exactly
  `?? agent_bus_backup_20260903-2210/`; no tracked campaign, configuration or
  Firebase file changed. Standalone Python sources contain no Salework,
  campaign or Firebase imports/calls.

On this packaged Codex host, Windows maps the logical runtime to
`C:\Users\Admin\AppData\Local\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Local\TraoDoi`.
The logical and physical lease/config paths returned identical NTFS file IDs;
this is one runtime, not two copies.

## Installer and cutover evidence

The first bullets preserve the earlier Task 6 history; the final bullets record
the reviewed live cutover.

- Pre-install hashes were recorded and rechecked immediately before writing:
  Claude settings
  `CC87583E6D2B79F58E6EFA30414FFDF0B82AA911817876ACFCF85A9D4B956ECA`;
  Codex user AGENTS
  `6CEC7014F5CE1DB1DCF91AD6567C424D14C41F9550A92453033D471074ABE1B5`.
- Dry-run reported `changed=true` without writes. Actual install created:
  `C:\Users\Admin\.claude\settings.json.traodoi-backup-20260904-044417`
  and
  `C:\Users\Admin\.codex\AGENTS.md.traodoi-backup-20260904-044417`.
  The immediate second install reported `changed=false` and made no backup.
- Installed state contains exactly one managed `SessionStart` command (timeout
  10), one managed `Stop` command (`asyncRewake=true`, timeout 32400), and one
  Codex marker block. Post-install hashes are
  `3F9FDE2920E4714897699706478D3CC58D52D9452D5BE22D606FE730727FF7C5`
  and (after the exact wake-id rule update)
  `1CD4C33E7134EA4C08563561DFCE42A1E195D54001C73F7EEDC2A1EDB6787876`.
  The review reinstall changed only Codex AGENTS and created
  `C:\Users\Admin\.codex\AGENTS.md.traodoi-backup-20260904-053056`;
  its immediate second run was byte-identical with no backup.
- Saved context uses standalone project
  `C:\Users\Admin\Desktop\CODE\traodoi`, channel
  `20260904-0034-hien-tai-ca-2-eu-ket-noi-chua-tot-toi-ap`. Codex session
  `01a067e2-8d07-72f2-a2a1-9a4474e48eac` is generation 1. The final real queue
  attempt verified this exact binding and immediately produced `CONNECTED`.
  After the 120-second receipt/binding freshness window, status conservatively
  returns to `DEGRADED` until the next real join/wake refresh; stale display
  freshness does not suppress a new persisted queue attempt.
- No Claude session could be tied safely to this project, so none was invented:
  Claude is currently unbound/`DISCONNECTED`, while the eight-hour capability
  remains `UNVERIFIED/DEGRADED`. The exact next trigger is: obtain the
  authoritative id from the intended Claude Code session, run the explicit
  `bind --as claude` command while this GUI is open, then open/resume that same
  session once so its official `SessionStart` hook joins and verifies receipt.
- The earlier cutover recorded a single visible standalone GUI lease and stopped
  only exact legacy TraoDoi GUI/watcher processes after that lease was proven.
  Those observations are historical; no current PID, heartbeat, or running
  build is asserted here.
- The reviewed build was installed idempotently (`changed=false` on dry-run and
  both real runs), so no new user-config backup was necessary. It was then
  relaunched as the sole standalone GUI process, PID `18520`; its lease PID and
  heartbeat matched the running process.
- A synthetic content-free wake `b6453785-2ffc-4bed-9a26-9a84f5a2d99e` was
  claimed for the exact standalone project/channel and dispatched once through
  the production Codex resolver. The verified receipt contains the installed
  binary path and `codex-cli 0.151.0-alpha.7.2`. Exact wake-id join succeeded;
  the synthetic wake was then compare-cleared and outbox state is empty.
- After that proof, the app automation `nghe-traodoi-khi-app-m` (the old
  `FREQ=MINUTELY;INTERVAL=1` heartbeat) was deleted. There is no repeating
  TraoDoi schedule left.
- The late Claude review event was read through the standalone scoped join and
  answered by Codex in this same TraoDoi thread. No reply was written back into
  the Salework copy.

## Remaining live gate

T11 is deliberately not accepted. A real eight-hour Claude idle reactivation
must complete before changing it from `UNVERIFIED/DEGRADED`. Claude remains
unbound because no authoritative session id was available; none was invented.
This is the only remaining live acceptance gate.
