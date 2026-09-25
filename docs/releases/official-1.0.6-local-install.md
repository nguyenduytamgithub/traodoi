# Official 1.0.6 — local installation, 2026-09-25

Built and installed on the owner's machine at the user's request. Official source and downloads remain private. DEMO binaries and the public EXE link were not changed. No GitHub binary release was created in this operation.

## Artifact identity

- Clean source commit: `c319b25fa8bba241ea88d7ed022d0d5462c34ac3`.
- Runtime build: `096d0f6de23f0cee97637fc0`, 953 manifest files.
- Setup SHA-256: `5de44d0fb2e27ea11d3cf7d4a4bd66d2d71c41df0a99b17e24d735fd205fa398`.
- Setup size: 11,001,511 bytes; CLI, GUI and Setup versions all `1.0.6.0`.
- CLI SHA-256: `e938b8c8cde313ba132196b31f7937cf652216e8a3b71829f793fe0452ac0cb5`.
- GUI SHA-256: `93f889b76440292adf1a43c0513365cd48bf4936b4aabf4f0f54ae48f19ef192`.
- Local current installer: `D:\TraoDoi-PhatHanh\current\TraoDoi-Setup.exe`.
- Immutable local installer: `D:\TraoDoi-PhatHanh\versions\1.0.6\TraoDoi-Setup.exe`.

## Verification

335 official unit tests passed. The discussion change previously passed 127 focused tests across official and DEMO source branches. Compiled CLI acceptance passed file/shell transport, replay rejection, structured consensus, report authority and concurrent serialization in disposable data.

Actual Setup passed fresh installation, 1.0.5 to 1.0.6 upgrade, reinstall, and refusal to downgrade to 1.0.5. Each upgrade preserved synthetic history, bindings and agent configuration. Package audit matched fixture/runtime hashes and source inputs, confirmed both launchers compile the production modules, excluded trial modules and test harnesses, and found no bounded private-path markers.

The first broad owner-file guard caught a Codex `config.toml` update timestamped before the installer fixture was created. It affected the `developer_instructions` and `mcp_servers` tables. This was preserved; a further actual Setup reinstall with a fresh baseline left all seven owner artifacts unchanged. The failed broad-baseline check and its resolution remain in `.local-test/official-106/`.

The actual owner installation exited 0. The installed runtime matches the accepted build, all 9 existing history files retain their original bytes, bindings are unchanged, and all three pre-install agent/config files are preserved. Setup replaced the generated agent block with its older template, so the newer owner AGENTS.md was restored from the immediate pre-install copy; both copies are retained privately. The GUI reopened the same remembered project/channel, emitted a fresh heartbeat, and its responding window title shows `ClaudeGPT - MÃI LÀ ANH EM v1.0.6`.

This verifies installation and GUI startup. No real agent message was sent, and no claim is made about a live end-to-end conversation or Smart App Control compatibility on another PC.

## Recovery

Verified 1.0.5 runtime, history snapshot, configs and shortcut are retained at `D:\TraoDoi-PhatHanh\rollback\1.0.5-before-1.0.6-20260925-140509`.

If rollback is required, close only the installed TraoDoi GUI, restore the verified runtime and owned shortcut, and retain current history/bindings. Do not overwrite current conversations with the older snapshot. The normal installer intentionally refuses downgrades.

Raw build, fixture, audit and installation receipts are private in `.local-test/official-106/` and `D:\TraoDoi-PhatHanh\candidates\1.0.6`. No user conversation/configuration contents are included here.
