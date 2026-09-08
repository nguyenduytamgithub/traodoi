# A1 on the owner-designated main test machine

The owner identified the local development computer as secondary machine 1,
the main computer as the test machine, and authorized SSH with the existing v3
key. The owner subsequently explicitly authorized two temporary standard
Windows accounts, automatic tests, and their cleanup. No Salework code or
campaign was edited, started, stopped, installed or synchronized.

The main machine was found at its changed LAN address by matching all three
previously known SSH host key fingerprints. SSH authenticated using the v3 key
with strict host-key checking and a per-command address override. The saved
SSH configuration was not rewritten.

## Actual DPAPI, replacement and shared-lock execution

Source/package are the previously reviewed state probe:

- ZIP SHA-256: `4d9ea52bc5415dccee230703248967aed3a273b1a70b0fa6b8344353a8438edd`.
- EXE SHA-256: `0d49206e66f99302d9127a5d5f6fccd3cdc46024b1057f836fbe296040d96d3a`.
- Both hashes were checked after transfer, before execution.
- Full local evidence: `.local-test/windows-state/main-machine-dpapi-evidence/acceptance.json`
  and its input requests, task definitions, stdout/stderr and completion files.

All eleven execution steps completed with their expected exit codes:

| Check | Observed result |
|---|---|
| Standard A initializes a fresh ProgramData leaf | Exit0; fixture10 |
| A incorrectly attempts the B step | Exit2; encrypted state hash unchanged |
| Actual different standard B decrypts MACHINE, rejects A's USER control, replaces file | Exit0; fixture30 |
| A reads B's replacement and updates | Exit0; fixture32 |
| B reads A's second replacement | Exit0; A-B-A-B-verified, fixture32 |
| A holds lock, B checks contention | Both expected success; B sees held=true |
| A closes, B checks again | B sees held=false |
| A holds lock, B checks, supervisor terminates exactly A's retained PID+creation+image | B sees held=true before termination |
| B checks after that actual process termination | Exit0; held=false |

The actor hashes differ. Each child launcher rejects administrator membership;
the probe independently rejects elevated execution. These are fixture values,
not elapsed trial hours and not a product-license acceptance claim.

## Windows launch setup and cleanup evidence

The operator harness is outside runtime under `.local-test/windows-state/`.
Initial `Start-Process -Credential` over SSH failed before probe initialization
with `0xC0000142`; no fixture was created. A retained process handle was needed
to obtain the actual exit code from Windows PowerShell.

The final runner uses temporary demand-run tasks with Password logon and
Limited run level, without triggers. Windows Security event4625, logon type4,
status `0xC000015B` identified missing batch-logon rights. Read-only policy
inspection showed only three built-in privileged/operator groups had that
right and no deny-batch entry. The runner grants/removes only
`SeBatchLogonRight` for the exact newly created test SIDs using LSA APIs. It
does not replace machine policy or add test users to Administrators.

The reviewed child script uses a process-scoped execution-policy argument;
neither machine nor user PowerShell policy is modified. Both machine policy
scopes were undefined. The existing Admin account had a user-scoped policy,
whereas newly created accounts did not inherit it.

Every demand-run task was removed, the granted batch right was removed, and
both test accounts were deleted. Windows still reports some test profiles as
loaded after task exit. The runner deliberately did not force-delete loaded
profiles; the overall runner therefore returned cleanup-pending, not a false
all-clean success. Only those exact test profile paths will be removed once
Windows unloads them. Raw execution evidence has `failure: null` and retains
the separate cleanup status.

No secret passwords were written to artifacts or command lines. Random test
credentials remained in the remote runner's memory and Windows' temporary task
credential storage; removing each task removes its task registration.

## Cross-account liveness finding

The v2 liveness probe was reviewed for specification and quality after a real
Windows concurrent-reader/replacement race was reproduced and fixed. Source
SHA-256: `73d642872af02eebf1915ac8047112b09057962a761472c7b0c8bf678cb0d253`.

Actual standard B could not open A's live process even with
PROCESS_QUERY_LIMITED_INFORMATION: Windows error5. The probe recorded UNKNOWN,
rejected B's attempted checkpoint with exit2, and preserved the exact encrypted
state. This disproves relying solely on cross-account PID queries on this
target. It does not prove that A had exited.

The explicitly new lifetime-file-lock fixture passed on actual standard A/B:

- A remained open20seconds without intermediate heartbeat; B overlapped for
  30seconds. Total continuous awake coverage was exactly34,589ms. The shared
  ledger stored exactly34,589ms, not the sum of both participants' durations.
- Closing A retained B; B continued updating. A subsequently read B's final
  value, and the recorded A process instance was correctly observed DEAD.
- A then actually crashed with exit23 on a fresh fixture. Its last durable
  checkpoint was6,078ms. B's post-crash checkpoint retained exactly6,078ms;
  neither the crash tail nor the closed interval was billed.
- A fresh B participant began at6,078ms and closed at8,084ms after2,006ms of
  awake execution. The new interval was added exactly once.

All run assertions passed (`failure: null`). Raw local evidence:
`.local-test/liveness/main-lock-evidence/acceptance.json`; process API rejection
is retained separately at `.local-test/liveness/main-process-evidence/acceptance.json`.
Account/task/right cleanup completed; loaded test-profile cleanup is still
deferred as described above. Sleep/reboot checks and product acceptance remain
pending, so A1 as a whole is not yet declared complete.

## Full suite and remaining power checks

After these target-machine checks, the complete source suite ran with an
isolated `TRAODOI_HOME`: **295 tests, 95.954 seconds, OK**, exit 0.
Log: `.local-test/preflight-main-proof-tests.log`; SHA-256:
`cda367a9a10ab3b552ecc35531a651ded6b5936cfb502ee3f0ead1c9939646b4`.

Read-only `powercfg /a` reports S3 and hibernation available. Read-only
`powercfg /query SCHEME_CURRENT SUB_SLEEP RTCWAKE` reports wake timers enabled
(index 1) on both AC and DC for the active High performance scheme. These are
capability/policy observations, not evidence that a suspend/resume succeeded.
Sleep/reboot authorization is pending because the main machine has a running
Salework Telegram bot. No OS power action or global power-policy change has
been performed by this acceptance work.

The one-shot sleep operator is now prepared under `.local-test/windows-state/`.
It passed separate specification/quality review and 31 offline evidence checks,
including rejection of missing fields, coercible booleans/counters, and arrays
in place of required objects/strings. Cleanup retains and verifies the exact
test child's PID, creation time and image before stopping it. Loaded profiles
remain deferred. Its default invocation on the main machine exited 0 with
`mode=validation_only`, `runtime_actions=0`, `acceptance=not_run`; the native
helper also compiled there with zero native API calls. Full preparation proof:
`.local-test/windows-state/sleep-preparation.json`.

Runner SHA-256: `35ea62c2b67bb317f1e81d016871dd3cd8977d330ed54198b68861f54b79eaac`.
Power helper SHA-256: `5b287361784437a07c1149805ce76cd57e89be2152d76f62fe852d542255bab0`.
Actual sleep still requires the pending owner answer; no `-Execute` call has
been made. This operator does not implement or prove reboot acceptance.
