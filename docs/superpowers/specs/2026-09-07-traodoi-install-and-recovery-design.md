# TraoDoi Install And Recovery Design

## Goal

Prevent Codex filesystem redirection from producing a false successful install, make Claude see TraoDoi context before each direct prompt, give the operator a safe recovery path when a project window does not acknowledge focus, and expose separate close and reopen controls.

## Approved scope

The work has four ordered parts:

1. Detect a redirected install destination from an opened file handle, stop before installer mutations, and verify the installed runtime after replacement.
2. Add a Claude `UserPromptSubmit` hook that injects a non-consuming advisory snapshot.
3. Add a nonce-based focus acknowledgement and an operator-clicked recovery path that verifies the window owner before terminating it.
4. Replace the dynamic lifecycle button with separate `ĐÓNG VIỆC` and `MỞ LẠI` buttons.

The build may be produced inside Codex. The installer must not be run from Codex, and this work must not install the build or delete the redirected LocalCache tree. Report replay behavior, CLI work creation, and unrelated lifecycle behavior are outside this decision.

## Install destination guard

Both Python and EXE preflight paths probe the intended install parent. The probe creates a temporary file, obtains the final filesystem path from its open handle with `GetFinalPathNameByHandleW`, deletes the file, and compares the returned parent with the lexical destination. A mismatch raises `InstallError` with instructions to run Setup directly outside Codex. The guard does not use AppContainer tokens, package identity, UNC shares, or network paths.

EXE installation verifies the runtime at the final app path after the atomic replacement. The final manifest must exactly equal the payload manifest. A mismatch is an install failure. The successful CLI receipt explicitly states the verified build ID and destination.

## UserPromptSubmit

The installer manages one TraoDoi hook for each of `SessionStart`, `Stop`, and `UserPromptSubmit`, preserving unrelated hooks. `UserPromptSubmit` resolves the active project channel and renders unread content with peek semantics. It emits Claude's structured JSON `hookSpecificOutput.additionalContext` on stdout.

The advisory output never saves the cursor and never contains `TRAODOI_DECISION`, `TRAODOI_POST_COMMAND`, `TRAODOI_ACK_COMMAND`, or `TRAODOI_REPORT_COMMAND`. It tells Claude to run the normal generated join before posting or acting. SessionStart and Stop retain their current behavior.

## Focus recovery

Each project window records an owner document containing the canonical project, a random instance ID, PID, executable path, and timestamp while it holds the project lock. A duplicate window writes a focus request containing a random request ID and the expected owner instance. The primary window acknowledges that exact request after bringing itself forward.

The duplicate waits briefly for the acknowledgement. If it arrives, the duplicate exits. If it does not, the duplicate shows the operator a recovery prompt. Recovery happens only after the operator clicks it. Immediately before termination, TraoDoi re-reads the owner record and verifies the project, instance ID, PID, executable path, and live process image. Only `TraoDoi-GUI.exe` is eligible. A mismatch leaves the process running and shows an error. After verified termination and lock release, the duplicate becomes the project window.

## Separate lifecycle controls

`ĐÓNG VIỆC` calls only the close path and is enabled only for an open or awaiting-decision item. `MỞ LẠI` calls only the reopen path and is enabled only for a closed item. Existing warnings for missing reports and replacement of another active item remain in their respective paths. A needs-user report changes the reopen label to `MỞ LẠI · CẦN BẠN` without merging the two controls.

## Verification

Tests cover redirected preflight with zero installer mutation, final-manifest mismatch, successful post-install verification, hook merge idempotence, structured non-consuming prompt context, focus request/ack correlation, stale and mismatched owner refusal, operator-gated termination, and separate button callbacks/states. The full unit suite, syntax compilation, diff checks, runtime build, manifest verification, and Setup build must pass before Claude review.
