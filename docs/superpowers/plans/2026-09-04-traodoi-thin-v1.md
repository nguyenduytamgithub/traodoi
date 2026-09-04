# TraoDoi thin v1: approved implementation plan

## Goal and limits

- Rebuild from `7c434cd`; leave `codex/connected-bridge` frozen at `c55d44e`.
- Keep JSONL plus cursor as the durable source of truth.
- Use one explicit runtime root: `C:\Users\Admin\.traodoi`.
- Listen only while the GUI heartbeat is newer than 30 seconds.
- Bind by exact project, channel, Claude session, and Codex session.
- Never touch Salework, Firebase, project `AGENTS.md`, or project `CLAUDE.md`.
- No scheduler, daemon, outbox, retry/backoff, receipt, reconcile, generation, or new dependency.
- Added-line caps: production target 200/hard 240; tests target 150/hard 200; docs hard 100.
- Exactly three implementation commits. A second corrective edit in the same region stops the work for design review.

## Commit 1 — fixed root and auto brief

Files: `traodoi.py`, `traodoi_bridge.py`, `test_traodoi.py`, `test_traodoi_bridge.py`, this plan.

1. RED: prove both entrypoints ignore `LOCALAPPDATA` and default to the user `.traodoi` root.
2. RED: prove `join` prints unread messages and advances the cursor only after successful output.
3. GREEN: add the smallest root and `join` changes; run focused tests, then all baseline tests.
4. Commit and report touched files, production/test/doc additions, tests, and remaining budgets to Claude.

## Commit 2 — app state, binding, and honest status

Files: `traodoi.py`, `traodoi_bridge.py`, tests only.

1. RED: prove stale/missing `app.json` makes join a no-op and exact session/project mismatch does not read.
2. RED: prove live exact binding joins and status is one of LISTENING, BOUND_NOT_LISTENING, OFF, ERROR.
3. GREEN: write the six-field `app.json`; have GUI refresh it and mark it stale on normal close.
4. Commit, measure all caps, and request Claude review before continuing.

## Commit 3 — best-effort wake adapters

Files: one small Claude hook entrypoint, `traodoi_bridge.py`, tests, and minimal config support if required.

1. RED: prove the Claude Stop waiter exits after stale app state and emits one wake for new unread JSONL.
2. RED: prove Codex dispatch makes at most one `codex queue` call for a coalesced unread batch.
3. GREEN: add SessionStart context output, light Stop waiting, and one-shot Codex queue dispatch.
4. Run focused and full unit suites plus live checks: close app, unbound project, auto brief, 10-message batch, killed waiter recovery, old-session rejection, and no scheduler.
5. Replace only TraoDoi-managed global hook/instruction blocks after smoke tests pass, with backups.
6. Verify Salework status is unchanged, request Claude's final review, and report any platform limitation honestly.
