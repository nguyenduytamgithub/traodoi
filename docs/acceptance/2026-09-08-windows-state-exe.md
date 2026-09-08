# A1 harness — standalone Windows packaging

**Packaging and local guard checks: PASS, 2026-09-08. Cross-account A1 remains
pending.** This evidence supplements the A1 state-probe evidence; it does not
claim that two Windows accounts completed A → B → A → B.

This rebuilt artifact supersedes the build documented in commit `672d8ad`.
Review fixes separated control-file read failures from expected DPAPI rejection
and moved the clock observation before state mutation. The previous ZIP and
logs remain under `.local-test/windows-state/superseded-672d8ad/` for historical
comparison; the current deliverable uses the hashes below.

Compiled `tools/windows_state_probe.py` without modifying its logic. Source
SHA-256: `dc459e2f7ed35258143a140515eeea335dace0c2e646db5068367332782ddf57`.
The host was Windows 11 Pro 10.0.26200 x64, using CPython 3.14.5, Nuitka 4.2.1,
and zig 0.16.0 from the isolated A2 build environment.

## Build and portable bundle

Commands were run at
`C:\Users\Admin\Desktop\CODE\traodoi\.worktrees\claudegpt-offline-trial`:

```powershell
New-Item -ItemType Directory -Path .local-test/windows-state -Force | Out-Null
$probeZigCache = Join-Path (Get-Location) ('.local-test\windows-state\zig-cache-' + [guid]::NewGuid().ToString('N'))
$env:NUITKA_CACHE_DIR = Join-Path (Get-Location) '.local-test\crypto\nuitka-cache'
$env:ZIG_LOCAL_CACHE_DIR = Join-Path $probeZigCache 'local'
$env:ZIG_GLOBAL_CACHE_DIR = Join-Path $probeZigCache 'global'
.\.local-test\crypto\venv\Scripts\python.exe -m nuitka --mode=standalone --windows-console-mode=force --zig --assume-yes-for-downloads --python-flag=no_docstrings --python-flag=isolated --output-filename=WindowsStateProbe.exe --output-dir=.local-test/windows-state/build-reviewed --report=.local-test/windows-state/compilation-report.xml tools/windows_state_probe.py *> .local-test/windows-state/build.log
```

The build exited **0**. Both Zig compilation caches were fresh for this build,
following `build_exe.py::_run_nuitka`'s cache isolation requirement. The compiler
and download cache were reused from the local venv, without global dependency
changes. Exact resolved cache paths are in
`.local-test/windows-state/build-environment.json`.

The full `.dist` was packaged with Python's `zipfile`, using this archive layout:

```python
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
    for path in sorted(path for path in dist.rglob("*") if path.is_file()):
        output.write(path, Path("WindowsStateProbe") / path.relative_to(dist))
```

`dist` was `.local-test/windows-state/build-reviewed/windows_state_probe.dist`; `archive`
was `.local-test/windows-state/WindowsStateProbe.zip`. The archive contains the
whole `WindowsStateProbe/` directory, including `python314.dll` and support
libraries. Extract the whole directory before running `WindowsStateProbe.exe`.
No Python source, test state, account digest, or test output is included in it.

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `WindowsStateProbe.zip` | 8,850,674 | `4d9ea52bc5415dccee230703248967aed3a273b1a70b0fa6b8344353a8438edd` |
| `WindowsStateProbe.exe` | 6,702,080 | `0d49206e66f99302d9127a5d5f6fccd3cdc46024b1057f836fbe296040d96d3a` |

The runtime has **19 files, 22,106,912 bytes**. ZIP integrity passed, and each of
the 19 extracted files matched the corresponding build file byte for byte.

## Checks from the extracted ZIP

The EXE was launched from the ZIP's extracted directory, with an empty working
directory and `PATH=C:\Windows\System32`. Inherited Python/venv variables were
removed, and HOME/USERPROFILE/AppData/temp paths pointed to fresh local fixture
folders. Only selected Windows system variables were retained. Commands and the
complete child environment are in the JSON evidence below.

| Command | Observed exit | Result |
|---|---:|---|
| `WindowsStateProbe.exe --help` | 0 | Expected subcommands displayed |
| `WindowsStateProbe.exe init --parent <new temporary parent>` | 0 | `PASS`, `A-created`, fixture counter 10 |
| `WindowsStateProbe.exe B --parent <same parent> --root <printed root>` | 2 | `A1_BLOCKED: Run B under a different Windows account` |
| `WindowsStateProbe.exe init --parent <same parent> --root <parent>/unrelated` | 2 | `A1_BLOCKED: Use a dedicated acceptance leaf directly under the test parent` |

The parent directory was:

```text
.local-test/windows-state/accept-reviewed-csk_xxau/test-parent
```

The generated leaf was
`TraoDoi-Acceptance-162bfbab9ace40e395043722922d815a`. The harness initialized its
DPAPI fixture and changed permissions only on that newly created test leaf.
`--parent` was explicit, so the default ProgramData location was not used.

`state.bin` was byte-identical before and after same-user B rejection, with
SHA-256 `cfe6a10cde5a3201edf6f98a42677e4fae3e6facea80e1c304035efccd6a597a`.
The unrelated directory retained exactly its original `canary.txt` and bytes.
The counter is a fixture value; it is not a product trial counter.

## Retained evidence and limits

All generated files are under `.local-test/windows-state/`, excluded from Git:

| Evidence file | SHA-256 |
|---|---|
| `build.log` | `93624aee219ba6bcbabeb87e3402c3c7512095b087188d855c1fa036dbe478f9` |
| `compilation-report.xml` | `d83070214879f65d241aa1281ada87c61281d630963ce8aaf5b525693abed8f6` |
| `packaging-acceptance.json` | `090b7aebda48bd1186ebdfbf2a03929a7dd6b28bf0b382baf5d6e17a9b95aed7` |

The JSON retains full commands/stdout/stderr, source/EXE/ZIP hashes, the runtime
inventory, fixture path, and state-preservation result. The ZIP is ready to copy
to the separate Windows test host that lacks Python. That host must still run
its own acceptance: this packaging test ran on the existing host with an
isolated process environment, not on a clean Windows installation.

No account was created, no second account was impersonated, and no real machine
license state or installed TraoDoi application was used. A1's required
cross-account DPAPI/ACL/state/lock evidence and the complete product acceptance
remain separate, unfinished checks. The ZIP is a test harness, not a product
release or installer.
