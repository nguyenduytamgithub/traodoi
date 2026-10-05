# L2 — GUI heartbeat gap, 2026-10-05, May_Chinh

Read-only investigation by delegated Codex agent, observed approximately 18:03–18:10 Asia/Bangkok. Source baseline: `57532a2bbfc22db78515184bfbc42ab09eb94236`. No bridge join/bind/post, process control, installation, live-state write or production-code change was performed. This report is the sole authored deliverable.

## KẾT QUẢ

The evidence establishes **loss of the root GUI heartbeat**, followed later by a new GUI process. It does **not establish whether PID 48024 crashed, hung, was forcibly terminated, or closed while its close-state write failed**. No demonstrated GUI defect warrants an L2 production patch or invented crash regression test.

The last heartbeat inferred from the hook is about **16:08:33.767 +07**. At **16:09:03.818 +07**, the already-running Claude listener rejected that root app after its age exceeded 30 seconds, released its lock, and exited successfully with reason `unbound`. This is direct incident evidence for the separate L1 listener-recovery work. The GUI restart mechanism remains a separate question.

The normal close callback writes `heartbeat_at=0` before destroying the window. A successfully persisted close sentinel would produce a vastly larger heartbeat age than the observed `30.051`. Thus the observed transition was expiration of a real heartbeat, not observation of a successfully written close sentinel. However, the callback deliberately suppresses errors in that write: this observation **cannot rule out a normal window close whose state write failed**.

## BẰNG CHỨNG

All wall-clock times below are on 2026-10-05, UTC+07 unless explicitly marked UTC.

| Observation | Evidence |
|---|---|
| Claude listener PID 61748 was waiting against the root app at 15:47:34.350 | `C:\Users\Admin\.traodoi\hook-diagnostics.previous.jsonl:7565-7568`: input cwd was `salework-auto\.worktrees\multi-profile-node-coordinator`, `project_resolved` was root `c:\users\admin\desktop\code\salework-auto`, then `waiting`, channel `20261004-1934-chao-nhe`, `after=49`, `timeout=32390`. |
| Real heartbeat aged out at 16:09:03.818 | Same file, line 7581: UTC `2026-10-05T09:09:03.818137+00:00`, `phase=unbound`, `reason=heartbeat_stale`, `app_pid=48024`, `heartbeat_age=30.051`. Subtracting rounded age gives approximately `09:08:33.767137Z`; this is a derived timestamp, not a separately recorded heartbeat sample. |
| Listener actually stopped | Same file, lines 7582–7583: `lock_released` at `09:09:03.819326Z`, then `exit`, `reason=unbound`, `code=0` at `09:09:03.820274Z`. |
| Later `app_missing` does not prove root app-file deletion | Same file, line 7600 at 16:20:08.649 and `hook-diagnostics.jsonl:46` at 17:06:15.790 name the **hook worktree**, not the resolved root. Their `app_pid` is null. Treat this as the separate L4 project-resolution/diagnostics evidence, not proof that the root JSON disappeared. |
| New GUI process | `Get-CimInstance Win32_Process`: PID 22764, parent 11204 (`sihost.exe`), creation `17:24:05.218013`, executable `C:\Users\Admin\AppData\Local\TraoDoi\app\TraoDoi-GUI.exe`, arguments `--home C:\Users\Admin\.traodoi view`. Parent/command line do not identify the human actor or prove which UI action launched it. |
| Later second executable is a worker | PID 80072, parent 22764, creation `17:49:11.462452`, same executable with `--home C:\Users\Admin\.traodoi telegram-worker`. It is not a second `view` process. No PID 48024 appeared in the current process query. |
| Root app is currently present | `C:\Users\Admin\.traodoi\apps\8ff8798cae98f46c9528bf9c37ed8e93ef89b1ba1f9bee81028cfccec518383e.json` named root `salework-auto`, PID 22764 and a current heartbeat. This is current-state evidence only. |
| Current installation identity | `C:\Users\Admin\AppData\Local\TraoDoi\app\runtime-manifest.json`: version `2.0.7`, build ID `798002026e85dcda6654324c`. This read does not independently prove every binary hash or the loaded source contents. |
| No artifact evidence of replacement during the gap | GUI EXE creation `14:55:42.9369988`, last write `14:50:26`; CLI EXE creation `14:55:42.9439881`, last write `14:48:42`; manifest creation `14:55:44.0752299`, last write `14:50:32`. Of 955 recursively enumerated runtime files, zero had creation or last-write time after 15:00. Timestamps are evidence against an ordinary replacement during the gap, not a complete installer execution audit. |
| No current-day GUI refresh traceback | `C:\Users\Admin\.traodoi\view_error.log` is 10,038 bytes, last write `2026-09-30T09:35:37.7060769+07:00`. Its last exceptions are older `PermissionError` atomic replacements of app state. They are not evidence of an October 5 failure. |
| Event Viewer did not identify a TraoDoi crash | Queried every Application event in 15:50–17:30: 20 events, no TraoDoi crash/hang entry. The sole WER 1001 at 17:04:35 is `RADAR_PRE_LEAK_64`, product `Codex Web GPT.exe`, version `6.1.4.0`, not TraoDoi. Absence is not proof of no crash. |
| No machine sleep/restart event in the queried System window | 42 System events in 15:50–17:30; providers/IDs were DistributedCOM 10016 (33), Kernel-General 16 (1), WindowsUpdateClient 44 (2), NetBT 4311 (4), Service Control Manager 7040 (2). No 41/42/107/109/6005/6006/6008/1074 was present. WindowsUpdateClient 44 at 16:54:04 and 17:21:00 only says Windows Update started downloading. This is not evidence of a TraoDoi update. |
| No Defender termination evidence in window | Defender Operational had only client-health event 1151 at 16:01:13 and 17:01:13; no event naming TraoDoi in the selected window. Protections were not changed. |
| No retained matching crash artifact found | No TraoDoi-named item under `C:\ProgramData\Microsoft\Windows\WER\ReportArchive`, `ReportQueue`, or `C:\Users\Admin\AppData\Local\CrashDumps`. `Win32_ReliabilityRecords` query for 14:40–17:30 produced no TraoDoi match. Per-user WER ReportArchive/ReportQueue paths did not exist. |
| No matching command found in a bounded agent-log check | Checked JSONL entries dated 15:50–16:15 in `C:\Users\Admin\.codex\sessions\2026\10\05` and the same-day modified Claude project logs for `traodoi` and `salework-auto`, looking for `TraoDoi`, `48024`, `Stop-Process`, `taskkill`. Only generic Codex environment/instruction entries matched; no target process-control command was found. This is bounded coverage, not an all-program actor audit. |

### Source interpretation

CodeGraph was synchronized for the explicit worktree; a focused two-file explore was followed by `node cmd_view` and bounded source ranges. Immutable baseline source was cross-checked with `git show 57532a2bbfc22db78515184bfbc42ab09eb94236:traodoi.py`.

- `traodoi.py:3327`: GUI refresh writes app state with `touch_app`.
- `traodoi.py:3453-3473`: `safe_refresh` catches ordinary exceptions, appends `view_error.log`, and schedules another refresh. This does not protect against a native crash, termination, indefinite blocking, or an error while logging.
- `traodoi.py:3475-3497`: `close_view` attempts Telegram cleanup, writes `touch_app(..., pid=os.getpid(), now=0)` in an exception-suppressing block, clears the owner, closes the lock, and destroys the root. It is installed as `WM_DELETE_WINDOW` callback.
- `traodoi_bridge.py:202-203`: `_app_live` uses heartbeat age `<=30`; it does not prove the named process is alive.
- `traodoi_bridge.py:229-242`: `touch_app` stores the explicit `now` unchanged. Therefore `now=0` is a zero sentinel, not the current time.

These are source-behavior observations at the stated baseline, not a claim that the compiled runtime was instrumented or that its close callback ran during the incident.

### Rechecking the main evidence

Read only; these commands do not consume bridge state:

```powershell
Get-CimInstance Win32_Process -Filter "Name='TraoDoi-GUI.exe' OR ProcessId=11204 OR ProcessId=48024" |
  Select-Object Name,ProcessId,ParentProcessId,CreationDate,ExecutablePath,CommandLine

Get-WinEvent -FilterHashtable @{
  LogName='Application'; StartTime=[datetime]'2026-10-05 15:50'; EndTime=[datetime]'2026-10-05 17:30'
} | Select-Object TimeCreated,ProviderName,Id,Message

Get-WinEvent -FilterHashtable @{
  LogName='System'; StartTime=[datetime]'2026-10-05 15:50'; EndTime=[datetime]'2026-10-05 17:30'
} | Group-Object ProviderName,Id | Select-Object Name,Count

Get-Item -LiteralPath 'C:\Users\Admin\.traodoi\view_error.log'
```

For stable forensic references, read the specific JSONL lines above and compare their timestamp, phase and reason. The current diagnostic log can grow or rotate; current process/app-state observations can also change. Do not run join, bind or a listener to reproduce the historical event.

## CÒN VƯỚNG

1. There is no historical process-exit receipt, dump, close-state receipt or heartbeat sample stream that assigns the cause of PID 48024's heartbeat loss. A heartbeat lapse alone cannot distinguish a stopped GUI from a blocked GUI. The new process proves a later launch, not continuous absence for the entire interval.
2. Security process auditing (4688/4689) could not be inspected: the current token returned `To access the 'Security' log start PowerShell with elevated user rights. Error: Attempted to perform an unauthorized operation.` No self-elevation or protection change was attempted. Sysmon Operational and WER-Diag Operational logs were not present. Even privileged access would not guarantee the historical process events were enabled/retained.
3. No GUI-crash fix is justified by these results. Do not label L1 recovery as a fix for the unknown GUI shutdown cause. A future recurrence could be classified with an already-approved process-exit/close-receipt capture, but this investigation did not install or activate one.

