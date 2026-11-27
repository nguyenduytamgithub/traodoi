# TraoDoi Idle CPU / File I/O Loop Audit & Fixes (2026-11-28)

## Scope & Context

- **Base branch**: `antigravity/traodoi-4.1.1` (`13c4988`)
- **Fix branch / worktree**: `antigravity/fix-traodoi-idle-loops` (`C:\Users\Admin\Desktop\CODE\traodoi\.worktrees\fix-traodoi-idle-loops`)
- **Installed binary checked**: `C:\Users\Admin\AppData\Local\TraoDoi\app\` (`version = "4.1.1"`, `release_date = "2026-11-24"`, Nuitka `4.2.1`, `source_sha = "71780cd3fafe068c5c2d1e33d7a462aed6cd70de"`), which already includes the earlier `2ea67ed` idle Telegram worker reduction (`TraoDoi-GUI.exe ... telegram-worker` `PID 90388` measured idle at `1.3%` core / `472.5s` CPU over ~16h vs historical `99.8%` core / `22,070` IO ops/s).
- **Important deployment note**: Live `TraoDoi-GUI.exe` and `TraoDoi.exe` run compiled Nuitka binaries under `AppData\Local\TraoDoi\app\`; source fixes in `antigravity/fix-traodoi-idle-loops` take effect once rebuilt/installed into `AppData\Local\TraoDoi\app\`.

---

## Remaining Hidden Idle Loops Found

Profiling live processes against `C:\Users\Admin\.traodoi` (70 `.jsonl` threads, 17 `job-*.json`, 149 `input-*.json`, 4 `antigravity_wakes/*.json`) revealed remaining per-tick CPU & file-I/O amplification loops across `view`, `hook`, `agy-sidecar`, and `telegram-worker` replay:

1. **GUI `view` (`traodoi.py`, `traodoi_bridge.py`, `traodoi_telegram_ui.py`) — every 2s per open window**:
   - `refresh()` called `semantic_nudge` x3 + unused `raw_ids = thread_ids_for_project(...)` + `filtered_thread_ids(...)`, triggering 5 full `_all_thread_ids()` scans and `fold(_read_events(tid))` across all 70 threads every 2s.
   - `_read_events()` executed `os.path.isfile()` + `os.stat()` separately and keyed `_EVENTS_CACHE` by `thread_id` alone.
   - `_channel_events()` in `traodoi_bridge.py` had no cache and re-read full thread `.jsonl` files (up to ~343–412 KB) ~7x/tick across `listener_status`, `_unread_upto`, `_pending_review`, and `touch_app`.
   - `DesktopBridge.process_jobs()` called `store.records('job-')` (re-reading all 17 `job-*.json`), took 17 `dispatch-*` file locks + read `result-*.json`, and wrote `view-*.json` every 2s.
   - `ensure_worker()` ran DPAPI `store.get_token()` decryption + `_locked('worker-launch')` every 2s even when `worker-status` was fresh (`running`, `<30s`) and `attempts == 0`.
   - `write_project_window_owner()` and `touch_app()` performed atomic temp+write+replace every 2s despite 30s TTLs.

2. **`agy-sidecar` (`traodoi_antigravity.py`) — every 1s per sidecar**:
   - Wrote `touch_sidecar()` (`sidecar.json`) every 1s despite 30s TTL.
   - Acquired `_project_state_transaction` + `_read_app` + `_channel_events` on settled (`finished`/`cancelled`) `antigravity_wakes/*.json` files every 1s.
   - `_dispatch_antigravity_launches()` globbed `*/active.json` across all projects even when `project_filter` was specified.

3. **`hook` (`traodoi_audit_dispatch.py`, `traodoi_bridge.py`) — every 2s per listener**:
   - Acquired `_project_state_transaction` in `AuditDispatcher.take_wake` and `current_task` + `_thread_write_transaction` in `self.prepared(...)` on every idle poll tick even when `app` had no active audit task or prepared audit request.
   - Called uncached `_channel_events()`.

4. **Telegram worker replay (`traodoi_telegram.py`)**:
   - `TelegramController.poll_once()` called `store.records('input-...')`, re-reading all 149 historical `input-*.json` files on every long-poll iteration.

---

## Fixes Implemented (`antigravity/fix-traodoi-idle-loops`)

- **T1 (`traodoi.py`)**:
  - Normalized path-scoped `_EVENTS_CACHE` + `_THREAD_META_CACHE` with single `os.stat()` validation (invalidated on stamp change or `_EVENTS_CACHE.clear()`).
  - Added `_thread_ids_snapshot()` context manager in `cmd_view` `refresh()` so `semantic_nudge` x3 and `filtered_thread_ids` share one project thread scan per tick while preserving existing function signatures and AST invariants (`test_watch_and_gui_route_through_project_filter`).
  - Throttled idle `write_project_window_owner` and unchanged `touch_app` writes to `>= 8.0s` (immediate on project/channel/PID/pending change or aged heartbeat).
- **T2 (`traodoi_bridge.py`)**:
  - Added thread-safe bounded LRU `_CHANNEL_EVENTS_CACHE` (max 256 entries) keyed by normalized path + `(st_mtime_ns, st_size)` in `_channel_events()`, returning shallow list copies.
- **T3 (`traodoi_telegram_ui.py`)**:
  - Added fast path in `ensure_worker()` skipping `get_token()` and `worker-launch` lock when `not force`, `worker-status` is `running` (`<30s`), and `attempts == 0`.
  - Switched `DesktopBridge.process_jobs()` to `record_entries('job-')` + `record_entries('result-')` with `_done_jobs` stamp caching and 3.0s `publish()` throttling on `now=None` idle ticks (immediate on thread change or explicit `now`).
- **T4 (`traodoi_antigravity.py`)**:
  - Added `_wake_has_pending()` unlocked preflight to skip `_project_state_transaction` on settled wakes; restricted `_dispatch_antigravity_launches()` to the project's hash dir when `project_filter` is set; throttled `touch_heartbeat` in `run_sidecar()` to `>= 8.0s`.
- **T5 (`traodoi_audit_dispatch.py`)**:
  - Added unlocked `_has_potential_task()` preflight to `current_task()` and `take_wake()` (falling through to locked validation on errors so corrupted state still fails closed), and skipped `self.prepared()` unless `manager._read(project)` holds a matching active audit request.
- **T6 (`traodoi_telegram.py`)**:
  - Cached settled `input-*` records by Win32 stamp in `TelegramController.poll_once()` using `record_entries()`.

---

## Before vs. After Benchmark (`C:\Users\Admin\.traodoi`)

Measured via Python `ctypes` `GetProcessIoCounters` + `time.perf_counter()` across warm idle passes (`traodoi-4.1.1` vs `fix-traodoi-idle-loops`; write/lock paths executed against disposable copies of live `.traodoi`):

| Path (per idle tick) | Metric | Before (`4.1.1`) | After (`fix`) | Change |
|---|---:|---:|---:|---:|
| `view` scan + nudge x3 + filter | Time (ms) | `101.602` | `16.524` | `-83.7%` |
| `view` scan + nudge x3 + filter | IO Other ops | `2751.0` | `579.0` | `-79.0%` |
| `view` listener x3 + unread/review | Time (ms) | `26.211` | `10.534` | `-59.8%` |
| `view` listener x3 + unread/review | Read KB | `1344.67` | `27.14` | `-98.0%` |
| `view` DesktopBridge + ensure_worker | Time (ms) | `23.965` | `3.156` | `-86.8%` |
| `view` DesktopBridge + ensure_worker | Read ops | `42.0` | `6.0` | `-85.7%` |
| `view` DesktopBridge + ensure_worker | Read KB | `248.70` | `0.24` | `-99.9%` |
| `view` DesktopBridge + ensure_worker | IO Other ops | `649.0` | `118.0` | `-81.8%` |
| `hook` idle tick | Time (ms) | `42.163` | `8.763` | `-79.2%` |
| `hook` idle tick | Read ops | `134.0` | `10.0` | `-92.5%` |
| `hook` idle tick | Read KB | `1867.40` | `14.25` | `-99.2%` |
| `sidecar` idle tick (`touch_heartbeat=False`) | Time (ms) | `19.553` | `5.627` | `-71.2%` |
| `sidecar` idle tick (`touch_heartbeat=False`) | IO Other ops | `610.0` | `236.0` | `-61.3%` |
| `telegram_poll` idle replay scan | Time (ms) | `84.611` | `11.662` | `-86.2%` |
| `telegram_poll` idle replay scan | Read ops | `302.0` | `10.0` | `-96.7%` |
| `telegram_poll` idle replay scan | Read KB | `186.57` | `0.57` | `-99.7%` |
| `telegram_poll` idle replay scan | IO Other ops | `3193.0` | `273.0` | `-91.4%` |

---

## Verification

- Added regression suite `test_idle_loop_performance.py` (7 tests covering T1–T6).
- Executed targeted unit test suite after the final code edit:
  - Modules: `test_idle_loop_performance`, `test_traodoi`, `test_telegram_worker`, `test_telegram_sync`, `test_telegram_actions`, `test_telegram_lifecycle`, `test_audit_dispatch`, `test_audit_wake`, `test_antigravity_three_agent`, `test_traodoi_bridge`, `test_launch_telegram`
  - Result: **`Ran 293 tests in 282.657s — OK (skipped=6)`** (0 failures, 0 errors; 6 platform/compiled-EXE skips on Windows source Python).

---

## Concurrent System-Wide OS Lag Fixes Applied Outside TraoDoi

1. **Disabled crashing 1-minute scheduled tasks**: `KimiK3Guard` (`EVERY PT1M`, exit code `1` because `KimiK3Agent` was disabled) and `TAM GPT Agent` (`EVERY PT1M`, exit code `2` due to pinned runtime profile mismatch).
2. **Terminated 12 orphaned processes**: Dead-parent `tail.exe` and `grep.exe` processes from `2026-11-26` tailing `salework-auto` logs (`0` remaining).
3. **Eliminated Salework WMI `0x80041032` error storm**: Updated `IsRunning`/`TerminateRunning`/`IsWatchdogRunning` in both copies of `start_all_bots.vbs` (`Startup` and `salework-auto\...\pilot_setup_20260912`) and `run_guard_hidden.vbs` to pass `"WQL", 48` flags, drain the enumerator instead of `Exit For`, and release COM references (`0` Event ID `5858` errors observed after watchdog restart via `SaleworkWatchdogGuard`).
4. **Identified cause of `23:52–00:09` severe UI freeze**: Concurrent `python.exe -B -m unittest discover -p test_*.py` (`PID 88688`, up to `151.3%` core and `11,518` IO other ops/s for `404.5s` CPU before exiting) + 2 runaway Chrome renderer processes (`PID 73532` and `PID 38244` burning `108%–274%` core) + live unpatched `TraoDoi` IO triggering Defender (`MsMpEng.exe`) and kernel `System` overhead.
