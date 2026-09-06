# TraoDoi GUI Launcher Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the persistent black Windows Terminal tab when opening TraoDoi while preserving reliable CLI delivery under Codex PTY.

**Architecture:** Build the same packaged entrypoint twice: `TraoDoi.exe` with console mode `force` for hooks and agents, and `TraoDoi-GUI.exe` with console mode `disable` for the desktop shortcut. Merge only the GUI executable into the CLI runtime after proving all shared support files have identical names and hashes; include both executables in the signed runtime manifest.

**Tech Stack:** Python 3.14 standard library, `unittest`, Nuitka 4.2.1 standalone, NSIS 3.12, Windows PE subsystem verification.

---

### Task 1: Lock the dual-launcher build contract

**Files:**
- Modify: `test_traodoi_exe.py`
- Modify: `build_exe.py`

- [ ] **Step 1: Write failing tests for console modes and safe runtime merge**

Extend `BuildContractTests` so `nuitka_command(..., output_filename="TraoDoi.exe", console_mode="force")` contains the CLI filename/mode, while the GUI call contains `TraoDoi-GUI.exe` and `disable`. Add temporary CLI/GUI runtime trees and assert a merge copies only `TraoDoi-GUI.exe`; a mismatched support DLL must raise `ArtifactPolicyError`.

- [ ] **Step 2: Run tests and verify RED**

Run:

```powershell
python -m unittest test_traodoi_exe.BuildContractTests
```

Expected: failures because `nuitka_command` is fixed to one filename/mode and no checked merge helper exists.

- [ ] **Step 3: Parameterize the command and implement checked merge**

Change the signature to:

```python
def nuitka_command(interpreter, entrypoint, output_dir, report_path, *,
                   version=VERSION, output_filename="TraoDoi.exe",
                   console_mode="force"):
```

Add `_merge_gui_runtime(cli_runtime, gui_runtime)` that requires
`TraoDoi.exe`/`TraoDoi-GUI.exe`, compares every non-launcher relative path and
SHA-256, then copies only the GUI executable into the CLI runtime. Build the GUI
runtime under `build/exe/gui` with a separate compilation report before writing
the final manifest/build ID.

- [ ] **Step 4: Run focused tests and verify GREEN**

Run the command from Step 2 and require `OK`.

### Task 2: Make installer shortcut target the no-console launcher

**Files:**
- Modify: `test_traodoi_exe.py`
- Modify: `install.py`

- [ ] **Step 1: Write failing installer tests**

Make the test payload contain both EXEs. Assert hooks/Codex still reference
`TraoDoi.exe`, while shortcut target equals installed `TraoDoi-GUI.exe` with
arguments `--home <home> view`. Add a test that removes the GUI launcher,
rewrites the manifest, and verifies preflight fails before config/runtime
mutation.

- [ ] **Step 2: Run tests and verify RED**

```powershell
python -m unittest test_traodoi_exe.ExeInstallTransactionTests
```

Expected: shortcut assertions fail because the installer still targets hidden PowerShell.

- [ ] **Step 3: Implement direct GUI shortcut integration**

Require `gui_executable_name="TraoDoi-GUI.exe"` in `preflight_exe`. In
`install_exe`, keep command integration on the CLI executable and call
`shortcut_writer` with `app / gui_executable_name` plus
`["--home", str(paths["home"]), "view"]`. Remove the now-unused hidden
PowerShell launch helper.

- [ ] **Step 4: Run installer tests and verify GREEN**

Run the command from Step 2 and require `OK`.

### Task 3: Rebuild, install, and verify the real artifact

**Files:**
- Modify: `README-EXE.md`
- Regenerate: `build/exe/TraoDoi.dist/`
- Regenerate: `dist/exe/TraoDoi-Setup.exe`

- [ ] **Step 1: Update packaging documentation**

Document the dual-launcher contract and remove the claim that hidden PowerShell
prevents a console window.

- [ ] **Step 2: Run full source verification**

```powershell
python -m unittest discover -p "test_*.py"
python -m py_compile traodoi.py traodoi_bridge.py traodoi_exe.py install.py build_exe.py
git diff --check
```

Require all commands to succeed.

- [ ] **Step 3: Build and inspect PE subsystems**

Recreate the pinned temporary toolchain if absent, build runtime and Setup, and
verify the manifest. Read each PE optional header and require subsystem `3`
(`WINDOWS_CUI`) for `TraoDoi.exe` and `2` (`WINDOWS_GUI`) for
`TraoDoi-GUI.exe`.

- [ ] **Step 4: Install and verify integrations**

Record exact existing TraoDoi view/PowerShell PIDs, close only those processes,
run the new Setup, and reopen the desktop shortcut. Confirm hooks and Codex use
the CLI executable, the shortcut target is the GUI executable, Tk is visible,
and no PowerShell/Windows Terminal tab is created for TraoDoi.

- [ ] **Step 5: Repeat CLI PTY acceptance**

On an isolated TraoDoi home, invoke the installed CLI directly under the Codex
PTY. Require visible `join` output, the EXE-native post command, exit code `0`,
and cursor advancement only after delivery.

- [ ] **Step 6: Commit the scoped fix**

```powershell
git add -- build_exe.py install.py test_traodoi_exe.py README-EXE.md docs/superpowers/specs/2026-09-06-traodoi-exe-pty-delivery-fix-design.md docs/superpowers/plans/2026-09-06-traodoi-gui-launcher-fix.md
git commit -m "fix: separate TraoDoi GUI from console launcher" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
```
