# Official 1.0.7 — Claude mid-turn wake, 2026-09-25

## Root cause and bounded fix

The active Stop handler in 1.0.6 used the event count at the end of the turn as its baseline. An unread owner message arriving during that turn was therefore below/equal to the baseline and did not wake Claude until another event arrived. The historical test explicitly required this behavior. The observed local POST times match the supplied incident report; the old process's stop_hook_active flag was not directly logged.

The replacement test failed on the original source. An isolated actual-EXE test reproduced the same missing mid-turn wake on installed 1.0.6. The fix stores the captured wake revision under the app's home, scoped to canonical project, session and channel. Active Stop reuses that revision; it no longer includes newer events merely because the turn ended later. The frozen revision travels with its channel. Missing, corrupt or foreign receipts retain legacy upgrade behavior; receipt I/O errors do not silently discard a valid wake. SessionStart history handling, pending review, Codex wake state and the existing session lock remain unchanged.

No framework, Windows setting, trial module or Claude settings change was added.

## Artifact and verification

- Clean source: `c22c06bc7284d3174a9b5a7c6573449ff8641ccf`.
- Runtime build: `7bc5217245ad81b0ac3178c3`; 953 manifest files.
- Setup: 11,003,435 bytes; SHA-256 `57315249608572220de7344d03026b860f645b04b193367148e4530898f3ab1e`.
- All three PE versions: `1.0.7.0`.
- Fresh full suite: **343 tests passed** in 156.159 seconds. Compile/diff checks passed.
- The first full run had one native input test failure (only the first character arrived in the disposable widget). The unchanged input suite passed all 10 tests in isolation, and the second full run passed. Both logs are retained; the first run is not counted as passing.
- New receipt tests cover malformed files, wrong session/channel/project, invalid/future counters, decision/event units, late arrival after waiter return, channel switch, read error and explicit write-error diagnostics.
- Actual compiled acceptance passed mid-turn wake, no-repeat without join/ACK, upgrade/corrupt/foreign receipt fallback, review, initial connection and discussion protocol.
- Actual Setup fixture passed fresh 1.0.6, upgrade to 1.0.7, reinstall, refusal to downgrade, and fresh 1.0.7. Protected fixture data/configuration and seven owner artifacts remained unchanged.
- Package audit matched source/manifest/report receipts, fixture/runtime hashes and asInvoker launchers; no test harness or trial modules were compiled into the official runtime.

## Local installation and recovery

Actual Setup exited 0. The installed runtime matches the accepted build. All 11 existing history files retain their original content; bindings and three immediate pre-install config files are preserved. The newer owner AGENTS.md was restored after Setup refreshed its older bundled block. The same remembered project/channel reopened with a fresh GUI heartbeat and responding title showing v1.0.7.

Before Setup, the identified old GUI was closed and all old installed hook/GUI processes were verified absent; no old waiter retained the session lock. No live agent message was sent. To resume listening after this upgrade, submit one prompt in the existing Claude project session so its new Stop hook starts. Compiled fixture success and GUI startup do not claim a live Claude/Codex round trip.

Local installer: `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe`; immutable copy under `versions\1.0.7`.

Verified rollback: `D:\TraoDoi-PhatHanh\rollback\1.0.6-before-1.0.7-20260925-150317`. Restore runtime/owned shortcut only if needed; retain current conversations and bindings. The normal installer rejects downgrade. Build and detailed acceptance receipts remain in ignored `.local-test/official-107/` and the local candidate folder.

Source and official distribution remain private. Public DEMO bytes were not changed. No GitHub binary release was created by this operation.
