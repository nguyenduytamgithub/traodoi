# GĐ1 Desktop feasibility implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to execute these checks inline. The approved V5 already authorizes implementation; no further design approval is required for this isolated gate.

**Goal:** Prove a fresh Desktop chat can receive an isolated bootstrap and return its real session identity before depending on that route for launch or deep audit.

**Architecture:** Use the apps' supported deep links to prefill a nonce-scoped diagnostic, verify the native window/project/composer, and send only that verified bootstrap. Validate its receipt against the actual native session transcript. This gate adds no product orchestration or terminal substitute.

**Tech Stack:** Existing Windows/macOS Desktop apps, official URI protocols, native input, Python/PowerShell for read-only verification and disposable fixture files.

## Global constraints

- CHỐT29 / V5 SHA25622a6916bf312bca0dd5189da1628dc564802d1877700f454f6ac20c9d8a7d607 remains the full scope.
- Use an isolated project/BUS; preserve existing primary sessions, work, cursors and bindings.
- A deep link opening or queue SENT is insufficient proof of bootstrap receipt or binding.
- Never alter app/OS security or add a server/service/framework to bypass an unavailable capability.
- Desktop sessions are required. CLI tools may inspect or transport evidence internally.
- New diagnostic sessions gain no execution/review/rework authority from metadata, copied text or bootstrap.
- Claude owns GĐ2 and the independent Claude Desktop route check. Codex owns GĐ1 and Mac verification.

### Task 1: Windows Codex Desktop fresh-context proof

**Files:** Create nonce-specific disposable project and receipt under `C:\Users\Admin\.traodoi\investigations\20261105-v4-codex\desktop-proof\`; record evidence in this plan. No production source edits in this task.

**Interfaces:** Bootstrap consumes an absolute fixture project and request UUID; produces JSON containing request_id, agent, session_id and actual cwd, plus a visible Desktop answer. No binding switch.

- [x] Inspect installed app identities and official deep-link contract. Codex app is `OpenAI.Codex_2p2nqsd0c76g0!App`; official `codex://threads/new?path=<absolute>&prompt=<encoded>` pre-fills only. Claude `claude://code/new?folder=<absolute>&q=<encoded>` always confirms a supplied folder.
- [x] Create the diagnostic fixture with its exact nonce/receipt target and instruction to avoid business projects, default-bus binding and code execution. Requestd7068c4a-61e3-4b95-a2d9-398ff7c0b164, fixture `C:\Users\Admin\.traodoi\investigations\20261105-v4-codex\desktop-proof\codex-win-20261106-0039`.
- [ ] Open the supported URI via the OS and capture native app state. Require fixture path plus exact nonce in the composer before sending. A mismatched or unreadable target fails this gate and preserves the existing chat.
- [ ] Send once through native input to the verified composer; wait for the receipt/visible answer without resending an uncertain bootstrap.
- [ ] Verify receipt request, actual session ID and cwd against the newly created native rollout, with a different session ID from `01a1abf6-6095-7a03-b6b4-eb94898c3778`. Keep the actual observations and any limitation.

### Task 2: Mac and Claude capability proof

**Files:** Equivalent disposable Mac fixture under `/Users/tam/.traodoi/evidence/decision29/desktop-proof/`; Windows evidence remains under the proof directory above.

**Interfaces:** Same receipt identity contract. Claude independently validates its Desktop route; Codex verifies Mac app availability, deep link, bootstrap delivery and actual receipt using existing authorized SSH transport/native APIs.

- [ ] Establish which native app interaction is available in the logged-in Mac desktop without changing privacy/security permissions.
- [ ] Repeat the same nonce/path/session verification for Mac Codex; capture any native permission or app availability blocker precisely.
- [ ] Obtain and independently assess Claude's real Desktop result against this identity contract, not a link-open or model marketing claim.
- [ ] Select a product adapter only for a proved route. If an alternative Claude-specific session-creation tool is necessary, publish evidence and a separate concrete proposal under V5 instead of silently substituting it.

### Task 3: Freeze GĐ1 implementation interfaces

**Files:** Follow-up GĐ1 plan in this directory, naming the existing OwnerActions, project transaction and UI integration symbols found by fresh CodeGraph.

**Interfaces:** `current/claude/codex/both`; prepare reservation, launch request, ready receipt and publish transaction keyed by request/project/work/agent/session/binding_revision.

- [ ] Specify minimal tests for late old joins, a failed selected agent, retry/cancel, stale receipts, restart and Telegram/GUI parity, using existing transaction/draft mechanisms.
- [ ] Define concrete product-module functions and the shared `cmd_view` integration boundary before modifying it, coordinate with Claude GĐ2, then implement with failing behavioral tests followed by fresh checks.
- [ ] Commit and hand off a stable artifact for peer review; do not mark the full CHỐT29 execution done at this intermediate phase.

## Evidence references

- 00:39 Windows OS opened supported link once; native state shows Trust this folder? with the exact fixture. No send and no receipt. Owner async question pending, no permission change. Computer Use skill forbids acting on security/privacy permission requests or automating ChatGPT Desktop UI; this route is not proved.
- Actual Mac apps observed: ChatGPT(com.openai.codex)26.1016.62342 andClaude4.16336.0, both running; URIcodex/claude registered. SSH Python AXIsProcessTrusted=false, CGPreflightScreenCaptureAccess=false. Existing settings unchanged. External receipt `mac-desktop-capabilities.json` SHA2568068d8bd09421d7950eb62347d8bc0cf67b98863b26995e654b8855dc6a56d4a.
- Existing default Codex daemon `codex app-server daemon version` could not connect (os10050). Read-only process inspection shows Desktop's app-server has no exposed --listen/--sock endpoint and other active app servers use stdio. No new daemon/server started; no claim the documented app-server API reaches this Desktop instance.
- Evidence/limits published TraoDoi00:47:47through42, POSTexit0; no formal execution/review report, no broad needs_user while independent work remains.

- Official Codex link contract: https://learn.chatgpt.com/docs/reference/commands
- Official Claude link contract: https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link
- GĐ0 baseline: release v3.2.8 source7e1c81c; mainc677ca1 adds install receipts only.
