# Real reboot boundary on the main test machine

The owner explicitly authorized rebooting the empty main machine. The reviewed
operator has separate Prepare and Verify phases and contains no reboot command.
The parent ran `shutdown.exe /r /t 0` once after verifying the durable preboot
receipt and cleanup. No force flag or persistent power-policy change was used.

## Preparation and exact receipt

Prepare ran the accepted v2 lock-mode EXE under a fresh standard account. A real
participant checkpointed, then crashed with expected exit 23. Inspection kept
the old member and exact durable state intact while observing its lifetime lock
free. The report records hashes/lengths of all three fixture files. Tasks, child
processes, temporary batch-logon rights and the account were cleaned; a loaded
profile was explicitly deferred.

Preboot receipt SHA-256:
`335909ff4f7500bf616511e598315cda80633cafed69091488898972bb56abdb`.
Local evidence: `.local-test/windows-state/main-reboot-before-evidence/`.
Fixture: `C:\ProgramData\TraoDoi-Acceptance-e737053fcfdf486792859f3cc1630578`.

## Verification after reboot

A new strict-host-key SSH connection reached the same main machine. Verify
required the exact preboot report hash and all unchanged fixture bytes. A fresh
standard account inspected the old checkpoint before mutation. The current
boot hash differed; the old instance was dead and accumulated usage remained.

| Check | Observed |
|---|---:|
| Last durable preboot usage | 6,064 ms |
| After reanchor to new boot | 6,064 ms |
| New participant awake interval | 3,210 ms |
| Final durable usage | 9,274 ms |

The old member was removed, a fresh instance began at exactly the prior total,
and its graceful close added only the new interval. Final inspection matched
the persisted closed state with no remaining member. No old uptime or offline
gap was billed.

Both phase reports have `phase_success: true`, `cleanup_ok: true`, no failure,
and the expected `prepared`/`verified` status. Their process exit is 3 solely
for loaded-profile deferral; Windows SSH surfaced that as 1. This document does
not call those transport exits 0 or claim profile cleanup was already complete.

Postboot receipt SHA-256:
`b44626abd5ec7de6f14ad993a3b3de612b53c5e3466eda303689a25278594c12`.
Local evidence: `.local-test/windows-state/main-reboot-after-evidence/`.

The operator's 27 offline checks and separate spec/quality review preceded the
actual run. Source hashes:

- Runner: `f6fd40e5b8ac1a5204f6ed790b3d7c99243d6ea0223957a3cd4d178ae0f4b5ef`.
- Common: `54dfda0a9c515292a5926e87a167299fd6d6daeda3c4cc7759221ce59efe276f`.
- Accepted EXE: `655f34fa929d2b5440df5d4cee16ece83f569a6dab68af605ef89c9bef014735`.

This completes the preflight reboot measurement. Product ledger integration,
GUI/CLI enforcement, packaging and installer acceptance remain later work.

## Profile cleanup after the reboot

A subsequent exact-SID/path check found ten previously created profiles
unloaded, non-special, with their accounts absent and no reparse directory.
The parent removed those exact CIM profile objects and verified both the
profile records and directories were absent. This includes the preboot account
and the two sleep accounts. The new postboot verification profile remained
loaded and was deferred. Cleanup exited 0; receipt:
`.local-test/windows-state/profile-cleanup-after-reboot.json`.
