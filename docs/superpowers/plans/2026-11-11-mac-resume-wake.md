# Mac resume wake implementation plan

> **For agentic workers:** Use superpowers:executing-plans inline. Do not create extra agents. Read the 2026-11-11 Mac 4.0.5 design and 2026-10-21 scroll incident first.

**Goal:** An already bound Mac Claude session can resume listening without holding its first prompt.

**Architecture:** SessionStart emits its existing synchronous context and arms a detached, bounded own-child worker. The worker uses the existing waiter and wake receipt under the existing session lock; it sends one authenticated technical wake to its own exported inbox. Stop explicitly hands over from that worker before taking the session lock.

**Tech Stack:** Python 3.14 stdlib, Unix-domain socket, macOS kqueue parent-exit notification, existing bridge locks and project policy.

## Global Constraints

- Existing `mac/404-local` checkout, no push/merge; no partial installation.
- Only the current primary binding, live app, exact frozen binding/policy revision, project ON/unblocked.
- Skip compact, subagent, scheduled, missing socket/token/session/PID and unsupported OS.
- No token in argv, files, logs, exceptions or reports; no reading another process's environment.
- Never change inbound controls, permission modes, sandbox, cursor or binding.
- One worker per scope and one send; a send error/uncertain result is not retried automatically.
- Incoming technical wakes never replenish owner activity or grant execution.
- Real acceptance needs a native resume and self join/reply; socket/unit success is not that proof.

### Task 1: Authenticated own-inbox transport

**Files:** Create `traodoi_resume.py`, `test_resume_transport.py`.

**Interface:** `post_own_wake(session: str, text: str, *, environ=None, timeout=2) -> dict`.
It returns `status=sent` only for successful socket writes, `unavailable` before a
send when own identity/endpoint is missing, and `uncertain` for transport failure.
It never returns token or claims delivered/read.

- [x] Add a real AF_UNIX test server that receives exactly two JSON lines: auth token then `{type:user,message:{role:user,content:<wake>}}`. Derive literal expected frames independently of production helpers.
- [x] Add negative cases for mismatched SID, absent token/socket, symlink/non-socket, invalid/oversized wake, and refused connection. Inspect actual received bytes and safe returned fields.
- [x] Run `python3 -B -m unittest test_resume_transport`; observe missing transport failure before implementation.
- [x] Implement only one connect/send, validating current-user socket identity and the session's exported environment. Do not add permission-class fields.
- [x] Run the same tests to green, inspect the diff and commit this component with its tests.

### Task 2: Bounded worker and SessionStart/Stop handoff

**Files:** Modify `traodoi_resume.py`, `traodoi.py`, `install.py`; create `test_resume_worker.py`.

**Interfaces:** `arm(paths, payload, project, session, command_prefix, *, timeout, trace)`;
`cancel(paths, project, session, *, timeout=3) -> bool`; `run(paths, args, core) -> int`.
An internal `resume-listen` CLI takes project, session, parent PID, nonce and timeout
only; credentials stay inherited in env. State records contain only identity,
frozen scope, nonce, PID, timestamps and handoff flag. They never contain credentials.

- [x] Build real isolated RuntimePaths/app/binding/ON-policy fixtures using `touch_app`, `bind_session` and owner fixture events; no production state.
- [x] Test hook latency, missing env, compact/scheduled/subagent/stale identity, duplicate arm, binding/revision/OFF changes, parent death, timeout, no duplicate wake, and Stop handoff. Use a private Unix server for actual wire observations.
- [x] Arm only after synchronous SessionStart context is ready. Spawn with DEVNULL stdin/stdout/stderr, close_fds and start_new_session. Record source, context hash/length/unread flag and elapsed time without message content.
- [x] Worker validates the lease nonce and scope under the project transaction, registers kqueue parent-exit, acquires the existing session lock, and calls `wait_for_unread(exclusive=False)` while retaining that lock until receipt/send finish. Stop sets handoff and waits boundedly; worker checks it before receipt/send. If handoff cannot finish, return the existing error wake rather than silently lose listening.
- [x] Recheck scope/lease/parent immediately before `save_claude_wake` and transport. Hold the project transaction through that bounded send so a cancelled/rebound request cannot send afterward. Clean up only the worker's own nonce, never a newer lease.
- [x] Add the module to runtime packaging, retain Windows behavior, run listener/rearm/origin/SessionStart diagnostics selections and the scroll-incident command.

### Task 3: Integration and native acceptance

- [ ] Run full `scripts/run_mac_tests.py` using the documented project command, and save real output.
- [ ] Verify source worker against private socket and real process exit; inspect artifacts for accidental token persistence without printing the token.
- [ ] Build/copy only after the separate native-card/AX work is complete. Use the standard installer with verified independent backup.
- [ ] After Claude quota permits, close/reopen a fixture session with one unread technical message and verify its native self join/reply with no GUI prompt, no first-prompt hold, no duplicate wake. Report the quota gap if this remains impossible.

## Checks recorded before integration

- Independent review added real-process regressions for a contended project transaction, definitely unavailable own inbox and the next ordinary Stop. Arming now uses nonblocking acquisition; definite pre-connect failure rolls back the receipt; a scoped receipt handoff keeps the existing one-reminder behavior without repeating the original wake. Damaged receipts retain their existing fallback. The 30-test resume/transport/reminder selection passed.

- Transport and worker: 12 tests passed, including real private AF_UNIX traffic,
  detached CLI stdio closure, parent exit, policy/binding/revision revocation,
  duplicate suppression, strict malformed lease rejection and Stop handoff.
- Listener/diagnostic/rearm/SessionStart/origin selection: 65 tests passed before
  stricter lease validation; the new validation's negative test first failed and
  then passed alongside the complete transport/worker selection.
- Scroll incident command plus initial connection/worktree/awareness regressions:
  103 tests passed, 1 skip. No native resume/self-join result is claimed.
- Installed runtime remains 4.0.4. New module is included in RUNTIME_FILES for the
  future standard build; there was no direct runtime hot patch.
