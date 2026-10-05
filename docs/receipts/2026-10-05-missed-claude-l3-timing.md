# L3: installed Claude transcript versus UserPromptSubmit ordering

Read-only investigation on 2026-10-05. No Claude prompt/model request, live hook/config change, process control, join/bind/post, or production edit was performed. This report is the only task artifact written by this investigator.

## Result

The installed Claude Code 2.1.281 SDK path constructs the current user message and its timestamp in memory, awaits UserPromptSubmit hooks, and only afterwards appends that message to the conversation and records the transcript. TraoDoi 2.0.7's classifier waits inside that synchronous hook for a row that this path cannot persist until the hook returns. Increasing its 0.5-second poll is not a fix for this ordering.

This conclusion comes from the readable JavaScript embedded in the actual installed executable, combined with local process identity and incident records. It is static ordering proof for this installed SDK path, not an OS-level capture of each historical disk write.

The smallest safe lifecycle change is to remember the exact pending prompt identity at UserPromptSubmit, return promptly without changing ownership, and verify the corresponding trusted transcript envelope at a later PreToolUse hook. An exact-ID Stop fallback covers a turn that uses no tool. A later hook must not substitute its current session's previous human message, or a pending ID when its own ID is absent/mismatched. Installed UserPromptSubmit input has no trustworthy origin field available to avoid this deferral.

## Installed identity

- Running runtime: PID 31160, parent PID 7932. `Get-CimInstance Win32_Process -Filter 'ProcessId=31160'` reports `C:\Users\Admin\AppData\Roaming\Claude\claude-code\2.1.281\claude.exe`. Both `--input-format stream-json` and `--output-format stream-json` are present; the complete command line was not printed.
- This apparent Roaming path is virtualized by MSIX. The readable physical executable is `C:\Users\Admin\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude-code\2.1.281\claude.exe`.
- Size: **240,767,648 bytes**. SHA-256: **39be063c2512b43347fe7b0ab18c46f1596141701c9c5fc895ddfca9a051067c**.
- `powershell.exe -NoProfile -NonInteractive -Command "Get-AppxPackage -Name Claude ..."` confirmed desktop package **Claude_2.9939.2.0_x64__pzs8sxrjxfjjc**, version **2.9939.2.0**. The PowerShell 7 Appx compatibility attempt failed first; Windows PowerShell returned the identity above.
- TraoDoi source baseline investigated: `57532a2bbfc22db78515184bfbc42ab09eb94236`, `C:\Users\Admin\.codex\worktrees\traodoi-telegram-v2\traodoi`. CodeGraph synchronized before one focused two-file explore, with `claude_prompt_origin` expanded through the CLI node fallback.

## Executable byte-offset evidence

Offsets below are zero-based raw file byte offsets in the executable with the hash above. They are not line numbers or virtual-memory addresses. The embedded source retains imports/exports and minified function names. Relevant ranges were decoded from bytes as UTF-8 for inspection, without running the binary.

| Offset / range | Exact source fragment or role | Consequence |
| --- | --- | --- |
| 213437247 | `let Be=Ce({content:bt,...,promptSource:w,promptId:te,origin:T})` | Creates current user message before the hook stage. |
| 208704459 | `timestamp:Fe??(Ft?Ft():new Date().toISOString())` in `Ce` | Transcript timestamp is assigned at message construction, not proof of append time. |
| 213439463 | `z.turnOrigin=cZr({origin:Je,isMeta:bt,...})` in `e5e` | Turn-origin metadata is assigned in memory before hooks. |
| 213440332 | `ct=await Bqt({submission:...,context:g,result:Se,...})` | Processing awaits prompt submission/hook completion. |
| 212184877–212186401 | `Bqt` awaits `Nvt(...).prompt.submit(...)`; its core/managed callbacks await `a.pass` / `a.managed` | Submission cannot arrive before awaited hook passes complete. |
| 212183039–212183480 | `ze` calls `await Uvn({text:f,context:o,result:a,...})` | Connects submission pass to hook executor. |
| 212181964 | `for await(let s of UWe(e,fe(o).mode,o,Y(n,i),c))` | `Uvn` drains UserPromptSubmit hooks before it returns. |
| 207145808–207146152 | `UWe` constructs `hook_event_name:"UserPromptSubmit"` and `yield*Lk(...)` | Runs configured hook over the common payload. |
| 220501934 | SDK caller `=await e5e({input:Je,mode:"prompt",...,querySource:"sdk",origin:Fe?.origin,...,entries:ur})` | SDK processing awaits the above complete chain. |
| 220503542 | `s.push(...Xr),ur.handedOff();let pn=[...s];...let Sr=mh(...)` | Only after `e5e` returns are current rows added to the persisted conversation snapshot. |
| 220503791 | `let Ie=Sr.record();if(uo());else if(await Ie,Mo)await Dd()` | Transcript record begins after the hook completed. Eager flush is optional, so later persistence delay can still exist. |
| 220480448–220480833 | `mh` defines `record:T`; `T` ends `return Pk(de,void 0,xe,r,s)` | Links SDK record to transcript persistence. |
| 208902852–208903220 | `Pk` calls `await Is().insertMessageChain(z,...);` | Actual writer receives current message chain after record. |
| 208919020 | `async function Dd(){await Is().flush()}` | Optional flush is downstream of record. |

The relevant order is therefore:

```text
Ce(current user row; timestamp, promptId, origin)
  -> e5e assigns turnOrigin
  -> await Bqt -> ze -> await Uvn -> drain UWe(UserPromptSubmit)
  -> e5e returns
  -> SDK s.push(...current rows)
  -> Sr.record -> Pk -> insertMessageChain
  -> optional writer flush
```

There can be other already-recorded messages in the transcript while the hook runs. Their existence cannot authorize the current prompt. This is also why a historical human row, or a tool-result row reusing promptId, is not an acceptable workaround.

## Hook identity and asynchronous Stop

The common payload builder `nc` at 207150050–207150672 includes:

```javascript
return {
  session_id:e.id,
  transcript_path:Eg(e.id),
  cwd:n,
  ...,
  prompt_id:Oge()??void 0,
  ...
}
```

- `Oge` at **197586703** is `function Oge(){return n().requestJournal.promptId()}`; the underlying `promptId()` / `replacePromptId(e)` getter/setter at **197508676 / 197508702** use request-journal state.
- `tc` around **213444071** generates a fresh UUID and calls `mdt(vo)` for each non-tool-result input. `mdt` at **197586764** replaces the journal prompt ID. `Jde` at **208702241** recognizes content arrays containing a `tool_result`; those can retain a prior turn ID.
- PreToolUse around **207233658** constructs `{...nc(s.session,ne(),g,s),hook_event_name:"PreToolUse",tool_name:e,tool_input:r,tool_use_id:n,...}`. It therefore has the same common `prompt_id` field when the journal supplies one.
- Stop executor `GJ` at **207139133** computes `ve=nc(h.session,ne(),e,h)` and constructs `{...ve,hook_event_name:"Stop",stop_hook_active:s,...}`.
- Hook runner `Xho` serializes the already-built object once: **207196560**, `value:S(n)`.
- Async command handling at **207164892–207165490** writes the captured string `s` to `Gn.stdin`, ends stdin, registers `oOt(...)`, then returns `backgrounded:!0`. The already-running asynchronous Stop process has a frozen old JSON input; later turns do not replace its stdin prompt ID.
- Async completion handling `oOt`, **207148710–207150000**, queues feedback through `Awt({...,priority:"next",stopHookActive:!0,turnAttribution:"inherit"})` on exit code 2. `Awt` at **205580393** queues `mode:"task-notification"`. This later wake is not a human-origin proof.

Thus a delayed Stop A must never verify/apply pending B. Exact nonempty event ID matching prevents that specific race. It remains necessary to supersede pending state on every later UserPromptSubmit, including scheduled/background paths that return early, and to protect against an intervening ownership change in another session.

## No trusted origin shortcut in installed UserPromptSubmit input

Both UserPromptSubmit builders `nxn` and `UWe` at **207145500–207146200** contain this shape:

```javascript
{...nc(...),hook_event_name:"UserPromptSubmit",prompt:..., ...!1,
 session_title:Ku(...)}
```

The `s` source argument passed to `UWe` is not added to the object in this build. `...!1` adds no properties. There is no emitted `origin`, `turnOrigin`, or `source` field in these builders or `nc`. A schema earlier in the binary accepts optional `source`, but schema capability is not evidence that this runtime emits it. Moreover, actual desktop human rows have `promptSource:"sdk"`, so SDK source alone would not identify a human even if exposed.

Do not derive authority from `prompt` text, `session_title`, absent metadata, the SDK label, or known-looking wake prefixes. Prefix rejection can remain defense in depth but cannot positively classify a human.

## Incident records

Transcript: `C:\Users\Admin\.claude\projects\C--Users-Admin-Desktop-CODE-salework-auto\911a9b54-6895-4373-8e7c-6d4df6f22686.jsonl`.

All four rows below have `type:user`, exact `sessionId:911a9b54-6895-4373-8e7c-6d4df6f22686`, `origin:{kind:human}`, `turnOrigin:human`, `promptSource:sdk`, string content, and no true `isMeta`. User body text was not copied.

| Transcript line | Prompt ID | Message timestamp UTC | TraoDoi unknown origin timestamp UTC | Diagnostic location / hook PID |
| --- | --- | --- | --- | --- |
| 3467 | 24e40c82-7fc5-400f-8c96-9424ada6da56 | 09:15:30.140 | 09:15:30.889559 | previous.jsonl:7585–7587 / 5688 |
| 3616 | 646814e2-2978-436c-8bac-663a1afb81ef | 10:05:41.197 | 10:05:41.959189 | current jsonl:41–43 / 47212 |
| 3633 | b5ec4cc9-265c-4db7-9aa7-07256923d2bd | 10:29:06.425 | 10:29:07.184334 | current jsonl:101–103 / 23944 |
| 3804 | 170018cc-5116-4a99-b313-8496468ca612 | 10:56:30.228 | 10:56:30.970916 | current jsonl:155–157 / 68580 |

Diagnostic files are `C:\Users\Admin\.traodoi\hook-diagnostics.previous.jsonl` and `C:\Users\Admin\.traodoi\hook-diagnostics.jsonl`. Each listed process has parent 31160, version 2.0.7, event UserPromptSubmit, `origin:unknown`, then `reason:prompt_origin_unknown` and exit code 0. These diagnostics do not contain the hook input prompt ID, so historical pairing here is by session/event/time, not a saved raw-payload proof. The readable executable establishes the ordering that explains this pattern.

An additional same-ID user row at transcript line 3575 has `isMeta:true`, list content, and no human origin. It is not independent authority and demonstrates that simply taking the latest row with a matching promptId can encounter injected/meta material.

The virtualized Claude `logs` directory exists but the enumerated main logs are last written 2026-09-05 or earlier; they did not supply a 2026-10-05 hook/disk-write trace. No replacement live experiment was run.

## Recommended fix and regression criteria

1. At UserPromptSubmit, keep the exact current `(session_id, prompt_id, transcript_path, project)` as pending when the envelope cannot yet be read. Do not bind or claim a connection. Every later UserPromptSubmit supersedes or clears earlier pending state before any scheduled/background/empty early return.
2. At PreToolUse, require nonempty hook session/prompt/transcript identity to exactly match pending. Verify a real user envelope for that prompt with trusted human origin and existing rejection rules. Reject subagent events. Bounded transcript polling is meaningful here because UserPromptSubmit has returned; unavailable data remains unknown.
3. At Stop, allow the same exact-ID verification as a no-tool fallback before the usual exact-owner listener handling. Never use pending ID in place of an absent or mismatched Stop ID. Delayed async Stop A cannot consume pending B.
4. Consume pending once under a lock, with an expiry and a compare/recheck of current pending and ownership state before changing the binding. A deferred event from an old session must not overtake an intervening newer ownership choice. Keep scheduled/background handling and CHOT/review permissions unchanged.
5. Once verified, use the appropriate later hook output contract to supply the connection notice/join instruction; this is still advisory preview, not a consuming TraoDoi read or a grant of execution authority.

Required failing lifecycle regression before implementation: begin with only prior rows, invoke UserPromptSubmit, assert no bind, append the exact human row **after the hook returns**, invoke exact matching PreToolUse, and assert one allowed connection. This models the observed implementation rather than assuming transcript persistence occurs during the hook's sleep.

Also cover: missing/mismatched event prompt ID; wrong session/transcript; latest historical human row; spoofed human JSON in content; system/meta/scheduled/task-notification origin; tool results reusing ID; subagent events; repeated PreToolUse/Stop; malformed/expired pending; pending A then human B then delayed Stop A; pending A then background C then delayed Stop A; ownership transferred in another session before deferred A; no-tool human via exact matching Stop; unavailable row at later hook without takeover. Existing background refusal tests must remain green.

## Evidence boundaries

- No current hook payload capture or filesystem event trace was available; live end-to-end behavior of the proposed change remains untested here.
- No guarantee is made that every Claude release or every alternate submission path has identical ordering. The offsets and hash pin this finding to the installed 2.1.281 executable and its SDK caller.
- `prompt_id` is present in the common payload when the request journal has it; absent IDs must fail closed. The static source does not justify manufacturing one.
- Final implementation, tests, full-suite verification, commit, and installation instructions are owned by the parent task. Nothing was installed or released by this investigator.
