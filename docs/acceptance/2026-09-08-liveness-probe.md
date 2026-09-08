# A1 isolated liveness and awake-union probe

This is a preflight harness, not product trial code. The probe does not import
the app or inspect license/HKCU/`.traodoi` state. Runtime writes are restricted
to new `C:\ProgramData\TraoDoi-Acceptance-<32 lowercase hex>` leaves. It rejects
elevated execution, redirected files, hardlinked files, reinitialization of an
existing leaf, corrupt state, and unknown observations. ACL grants apply only
to the freshly created leaf. It never creates accounts or initiates login/SSH.

## Implementation and local evidence

Files: `tools/windows_liveness_probe.py`, `test_windows_liveness_probe.py`.
It reuses the existing `windows_state_probe.py` DPAPI machine scope,
atomic replace, shared byte-range lock, actor hash, and unbiased awake clock.

Local Windows check, 2026-09-08:

```powershell
python -X utf8 -m unittest test_windows_liveness_probe -v
```

Final focused check after the reader-lock review fix: **37 tests, 24.018 seconds, OK**, consisting of 21 new
liveness tests and 16 existing state-probe tests:

```powershell
python -X utf8 -m unittest test_windows_liveness_probe test_windows_state_probe -v
```

The first 14 tests were observed failing
because the new probe was absent before implementation. Later checks exercise
the completed CLI and fault injection at the Win32 boundary.

Real local evidence includes self-process identity, a child that actually
exits with code 259, stable boot-property hashes, two overlapping processes
with no intermediate heartbeat in both liveness modes, one participant
closing while the other remains alive, exact union-counter equality, and
an abrupt child exit releasing its lifetime lock. UNKNOWN preserves the
encrypted checkpoint byte for byte. Tests leave only their dedicated
ProgramData acceptance leaves as evidence; they do not delete shared data.

The quality review found that the initial marker and participant-mode reads
opened the encrypted file outside the shared lock. On Windows those Python
read handles prevent `os.replace`, causing an otherwise valid concurrent
checkpoint to return BLOCKED/PermissionError. A regression pauses a real read
handle in a separate process at **each** startup read and starts a concurrent
checkpoint: both cases failed before the fix and passed after it. All public
state reads now acquire the common lock; checkpoint calls the internal reader
while already holding that lock, avoiding a recursive lock. The v2 package
below supersedes the earlier `-final.zip`; prior evidence remains for history.

These are **same-account local checks**. Different actor hashes, standard
account membership, cross-account access, real reboot and sleep/hibernate
remain acceptance work for the supervising runner. Synthetic creation mismatch
checks the reuse comparison; it does not claim Windows actually reused a PID.

## Liveness decision

Default mode is `process`:

1. Open with only `PROCESS_QUERY_LIMITED_INFORMATION` and read creation time.
2. Open with query plus `SYNCHRONIZE`, verify the same creation time, then use
   a zero-time `WaitForSingleObject` on that process handle.
3. Nonsignaled means ALIVE, signaled means DEAD. A different creation time
   means the recorded instance is DEAD (`PID_REUSED`). A nonexistent PID
   (`OpenProcess` error 87) means DEAD. Access denied and other API failures
   mean UNKNOWN. No heartbeat-age threshold exists.

Creation time alone does not prove liveness. `GetProcessTimes` exit-time output
is undefined before exit, and exit code 259 can also be a real exit code; the
probe does not infer ALIVE from either. See Microsoft's
[GetProcessTimes contract](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes)
and [WaitForSingleObject contract](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject).

Only if real account B's process API observations prove inadequate, start a
**new leaf** with `init --mode lock`. Every participant then holds an exclusive
one-byte `LockFileEx` lock in an instance-specific file for its whole lifetime.
Only Windows error 33 (`ERROR_LOCK_VIOLATION`) proves the lock is held. A
successful acquisition proves it is free; missing file/access denial is
UNKNOWN. Handles release on actual exit/crash, independent of heartbeat.
Output retains process diagnostics alongside the effective lock result, so
the fallback cannot disguise a failed process-API gate. This fixture is not
tamper resistance against a cooperating account modifying its shared leaf.

## Awake-time union

The encrypted common state has one `total_ms` and one `last_ms`. A checkpoint
takes the shared lock, captures the unbiased clock, verifies the prior member
instances, then adds `now - last_ms` **once** if any old participant is ALIVE.
It never sums per-process durations. A graceful close settles before removing
its member. If all old members are dead, their uncheckpointed tail is discarded;
the next instance begins a fresh interval. UNKNOWN freezes the durable state
and exits BLOCKED; it never means death or resets the counter.

The boot boundary uses a SHA-256 of the documented
[`Win32_OperatingSystem.LastBootUpTime`](https://learn.microsoft.com/en-us/windows/win32/cimwin32prov/win32-operatingsystem)
property, queried once per probe process. No raw boot stamp or machine ID is
printed. If unavailable, execution blocks before mutation. On a different boot
hash, **every prior instance must first be OS-proven DEAD** before clearing
members and resetting the anchor while retaining accumulated time. Any ALIVE
or UNKNOWN prior member makes the apparent boot change uncertain and blocks
without mutation. This does not assume CIM boot time is immune to wall-clock
corrections. A regressing clock under the same boot hash also blocks. The
new boot's clock may be larger: it still cannot connect the prior interval.
This conservative boot check requires real reboot evidence on the target
Windows configuration; it is not an anti-tamper ID. Changing the system wall
clock is outside this probe's authorized acceptance scope. Product-stage boot
mechanism choices remain for separate review.

The clock is
[`QueryUnbiasedInterruptTime`](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryunbiasedinterrupttime),
which measures working time excluding sleep and hibernation. No simulated
clock test establishes actual device suspend/resume behavior.

## Commands for the existing automatic account runner

Run each command under the indicated **real standard account** using the
supervisor's already established launch mechanism. No manual login is required
by this CLI. Substitute the Python entry point with the standalone EXE if
Python is unavailable. Durations are bounded at 1–600 seconds, shared lock
wait at 5 seconds, and identity/CIM subprocess calls at 15 seconds.

```powershell
# A: create a new fixture; save the returned root, mode, boot hash and actor hash.
python -X utf8 tools/windows_liveness_probe.py init

# A: launch asynchronously; wait for READY before starting B.
python -X utf8 tools/windows_liveness_probe.py participant --root <root> --seconds 20 --heartbeat-ms 0

# B: inspect A while A is still running. Compare actor hashes A != B.
python -X utf8 tools/windows_liveness_probe.py inspect --root <root>

# B: launch asynchronously while A remains open; wait for READY.
python -X utf8 tools/windows_liveness_probe.py participant --root <root> --seconds 30 --heartbeat-ms 1000

# Either account: observe both, then observe B after A emits CLOSED.
python -X utf8 tools/windows_liveness_probe.py inspect --root <root>

# After B emits CLOSED, verify members is empty and the accumulated union.
python -X utf8 tools/windows_liveness_probe.py checkpoint --root <root>
```

JSON lines identify `READY`, `CHECKPOINT`, `CLOSED`, `CRASHING`, `OBSERVED`,
`INITIALIZED`, or `BLOCKED`. READY contains member `instance`, `pid`, `creation`
and `actor` hash. Inspect shows stored state and current observations without
changing the counter. `checkpoint` mutates the common counter. Each normal
command exits 0; BLOCKED exits 2. If any process result is UNKNOWN in default
mode, record the error and repeat the scenario on a new `init --mode lock`
leaf; do not declare the process API viable or switch an existing leaf's mode.

When there is continuous participant coverage, the final CLOSED state must
have `total_ms == final_closed.awake_ms - first_ready.awake_ms`. Delayed
heartbeat for A does not remove it. In the overlapping interval, both
members appear but the counter only advances by elapsed awake time once.
The final inspect must still be performed from A to verify B's updates are
visible across accounts.

For crash/restart, use a new leaf and A's participant with `--seconds 10
--heartbeat-ms 1000 --end crash`. Capture its last CHECKPOINT and CRASHING line;
exit 23 is deliberate. B then checkpoints and must find no live participants
and **exactly the last durable total**, without billing the crash tail. A fresh
participant's READY must preserve that total without adding the idle gap.

To check A's recorded process after exit, use:

```powershell
python -X utf8 tools/windows_liveness_probe.py inspect --root <root> --pid <A-pid> --creation <A-creation>
```

After actual reboot, reuse the leaf, inspect the changed boot hash, then
checkpoint: total must be retained and prior uptime must not be connected.
For real sleep/hibernate, keep a long participant alive, capture checkpoints
before/after the supervisor's separately authorized OS action, and compare
awake delta with an external wall-duration observation. Neither scenario is
performed or claimed by this probe's unit tests.

## Accepted standalone package

Built with the existing isolated crypto toolchain (CPython 3.14.5, Nuitka
4.2.1, zig 0.16.0), using fresh local/global Zig caches. Build exited 0:

```powershell
.\.local-test\crypto\venv\Scripts\python.exe -m nuitka --mode=standalone --windows-console-mode=force --zig --assume-yes-for-downloads --python-flag=no_docstrings --python-flag=isolated --output-filename=WindowsLivenessProbe.exe --output-dir=<unique-build-root> --report=<unique-build-root>\compilation-report.xml tools/windows_liveness_probe.py
```

The final unique build root is
`.local-test/liveness/build-v2-f9d7704783df4359a8157a709b3c485f`.
Environment/cache paths are recorded in
`.local-test/liveness/build-environment-v2.json`.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `.local-test/liveness/WindowsLivenessProbe-v2.zip` | 8,931,972 | `55f26a0f4466b050d17d8b851e64ed89d847d323a03bb685366b3749b373760d` |
| `WindowsLivenessProbe.exe` | 6,936,064 | `655f34fa929d2b5440df5d4cee16ece83f569a6dab68af605ef89c9bef014735` |
| `tools/windows_liveness_probe.py` | — | `73d642872af02eebf1915ac8047112b09057962a761472c7b0c8bf678cb0d253` |

The archive contains the entire 19-file standalone runtime under
`WindowsLivenessProbe/`. Archive integrity passed, and each extracted file's
hash matched the corresponding build file. Carry/extract the entire directory.
The accepted EXE was tested from the extracted ZIP with an empty working
directory, PATH restricted to `C:\Windows\System32`, Python environment
variables absent, and user/temp environment paths set to isolated fixture
folders. The checks passed:

- `--help` → 0; protected real-path `init` → BLOCKED, 2.
- Fresh process-mode `init`, one-second graceful participant, and `inspect`
  → 0; exact union duration, no members left.
- Fresh lock-mode `init`, one-second no-heartbeat abrupt participant →
  CRASHING, 23; following checkpoint → 0, no members, zero billed crash tail.
- Eight simultaneous `inspect`/`checkpoint` EXE commands against one leaf
  → all exit 0, retained the same accumulated total, no BLOCKED reader/replace race.

The initial packaging check exposed PATH-dependent PowerShell discovery.
The new regression test reproduced it; the final probe locates PowerShell
with `GetSystemDirectoryW`. An earlier ZIP/build remain under this isolated
liveness folder for diagnosis. The earlier `-final.zip` and its proof remain
as pre-review history; the accepted artifact after the reader-lock fix is the
**`-v2.zip`** above. Existing A1 state-probe packages were untouched.

Full commands/stdout/stderr, source and build-log hashes, runtime inventory,
and fixture paths are retained in
`.local-test/liveness/packaging-acceptance-v2.json`; fresh test output is
`.local-test/liveness/focused-tests-v2.log`. This is local same-account packaging
evidence. Real standard A/B execution, OS sleep/hibernate and reboot are
separate target-machine acceptance. System-clock changes are outside scope.
No commit was created by this subtask.
