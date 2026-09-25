# Official 1.0.6 local upgrade

User explicitly requests the latest official 1.x built and installed on this machine, with no extra clicking. Previous installer 1.0.5 remains immutable. Source and official downloads stay private; DEMO binary/download is not changed.

Operation: `D:\Codex_Operations\Sessions\2026\2026-09\2026-09-25\20260925-140039904-build-and-install-official-traodoi-1-0-6-discussion-update-8a691d`.

- [x] Inspect current source and installed version; installed official 1.0.5/build 57063c7986188a62290a4e87, no TraoDoi process observed initially. Last remembered project is salework-auto. Discussion change already pushed, with 127 focused tests across both branches passing.
- [x] Set official 1.0.6 identity; 335 official tests passed. Clean build input commit: `c319b25fa8bba241ea88d7ed022d0d5462c34ac3`.
- [x] Compile CLI/GUI and Setup; both launchers started successfully. All three PE versions are 1.0.6.0; package audit and compiled discussion protocol acceptance passed. Actual Setup tested in isolated profiles for fresh install, upgrade, reinstall and downgrade rejection.
- [x] Back up installed runtime, history, configs and shortcut. No installed GUI was running. Actual Setup exited 0; current owner AGENTS.md restored after installer updated its older bundled template. Other configs and bindings preserved.
- [x] Installed 953-file runtime matches build `096d0f6de23f0cee97637fc0`; 9 history files preserved. GUI title shows v1.0.6 and fresh heartbeat keeps remembered project/channel. Local current installer promoted; completion receipt committed with this ledger for private push.

Rollback: keep backed-up 1.0.5 runtime and shortcut; restore runtime only if upgrade fails. Keep current history and bindings; never overwrite them with an older home snapshot. Do not disable Windows protection or alter trial state. Do not claim a live agent round trip based on source/installer tests.

Evidence directory: `.local-test/official-106/`. No successful build/install claim until the corresponding receipt exists.

Completion evidence: [official-1.0.6-local-install.md](../../releases/official-1.0.6-local-install.md).
