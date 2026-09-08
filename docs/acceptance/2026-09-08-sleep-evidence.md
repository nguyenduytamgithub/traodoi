# Actual low-power interval and awake union on the main machine

The owner explicitly authorized sleeping and rebooting the empty main test
machine. One sleep operator run was performed; no retry or power-policy change
was needed. The raw runner result remains **failed**: `Participant is not
running`, `union: null`. It is not relabelled as a successful scripted run.

The native power helper returned exit 0, but its return occurred about 70 seconds
after its before-sample despite requesting a wake timer 20 seconds away. The
65-second A participant had therefore already ended normally when the runner
reached its post-helper running assertion. Both actual standard A/B wrappers
recorded exit 0 and normal CLOSED events. No probe crash or counter error was
reported. The runner verified its own child exits and removed its tasks,
temporary batch-logon rights and accounts; loaded profiles remain deferred.

## Direct evidence, independently reviewed

Raw files are preserved in
`.local-test/windows-state/main-sleep-first-evidence/`, including the unchanged
`acceptance.json`, requests, stdout/stderr and wrapper completions. The source
run was `sleep-lock-16ebebaf22954b9db5b3da4cd9b0bcf0` in the existing main-machine
acceptance stage. Review checked all 13 A/B event rows and the native samples.

| Observation | Value |
|---|---:|
| First A READY, unbiased ms | 16,472,730 |
| B READY, unbiased ms | 16,474,536 |
| A CLOSED, unbiased ms | 16,482,458 |
| A close total, retaining original B | 9,728 ms |
| B CLOSED, unbiased ms | 16,485,255 |
| Final total, no members | 12,525 ms |
| Sum of individual participant awake intervals | 20,447 ms |

Every event's accumulated total equalled `event.awake_ms - first_A_READY`.
The shared counter therefore counted the continuous union once. A had no
intermediate heartbeat. Its normal close retained B; B's subsequent checkpoint
read A's close, then B closed with the member map empty. Original instance,
actor, creation time and boot identities were consistent. Their lifetime locks
remained held during the relevant observations; denied cross-account process
queries remained UNKNOWN rather than being interpreted as exit.

The independent helper samples were:

- Biased elapsed: `16,547,125 - 16,476,812 = 70,313 ms`.
- Unbiased elapsed: `(164,836,680,656 - 164,768,152,920) / 10,000`
  `= 6,852.7736 ms`.
- Excluded low-power interval: `63,460.2264 ms`.

Both helper samples lie within the same continuous participant union. A's
65-second normal completion with only 9,728 ms of awake usage also demonstrates
that its process survived the low-power interval. Its close transaction read
B's durable updates and B then read A's update. The separate earlier A/B run
already completed a final A inspection of B's durable final state.

These direct measurements satisfy the actual low-power exclusion and
cross-account union subrequirements. The independent review found no need for
a second sleep merely to make the scripted post-helper assertion green.
The exact separate post-helper both-alive inspector and final fresh A inspector
were not reached; this document does not claim they ran.

## OS observations and limits

Read-only System events are preserved in `power-events.json`. The current
Kernel-Power events 42/107 reported target state 4 and effective state 5. These
are recorded as returned; the run does not claim hardware S3 acceptance, an
exact 20-second wake, or that this timer was the unique wake cause. No power
policy was changed to force another hardware state. The newest available
Power-Troubleshooter entries were older and were not correlated with this run.

The original SSH command connection remained stuck after resume even though
the remote runner had exited and saved its report. A new strict-host-key SSH
connection retrieved the evidence and confirmed no matching stage process
remained. Only the exact local stale SSH process was stopped after checking its
creation time, image and command. This is not a successful SSH-exit receipt.

Actual reboot and full product integration/acceptance remain separate work.
