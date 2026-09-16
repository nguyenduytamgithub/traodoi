# ClaudeGPT community release, without trial licensing

Approved scope: the owner approved the previously proposed author/help/contact/documentation features on 2026-09-16, explicitly retained **ClaudeGPT - MÃI LÀ ANH EM**, authorized implementation and rollback, and requested a detailed plan before implementation. The prior request to push the current branch remains in force. Publishing a separate public download repository was also approved; private source stays private.

## Design and boundaries

Base: stable `ad18a7b`, version 1.0.2, installed build `566ff2409702db114034bc56`. Reference only: offline-trial branch `ea2216a`. Do not merge or cherry-pick that branch.

- Version 1.0.3. One display-identity module supplies the exact name, NDT publisher, author copyright and existing Facebook contact. Keep `TraoDoi.exe`, `TraoDoi-GUI.exe`, `TraoDoi-Setup.exe`, manifest product `TraoDoi`, LocalAppData path, `.traodoi`, canonical project hashing, agent/session bindings and all `TRAODOI_*` protocols unchanged.
- Extend the existing version UI, using Tk/ttk only. A wrapping name, prominent version, and a separate action row fit the existing minimum window width. Retain the support-info copy feature. Add nonmodal, read-only About and Help windows with Escape/Close. Contact opens only on an explicit click and reports failure without crashing.
- About: exact display name, purpose (Claude and Codex cooperating for the user), NDT, version/date/build, release notes and contact. Help: same-project setup, send/discussion/decision/report/review lifecycle, history and connection troubleshooting. No network call or timer during Help/About startup, and no new event loop.
- Do not import/copy trial runtime, meter, license/key/device identity, ProgramData/Registry state, activation dialogs, access gates, crypto dependency, trial test accounts/tasks, or sleep/reboot probes. Preserve ordinary existing project/history safety locks.
- Apply display identity to PE/NSIS metadata and the desktop shortcut only. Create the branded shortcut through the existing tested writer; retire `TraoDoi.lnk` only after exact target/arguments/working-directory verification and backup. Preserve unknown/custom/locked shortcuts and report a nonfatal cleanup warning.
- Include customer installation/help documentation and notices for the actual distributed dependencies. Explicit file allowlist; no owner tools, history, agent settings, source, private paths or credentials in the package.

## Chosen approach

Adapt the useful ideas onto 1.0.2 in the existing branch. Reusing the complete old UI wiring would bring its licensing bootstrap back; renaming technical paths would risk breaking existing shortcuts/hooks/history. Both are rejected. No framework, new service, auto-updater or licensing abstraction is needed.

## Acceptance and recovery

Require regression tests for native UI layout and lifecycle, clipboard/contact failure, Unicode composer, technical identity and shortcut migration. Run the complete existing suite. Build both launchers and Setup with the existing toolchain, verify manifests/PE resources/module report and privacy scan. Exercise the actual Setup in an isolated profile: old 1.0.2 -> 1.0.3, repeated install and downgrade rejection, with unchanged history/bindings/custom configuration.

Before live install, create an operation record and verify a complete 1.0.2 runtime/shortcut backup plus hashes of real histories, bindings and agent configuration. Preserve unsent drafts before closing only TraoDoi windows. Install via the exact tested Setup, verify hashes and same selected project/history, and reopen. On failure restore the verified runtime and shortcut only; retain the current history, and never reset bindings to an older snapshot.

After acceptance, promote the single current installer, keep immutable 1.0.2, push the current private source branch, and publish only approved customer assets in a separate public `traodoi-download` repository. Download the released asset and compare its SHA-256. A successful source/Setup test is not a claim of a live Claude/Codex round trip or an explanation of the old machine failure.
