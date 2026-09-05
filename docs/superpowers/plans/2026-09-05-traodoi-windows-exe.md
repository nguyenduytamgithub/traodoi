# TraoDoi Windows EXE Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Execute inline in the existing `codex/traodoi-thin-v1` worktree; do not delegate implementation. Claude reviews the final uncommitted working tree only.

**Goal:** Build a private per-user `TraoDoi-Setup.exe` for Windows 10/11 x64 whose installed runtime needs no Python and preserves TraoDoi's current CLI, GUI, hook, storage, and reply behavior.

**Architecture:** Compile a build-only `traodoi_exe.py` entrypoint with Nuitka 4.2.1 in standalone mode. A custom NSIS 3.12 setup extracts the standalone payload to its private temporary directory and runs that temporary `TraoDoi.exe` to verify, stage, swap, and integrate the installed runtime. Reuse and parameterize the owned configuration primitives in `install.py`; never edit `traodoi.py`.

**Tech Stack:** CPython 3.14 x64, Nuitka 4.2.1, Nuitka `tk-inter`, NSIS 3.12, Python standard library, `unittest`, Windows PowerShell 5.1+, Microsoft Defender CLI.

---

## File map

- Create `traodoi_exe.py`: compiled entrypoint, manifest verification, hidden EXE install command, exact exit-code boundary.
- Modify `install.py`: generic command descriptors, Python/EXE hook ownership, EXE integration, arbitrary-manifest staging, best-effort previous cleanup.
- Create `build_exe.py`: deterministic build command, runtime manifest generation, allowlist/privacy/source checks, NSIS invocation.
- Create `TraoDoi.nsi`: per-user bootstrap that extracts to `$PLUGINSDIR`, runs the temporary compiled helper, and propagates its exit code.
- Create `requirements-build.txt`: pin `Nuitka==4.2.1`; no build dependency becomes a runtime dependency.
- Create `test_traodoi_exe.py`: all new unit/contract tests; existing test modules remain unchanged unless a current source-installer assertion must be extended for dual hook ownership.
- Create `README-EXE.md`: build, support, diagnosis, acceptance evidence, and unsigned-SmartScreen limitation.
- Build only `build/exe/**` and `dist/exe/TraoDoi-Setup.exe`; these are artifacts, not implementation commits.
- Never modify `traodoi.py` or `traodoi_bridge.py` for this package.

## Task 1: Lock the entrypoint and runtime manifest contract

**Files:**
- Create: `test_traodoi_exe.py`
- Create: `traodoi_exe.py`

- [x] **Step 1: Record the protected source hash**

Run:

```powershell
Get-FileHash -Algorithm SHA256 .\traodoi.py
```

Expected SHA-256:

```text
98C6028DDE534446695FC4EFCFC174677D3D16B2FE43D0C53A25558CB644438D
```

- [x] **Step 2: Write failing entrypoint tests**

Add tests that import `traodoi_exe` while patching `traodoi.main` and assert exact argv and return-code forwarding:

```python
def test_entrypoint_forwards_argv_and_exact_exit_code(self):
    with patch("traodoi.main", return_value=2) as main:
        self.assertEqual(2, traodoi_exe.main(["--home", "X", "hook"]))
    main.assert_called_once_with(["--home", "X", "hook"])
```

Add a subprocess assertion that the module boundary turns the returned `2` into process exit code `2`; use a temporary stub `traodoi.py` earlier on `PYTHONPATH` so the test does not execute a real hook.

- [x] **Step 3: Write failing manifest tests**

The wished-for API is:

```python
manifest = traodoi_exe.create_runtime_manifest(runtime, version="1.0.0", build_id="abc")
traodoi_exe.write_runtime_manifest(runtime, manifest)
verified = traodoi_exe.verify_runtime(runtime)
```

Assert:

- nested relative paths are sorted and hashed;
- `runtime-manifest.json` is metadata, not a file entry;
- missing, extra, or changed files fail;
- any `.py` or `.pyc` file fails even if listed;
- absolute paths and `..` cannot appear in manifest keys;
- build ID, version, architecture and Nuitka version are present.

- [x] **Step 4: Run the focused tests and confirm RED**

```powershell
py -3.14 -m unittest `
  test_traodoi_exe.EntryPointTests `
  test_traodoi_exe.RuntimeManifestTests
```

Expected: import/name failures because `traodoi_exe.py` and its API do not exist.

- [x] **Step 5: Implement the minimal entrypoint and manifest API**

Use this dispatch boundary:

```python
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--exe-verify-runtime"]:
        verify_runtime(Path(argv[1]))
        return 0
    if argv[:1] == ["--exe-install"]:
        return install_exe_cli(argv[1:])
    import traodoi
    return traodoi.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
```

Validate internal argument counts before indexing and print an actionable Vietnamese error to `stderr` with nonzero exit. Use SHA-256 streaming reads and JSON UTF-8 with sorted relative POSIX keys.

- [x] **Step 6: Run focused tests and confirm GREEN**

Use the Step 4 command. Expected: all methods in both classes pass.

Do not commit production changes; the owner requires Claude to review the final uncommitted working tree.

## Task 2: Parameterize owned integration for Python and EXE commands

**Files:**
- Modify: `install.py`
- Modify: `test_traodoi_exe.py`
- Verify: `test_traodoi.py`

- [x] **Step 1: Write failing hook migration tests**

Build a Claude fixture containing:

1. one unrelated command hook;
2. one installed Python TraoDoi hook;
3. one installed EXE TraoDoi hook;
4. arbitrary top-level fields.

Call the new API:

```python
command = install.command_spec(exe_path, home)
payload = install.merge_claude_command(raw, command)
```

Assert all old TraoDoi forms are removed, unrelated hooks remain byte/structure equivalent, and exactly one EXE hook is present per event. Add negative cases for a similarly named foreign executable and malformed hook args.

- [x] **Step 2: Write failing Codex marker and shortcut tests**

Use:

```python
block = install.merge_codex_command(raw, install.command_spec(exe_path, home))
install.create_command_shortcut(shortcut, exe_path, ["--home", str(home), "view"], app)
```

Assert the managed block contains quoted `TraoDoi.exe` commands with no `python.exe` or `traodoi.py`, preserves the full current reply contract, and the `.lnk` target/arguments round-trip exactly through `Shell.Application` for Unicode paths.

- [x] **Step 3: Run focused tests and confirm RED**

```powershell
py -3.14 -m unittest `
  test_traodoi_exe.ExeHookMigrationTests `
  test_traodoi_exe.ExeShortcutTests
```

Expected: missing `command_spec`, `merge_claude_command`, `merge_codex_command`, and `create_command_shortcut`.

- [x] **Step 4: Implement a single command abstraction**

Use an immutable tuple or frozen dataclass with these fields:

```python
CommandSpec(executable: Path, prefix_args: tuple[str, ...], home: Path)
```

For Python, `prefix_args=(str(installed_traodoi_py),)`; for EXE,
`prefix_args=()`. Build every hook, Codex command and shortcut from the same
`command_spec`. The factory signature is `command_spec(executable, home,
script=None)`; only the optional Python script becomes a prefix argument. Keep the
old public functions as compatibility wrappers so all source-installer tests
continue to call their existing signatures.

Update `owned_claude_hook` to recognize only these exact shapes:

```text
python*.exe <absolute app\traodoi.py> --home <home> hook
TraoDoi.exe --home <home> hook
```

Do not claim ownership by basename alone when path/arguments do not match the
installed TraoDoi layout.

- [x] **Step 5: Run focused and source-installer regression tests**

```powershell
py -3.14 -m unittest `
  test_traodoi_exe.ExeHookMigrationTests `
  test_traodoi_exe.ExeShortcutTests `
  test_traodoi.TraoDoiInstallerTests
```

Expected: all tests pass; source installer still emits Python hooks and a pythonw shortcut.

## Task 3: Add transactional EXE installation from a temporary payload

**Files:**
- Modify: `traodoi_exe.py`
- Modify: `install.py`
- Modify: `test_traodoi_exe.py`

- [x] **Step 1: Write failing install-state tests**

Create temporary payload, user, local app data, home, Claude/Codex configs and
desktop. Cover separate methods for:

- fresh install;
- source-Python install upgraded to EXE;
- rerun of the same build;
- update to a different build;
- corrupted payload manifest;
- `app.previous` locked during best-effort cleanup;
- different-build update while a stale previous directory cannot be removed;
- configuration changed after preflight;
- failure after runtime promotion;
- Unicode and spaces in the user profile.

Inject file operations and shortcut writer for deterministic lock/failure tests.
Never touch `%USERPROFILE%`, `%LOCALAPPDATA%` or the real desktop.

- [x] **Step 2: Run the install-state tests and confirm RED**

```powershell
py -3.14 -m unittest test_traodoi_exe.ExeInstallTransactionTests
```

Expected: `install_exe` and the runtime state transitions do not exist.

- [x] **Step 3: Implement EXE preflight before mutation**

The API is:

```python
result = install.install_exe(payload, paths, executable_name="TraoDoi.exe",
                             step_hook=None, shortcut_writer=None, printer=print)
```

It must verify payload manifest, parse both global configs, validate exact runtime
locations, resolve Codex and PowerShell, test writable parents, and snapshot global
bytes before creating `app.installing` or backups.

- [x] **Step 4: Implement stage/swap/integrate**

Copy exactly the manifest file set to `app.installing`, reverify there, then use
the existing guarded `app`/`app.installing`/`app.previous` locations. Promote
runtime before writing config. Integration must backup, compare-before-write,
merge EXE hooks/marker, and create the EXE shortcut.

Cleanup behavior:

```python
try:
    remove_previous()
except PermissionError:
    printer("Bản cũ đang được một phiên Claude giữ; sẽ dọn ở lần cài sau.")
```

Only swallow the exact locked-file cleanup case after every required install step
has succeeded. All earlier failures remain nonzero and actionable.

- [x] **Step 5: Wire the hidden entrypoint command**

`TraoDoi.exe --exe-install <payload-dir>` calls `install.install_exe`, prints the
installed path/build ID/backup path and the warning to reopen Claude sessions, then
returns `0`. It catches only `InstallError` at the CLI boundary and returns `1`.

- [x] **Step 6: Run transaction and full source tests**

```powershell
py -3.14 -m unittest test_traodoi_exe.ExeInstallTransactionTests
py -3.14 -m unittest discover -p "test_*.py"
```

Expected: focused tests and all baseline/new tests pass.

- [x] **Step 7: Measure the first EXE production delta**

```powershell
git diff --numstat 8d39124 -- traodoi_exe.py install.py test_traodoi_exe.py
(Get-Content -LiteralPath traodoi_exe.py).Count
(Get-Content -LiteralPath install.py).Count
```

Report wrapper/manifest/integration line costs separately. Do not invent a hard
cap or compress code at this checkpoint.

## Task 4: Define and test the reproducible build contract

**Files:**
- Create: `requirements-build.txt`
- Create: `build_exe.py`
- Modify: `test_traodoi_exe.py`
- Create: `README-EXE.md`

- [x] **Step 1: Write failing build-command tests**

Assert `build_exe.nuitka_command(...)` returns an argv list containing exactly:

```text
-m nuitka
--mode=standalone
--enable-plugin=tk-inter
--windows-console-mode=attach
--zig
--python-flag=no_docstrings
--output-filename=TraoDoi.exe
--report=<absolute build report path>
--product-name=TraoDoi
--product-version=1.0.0.0
--file-version=1.0.0.0
traodoi_exe.py
```

The build command must use the selected interpreter explicitly and must not use
`shell=True`, onefile, PyInstaller or automatic installer creation.

- [x] **Step 2: Write failing artifact-policy tests**

The API is:

```python
build_exe.verify_runtime_tree(dist_dir)
build_exe.verify_private_artifact(setup_path, report_path)
```

Assert rejection of `.py`, `.pyc`, `.git`, `.codegraph`, test files, docs/plans,
`C:\Users\Admin`, `salework-auto`, current thread IDs, and files not covered by the
runtime manifest. Assert accepted binary/DLL/Tcl/Tk files are not decoded as text.

- [x] **Step 3: Run build-contract tests and confirm RED**

```powershell
py -3.14 -m unittest test_traodoi_exe.BuildContractTests
```

Expected: missing `build_exe.py` and build policy functions.

- [x] **Step 4: Implement build orchestration**

`requirements-build.txt` contains exactly:

```text
Nuitka==4.2.1
```

`build_exe.py` creates only validated `build/exe` and `dist/exe` paths, runs Nuitka
through an argv list, creates `runtime-manifest.json` after standalone output is
complete, verifies it, then invokes `makensis.exe /V4 /WX /INPUTCHARSET UTF8` with explicit `/D`
definitions before the script path. It prints exact commands, tool versions,
artifact paths and SHA-256 without secrets.

- [x] **Step 5: Document build and support commands**

`README-EXE.md` records Python 3.14 x64, Nuitka 4.2.1, NSIS 3.12, the exact build
command, runtime verify command, Defender command, unsigned SmartScreen limitation,
and the requirement to reopen Claude after update.

- [x] **Step 6: Run focused tests and syntax checks**

```powershell
py -3.14 -m unittest test_traodoi_exe.BuildContractTests
py -3.14 -m py_compile traodoi_exe.py build_exe.py install.py test_traodoi_exe.py
git diff --check
```

Expected: tests pass, syntax succeeds, diff check is clean.

## Task 5: Install the isolated build toolchain and run the prototype gate

**Files:**
- Build environment only: a temporary virtual environment outside the repository
- Build artifact only: `build/exe/TraoDoi.dist/**`

- [x] **Step 1: Create an isolated build environment**

```powershell
$toolRoot = Join-Path $env:TEMP 'traodoi-exe-toolchain'
$venv = Join-Path $toolRoot 'py314'
New-Item -ItemType Directory -Force $toolRoot | Out-Null
py -3.14 -m venv $venv
& "$venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r .\requirements-build.txt
& "$venv\Scripts\python.exe" -m nuitka --version
```

Expected: Nuitka reports `4.2.1`; no package is installed into the user's global
Python interpreters. Record free disk space before setup and the exact size of
`$toolRoot` after each added tool.

- [x] **Step 2: Inventory the compiler and NSIS without changing the machine**

```powershell
Get-Command cl.exe, clang-cl.exe, zig.exe, makensis.exe -ErrorAction SilentlyContinue
```

Also inspect only documented install locations for an already installed supported
compiler and NSIS 3.12. Record executable paths and versions. Do not run
`winget install`, modify `PATH`, install PyInstaller, or accept an automatic compiler
download during this inventory step.

- [x] **Step 3: Resolve missing tools through the explicit installation gate**

Prefer an official tool distribution that can remain wholly under `$toolRoot`, set
its caches under `$toolRoot`, and document its source and integrity evidence. If a
supported compiler or NSIS cannot be used without installing outside `$toolRoot`,
stop and ask the project owner first. The request must state:

- exact product and version;
- authoritative download source;
- expected download and disk footprint (label estimates as estimates);
- exact install scope and paths;
- uninstall command and any remaining cache cleanup command.

After an approved installation, record actual disk deltas and replace estimates in
`README-EXE.md`. This gate applies even though building the artifact itself is
authorized; it prevents silently expanding that authority to system-wide software.

- [x] **Step 4: Build the standalone prototype only**

Run `build_exe.py --runtime-only` with the venv Python. If Nuitka requests a
compiler download, do not accept it unless Step 3 already authorized that exact
tool and location. Keep download/cache paths under `$toolRoot` whenever supported,
and record the compiler name/version in the compilation report.

Expected output: `build/exe/TraoDoi.dist/TraoDoi.exe`, Tcl/Tk data, DLLs,
`runtime-manifest.json`, and a compilation report outside the runtime directory.

- [x] **Step 5: Run automated compiled-runtime probes**

```powershell
& .\build\exe\TraoDoi.dist\TraoDoi.exe --help
& .\build\exe\TraoDoi.dist\TraoDoi.exe --exe-verify-runtime .\build\exe\TraoDoi.dist
```

Run a temporary-home hook test that passes JSON on stdin, checks stdout/stderr and
asserts a known hook failure returns exactly `2`. Copy only the runtime directory
to a fresh temporary path and repeat after making the source checkout unavailable
to that process. Also run `TraoDoi.exe --exe-verify-runtime` directly from a fresh
temporary extraction directory, matching the location and execution pattern used
by Setup rather than inferring that behavior from the repository build directory.

- [x] **Step 6: Run manual compiled-runtime probes**

1. Launch `TraoDoi.exe view` from Explorer and observe whether a black console flashes.
2. Confirm the Tkinter GUI opens and refreshes.
3. Start a waiting hook from the standalone directory.
4. Rename the directory while it waits.
5. Wake it and record whether it completes, fails, or loses late imports.

Do not infer these results from CPython or Nuitka flags.

- [x] **Step 7: Scan the standalone runtime with Defender**

Resolve the host's `MpCmdRun.exe` and run a custom scan over the standalone
directory. Record command, exit code and Defender output. A malware detection,
missing Tcl/Tk, lost CLI output, wrong exit code or unacceptable console flash is
a hard stop before NSIS work.

- [x] **Step 8: Record cleanup without destroying acceptance evidence**

Add the measured `$toolRoot` size and exact cleanup command to `README-EXE.md`.
Keep the isolated toolchain until Task 8 has rebuilt the final artifact; afterward
it may be removed recursively by its exact validated absolute path. Never delete a
broad `%TEMP%` directory or an unresolved environment-variable target.

## Task 6: Build and test the custom NSIS setup

**Files:**
- Create: `TraoDoi.nsi`
- Modify: `test_traodoi_exe.py`
- Modify: `build_exe.py`

- [x] **Step 1: Write failing NSIS contract tests**

Assert the script contains:

```text
RequestExecutionLevel user
SetShellVarContext current
$PLUGINSDIR
ExecWait
$LOCALAPPDATA\TraoDoi
```

Assert it does not contain `RequestExecutionLevel admin`, network/download
instructions, source files, a hardcoded user path, Salework, or direct JSON/AGENTS
editing. Assert `ExecWait` invokes the temporary `TraoDoi.exe --exe-install` and
propagates nonzero status to an actionable Vietnamese failure message.

- [x] **Step 2: Run NSIS contract tests and confirm RED**

```powershell
py -3.14 -m unittest test_traodoi_exe.NsisContractTests
```

Expected: `TraoDoi.nsi` is absent.

- [x] **Step 3: Implement the minimal NSIS bootstrap**

The script extracts the verified standalone tree to
`$PLUGINSDIR\TraoDoiRuntime`, calls:

```text
"$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe" --exe-install "$PLUGINSDIR\TraoDoiRuntime"
```

and displays success only for exit `0`. It does not create config, shortcut or
installed files itself; the compiled helper owns those transactional operations.

- [x] **Step 4: Compile NSIS with warnings as errors**

```powershell
& $makensis '/V4' '/WX' `
  "/DRUNTIME_DIR=$((Resolve-Path '.\build\exe\TraoDoi.dist').Path)" `
  "/DOUTPUT_FILE=$((Resolve-Path '.\dist\exe').Path)\TraoDoi-Setup.exe" `
  '.\TraoDoi.nsi'
```

Expected: exit `0` and one `dist/exe/TraoDoi-Setup.exe`.

- [x] **Step 5: Run setup against an isolated Windows user layout**

Use an isolated test entrypoint/environment so no real Claude/Codex config or
desktop is mutated. Assert installed runtime verifies, hooks/marker/shortcut are
exactly one, Python source integration is removed, rerun is idempotent, and a
deliberately malformed config causes nonzero setup without overwriting it.

- [x] **Step 6: Run the full automated suite**

```powershell
py -3.14 -m unittest discover -p "test_*.py"
py -3.14 -m py_compile install.py traodoi.py traodoi_bridge.py traodoi_exe.py build_exe.py test_traodoi.py test_traodoi_bridge.py test_traodoi_exe.py
git diff --check
```

Expected: zero failures/errors and no syntax/diff errors.

## Task 7: Enforce scope, gather evidence and request Claude review

**Files:**
- Verify every modified/created implementation file
- Do not commit implementation yet

- [x] **Step 1: Prove protected files are unchanged**

```powershell
git diff --exit-code af1ab35 -- traodoi.py traodoi_bridge.py
Get-FileHash -Algorithm SHA256 .\traodoi.py
```

Expected: empty diff and baseline SHA-256
`98C6028DDE534446695FC4EFCFC174677D3D16B2FE43D0C53A25558CB644438D`.

- [x] **Step 2: Audit source and privacy boundaries**

```powershell
rg -n "C:\\Users\\Admin|salework-auto|20260905-1636-|campaign_" `
  traodoi_exe.py install.py build_exe.py TraoDoi.nsi README-EXE.md
Get-ChildItem -Recurse .\build\exe\TraoDoi.dist -File | `
  Where-Object { $_.Extension -in '.py','.pyc' }
```

Expected: no personal/project/thread leak and no source files in runtime.

- [x] **Step 3: Verify artifact and scan final Setup**

Run runtime verification, compute SHA-256 for Setup, scan Setup and installed
runtime with Defender, and retain Nuitka/NSIS logs. Record SmartScreen behavior
separately; an unsigned reputation warning is not reported as malware detection.

- [x] **Step 4: Report measured size and line budget**

```powershell
git diff --numstat 8d39124 -- `
  traodoi_exe.py install.py build_exe.py TraoDoi.nsi `
  requirements-build.txt README-EXE.md test_traodoi_exe.py
Get-Item .\dist\exe\TraoDoi-Setup.exe | Select-Object Length
```

Break down wrapper/manifest, integration, build, NSIS, docs and tests. Propose a
hard cap from the measured result before any review-driven expansion.

Measured after review: wrapper/manifest 226 lines; installer integration net
+247 lines; build orchestration 199 lines; NSIS 45 lines; build pin 1 line; docs
90 lines; tests 888 lines. Production delta is 718 lines, below the 825-line hard
cap; the owner must explicitly approve any expansion beyond that cap.

- [x] **Step 5: Hand Claude the exact uncommitted review package**

Provide baseline/head SHAs, complete diff, test counts, exact commands/exit codes,
prototype manual observations, rename result, Defender results, Setup SHA-256,
runtime inventory, line counts and every deferred risk. Ask for review only; Claude
must not edit files.

- [x] **Step 6: Address review with TDD**

For each blocker, first add a failing test that reproduces it, confirm RED, apply
the minimum fix and rerun focused/full tests. A second fix for the same root cause
requires returning to the design instead of stacking another patch.

Claude reported `APPROVE, không blocker`. The one Important finding was a future
contract gap: the wake rewrite test used a hand-written producer string. Replaced
that fixture with output generated by the real protected `traodoi.cmd_hook` path;
the focused contract test passes without modifying `traodoi.py`. A separate UI
probe found NSIS decoding the UTF-8 script as ACP. Added failing source/build
encoding tests, then fixed the script declaration and forced `/INPUTCHARSET UTF8`.
The full source suite now reports 90 tests passing.

## Task 8: Final verification, implementation commit and clean-machine acceptance

**Files:**
- Commit after Claude reports no blocker
- Deliver: `dist/exe/TraoDoi-Setup.exe`

- [x] **Step 1: Rebuild from reviewed bytes**

Delete only the validated `build/exe` and `dist/exe` artifact directories, rebuild
runtime and Setup, then rerun Task 7 Steps 1–4. Verify the rebuilt Setup SHA-256 and
record whether the build is byte-reproducible; do not claim reproducibility if the
hash changes because of timestamps or NSIS metadata.

The clean rebuild produced runtime build ID `d3b7db33f599a0b9c0831bc1` and Setup
SHA-256 `BC5E393FFF4BB66560383C1D14B2388897E63EFC1AC34972F32D20774AD04E6B`
at 8,611,528 bytes. The prototype hash differs, and reviewed NSIS/build inputs
changed before this rebuild, so byte reproducibility is not claimed.

- [x] **Step 2: Create one normal implementation commit**

Stage only reviewed source, tests and docs; never stage `build/`, `dist/`, compiler
caches or reports. Use:

```powershell
git commit -m "feat: add TraoDoi Windows EXE installer" `
  -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```

Never amend or force-push.

- [x] **Step 3: Run clean-machine acceptance**

On Windows 10/11 x64 without Python:

1. Run the single Setup as a normal user.
2. Open the installed shortcut and select a project.
3. Create/open fresh Claude and Codex sessions and bind them.
4. Verify a user message receives one saved response from each authorized agent.
5. Update from the source-Python install and from the previous EXE build.
6. Verify hooks/marker remain single, history under `.traodoi` is preserved, and
   the reopen-Claude warning is visible.
7. Run diagnosis against one deliberately corrupted runtime file.

Acceptance used an isolated per-user layout on the Windows x64 build host with a
PATH that contained Codex, PowerShell and Windows system tools but no Python. It
passed Python-hook -> prior-EXE -> final-EXE upgrades, same-build rerun, runtime
verify/help, one saved Claude and Codex reply, singleton hooks/markers, history and
shortcut preservation, malformed-config rollback, and corrupted-runtime failure.
The standalone GUI/shortcut selection and waiting-hook rename behavior were
verified in the prototype gate. A separate pristine Windows 10/11 VM was not
available, so this is a clean-environment surrogate rather than a physical-VM run.

- [x] **Step 4: Hand off the artifact**

Provide absolute Setup path, SHA-256, size, supported Windows architecture,
Defender result, unsigned SmartScreen caveat, known rename/waiting-hook behavior,
and the three recipient steps: run Setup, open TraoDoi, select the project.
