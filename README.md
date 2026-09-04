# TraoDoi

TraoDoi is a standalone, local discussion channel for the operator, Claude
Code and Codex. It uses Python 3.14 and the standard library only. It does not
import or call campaign code, Salework code, Firebase, a server, or a socket.

Runtime state is outside the repository. `TRAODOI_HOME` overrides the runtime
home for tests; otherwise the logical path is `%LOCALAPPDATA%\TraoDoi` and the
conversation bus is its `bus\` child.

## Use

One-time user-level adapter setup:

```powershell
python install.py --dry-run
python install.py
```

The installer manages content only in `~/.claude/settings.json` and
`~/.codex/AGENTS.md`, makes timestamped backups before real changes, and is
byte-idempotent on a second run. A stable `~/.codex/.traodoi-installer.lock`
anchor serializes cooperative installer calls. On Windows it also holds
mandatory exclusive handles on the actual target files across snapshot,
comparison, write, and rollback, so a late noncooperating edit is rejected
instead of overwritten. It never edits a project `AGENTS.md` or `CLAUDE.md`.

For each connected channel:

1. Open `MO_TRAODOI.vbs`, or run `python traodoi.py view` from this repository.
2. While that GUI owns the live lease, bind each known session explicitly:

   ```powershell
   python traodoi.py bind --as codex --project C:\path\to\project --channel main --session <CODEX_THREAD_ID>
   python traodoi.py bind --as claude --project C:\path\to\project --channel main --session <CLAUDE_SESSION_ID>
   ```

3. Codex runs the cwd-based standalone `join` at the first real turn. A later
   `[TRAODOI_WAKE] wake_id=...` is joined by that opaque id, so changing the GUI
   project/channel cannot redirect or acknowledge the older wake. Claude's
   `SessionStart` hook runs the same bounded join;
   its `Stop` hook can reawaken an idle session for one pending opponent wake.
   The Claude reminder also contains only the opaque wake id and remains
   retryable with bounded backoff until that exact join acknowledges it.
   GUI refresh rebuilds missing wakes for every enabled scoped binding, not
   only the project/channel currently displayed, and skips a bad thread while
   warning instead of starving healthy contexts.
4. Check truthful state with:

   ```powershell
   python traodoi.py status --project C:\path\to\project --channel main
   ```

`CONNECTED` requires a live GUI lease, the exact current session/generation,
and a fresh healthy receipt from the expected adapter. A manual bind starts as
`DEGRADED`; closing the GUI makes joins and wake dispatch safe no-ops. A
different session cannot steal the binding without a one-use clean token or
an explicit operator takeover.

The connected bridge and installer create no repeating schedule, polling
service, or daemon. Codex gets at most one queue attempt from a persisted
coalesced wake and GUI refresh. Claude's long Stop wait exists only inside
Claude's official hook process and exits when the GUI lease or binding changes.
On this cutover, the old minute heartbeat remains installed only as a rollback
path pending outer-boundary live proof; it must not be described as removed
until the operator/root deletes it. The legacy `watch` and `next` commands are
diagnostic compatibility commands, not the connected workflow.

## Rollback

Remove only the managed user-level entries and marker block:

```powershell
python install.py --uninstall
```

The install report lists the timestamped backups. To restore exact pre-install
bytes, close the standalone GUI, run `--uninstall`, then copy the reported
backup files back to their original user-level paths. Back up the current
runtime before replacing `%LOCALAPPDATA%\TraoDoi\bus` with a migration
snapshot.

## Truthful limitations

- A blank Codex task cannot run `join` until it receives its first real user
  turn. The installed user-level rule covers that first turn and later wake
  tokens.
- A live Codex queue to the current task is intentionally excluded from local
  self-acceptance because it would recursively interrupt the accepting task;
  queue argv, version probing and delivery are tested with a disposable fake
  executable.
- The current checkout has not been reinstalled, relaunched, or live-accepted;
  durable wake recovery, immutable thread scope, and exact `wake_id` handoff
  are covered by disposable regressions only pending review approval.
- Legacy events without project/channel fields are pinned once to the saved
  migration context. A mixed or unprovable association reports `DEGRADED` and
  retains evidence; it is never silently delivered into another context.
- A current-version thread created while no app context exists is marked
  explicitly unscoped. Selecting or binding project A later does not absorb,
  deliver, cursor, or wake that thread; create a new thread after selecting A
  when project delivery is wanted.
- Wake outbox schema v2 explicitly migrates valid v1 three-part wakes through
  that durable legacy context. Old Claude `dispatched` records become
  retryable because the v1 hook recorded them before the exit-2 side effect.
- Mandatory target-file exclusion is implemented for the supported Windows
  installer. The non-Windows fallback uses advisory `flock`, so it cannot
  exclude a writer that deliberately ignores advisory locks.
- Claude must first be bound to an authoritative session id. If no session id
  can be verified safely, it remains unbound rather than guessing.
- Claude's configured 32,400-second Stop timeout is not evidence that an
  eight-hour idle reactivation works. That capability stays `DEGRADED` until
  a real eight-hour acceptance run succeeds.
- TraoDoi is deliberately local to one machine.

## Test

```powershell
python -m unittest discover -p "test_*.py"
```

See [docs/TRAODOI.md](docs/TRAODOI.md) for operating details and
[docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) for the acceptance matrix and cutover
evidence.
