# Installer App Control diagnosis and repair

> Execute inline using systematic-debugging, TDD and verification-before-completion. The user authorized SSH diagnosis and fixing the product for other users. Existing private branches and DEMO worktree remain the integration targets; no additional approval is needed for these code/documentation changes.

**Goal:** Explain and repair the failed install without changing Windows security, claiming that closing apps solves it, or republishing different bytes under 1.0.5/0.0.5.

**Architecture:** Keep NSIS and the existing hidden child launcher. Distinguish child launch failure, timeout and UI fallback; save a small local diagnostic and show actionable text. Trusted code signing is a separate release prerequisite for Smart App Control, not an installer workaround.

**Tech stack:** Existing NSIS/Python tests; no new service, framework or dependency.

## Evidence and design boundary

- Strict SSH target identity: DESKTOP-0LTRKV8, current address 192.168.1.62. Installed DEMO remains 0.0.4, build d3d9862230a11e4c7f6be46e. No app process remains; only the user's Setup window.
- Downloaded Setup is exactly published DEMO 0.0.5, SHA256 0ef8e8d037586349f17a2f88f416359ee8db1faf9ee43da0b2d04693b0ad4520. Extracted runtime identity is correct.
- CodeIntegrity events 3077/3033 at the user's install attempts identify TraoDoi.exe as blocked by policy {0283ac0f-fff1-49ae-ada1-8a933130cad6}; SmartAppControlState=On, VerifiedAndReputablePolicyState=1. Setup and launchers are unsigned. A direct read-only launch probe of the same extracted EXE failed before execution with an Application Control error.
- Current NSIS fallback incorrectly advises closing app sessions for ANY child launch/UI failure. The Python installer never runs in this incident. Existing silent fixture install tests do not prove SAC compatibility.
- Selected: fix diagnostics at the NSIS boundary and obtain a publicly trusted publisher signature before claiming SAC-compatible release. Rejected: change policy/Defender, install a self-signed root, change bytes/paths to seek reputation bypass, or manually copy an unlaunchable app over a working one.
- No signing certificate with a private key was found in the local CurrentUser/My or LocalMachine/My code-signing stores. Owner question about an existing external signing service/certificate is pending. No key purchase/enrollment or external sample submission is authorized implicitly.

## Tasks

- [x] Verify remote identity, exact installer hash, no running app and the Windows policy evidence. Retain evidence under `.local-test/remote-upgrade-005/`.
- [x] Add a compiled NSIS regression fixture: a non-executable child must exit nonzero and leave an error diagnostic identifying launch failure; it must not instruct users to close the app. Run against unchanged NSIS to record failure.
- [x] Change `TraoDoi.nsi` on both branches: share diagnostic classification/logging between silent launch failure and interactive fallback; preserve success, cancellation and exact child exit handling. Keep dialogs hidden during /S. Run the compiled fixture and existing NSIS/build contract tests.
- [x] Record a concise customer-facing SAC compatibility limitation in the two download repositories and current release notes. Keep existing installer hashes/tags unchanged.
- [x] Commit and push the verified diagnostic fix on both existing private branches; read back heads. Do not claim remote install success or publish a fresh unsigned installer as the SAC repair.
- [ ] When a trusted signing facility is available, plan/sign all required binaries before manifests and Setup; validate on máy phụ 3 with SAC still on before promotion. This is an external prerequisite, currently unresolved.

## References

- https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/overview
- https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/code-signing-for-smart-app-control
- https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/test-your-app-with-smart-app-control

## Ledger

- 2026-09-16: root cause proved by native launch failure + policy events; no Windows security setting or installed runtime changed. The only remote write was a separate diagnostic scratch directory. The earlier assumption that remaining app processes caused the failure was rejected.

- Diagnostic repair verified: original compiled NSIS fixture failed due to missing diagnostic; patched official and DEMO fixtures both pass with exit 1, launch classification and UTF-16 log. Full source suites: official 330 PASS; DEMO 404 guarded +27 adapter PASS; zero fail/error/skip and no production trial IO.
- Self-review: same function shared by silent launch failure and interactive fallback; preserves child result, hidden invocation, success/cancel/no-second-dialog handling; log write failure is best effort. Both public READMEs and release notes disclose the unsigned/SAC limitation; existing Setup asset digests remain unchanged.
- Remote final readback: existing DEMO 0.0.4, build d3d9862230a11e4c7f6be46e, all 953 runtime files verify; one history file present; SAC remains enabled. No remote installer success claimed.
- Pending external prerequisite: owner has not supplied a trusted code-signing certificate/service. No new release, signing enrollment, purchase or security-policy change performed. Diagnostic code is ready; the SAC-compatible distribution itself is not complete.
