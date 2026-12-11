"""macOS source installer for TraoDoi.

Installs the source runtime under ~/Library/Application Support/TraoDoi/app,
merges the TraoDoi Claude hooks and Codex AGENTS.md block (with backups) and
creates a launcher app. Every program runs with the pinned Python.org runtime,
so hooks, the CLI and the window never depend on PATH. Data in ~/.traodoi is
never removed. Shared transactional steps come from install.py.
"""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import plistlib
from xml.parsers.expat import ExpatError
import shlex
import shutil
import subprocess
import sys

import install as core
from install import InstallError, RUNTIME_FILES, VERSION, _fail
from traodoi_brand import DISPLAY_NAME

PYTHON = Path("/Library/Frameworks/Python.framework/Versions/3.14/bin/python3")
BUNDLE_ID = "vn.ndt.traodoi"
LAUNCHER_EXECUTABLE = "TraoDoi"
POSIX_COMMAND_NOTE = """On macOS, every generated action is one POSIX shell command whose paths are
already quoted. Run it unchanged once in your shell. Do not re-quote it, edit paths
or flags, or insert message text into shell source."""


def layout(source=None, env=None):
    env = os.environ if env is None else env
    user = Path(env.get("HOME") or Path.home())
    local = user / "Library" / "Application Support"
    source = Path(source or __file__).resolve()
    if source.is_file():
        source = source.parent
    return {
        "source": source,
        "local": local,
        "app": local / "TraoDoi" / "app",
        "home": Path(env.get("TRAODOI_HOME") or user / ".traodoi"),
        "claude": user / ".claude" / "settings.json",
        "codex": user / ".codex" / "AGENTS.md",
        "launcher": user / "Applications" / (DISPLAY_NAME + ".app"),
        "desktop": user / "Desktop" / (DISPLAY_NAME + ".app"),
    }


def _installed_script(value):
    if not isinstance(value, str) or not PurePosixPath(value).is_absolute():
        return False
    path = PurePosixPath(value)
    return (path.name == "traodoi.py" and path.parent.name == "app"
            and path.parent.parent.name == "TraoDoi")


def owned_mac_hook(hook):
    """A Claude hook this installer wrote: <python> <…/TraoDoi/app/traodoi.py> --home <dir> hook."""
    if not isinstance(hook, dict) or hook.get("type") != "command":
        return False
    executable, args = hook.get("command"), hook.get("args")
    if (not isinstance(executable, str) or not PurePosixPath(executable).is_absolute()
            or not isinstance(args, list) or not all(isinstance(arg, str) for arg in args)):
        return False
    return (PurePosixPath(executable).name.startswith("python")
            and len(args) in (4, 5) and _installed_script(args[0])
            and args[1] == "--home" and PurePosixPath(args[2]).is_absolute()
            and args[3] == "hook" and args[4:] in ([], ["--listen"]))


def merge_claude(raw, python, script, home, *, remove=False):
    return core.merge_claude_command(raw, core.command_spec(python, home, script),
                                     remove=remove, owned=owned_mac_hook)


def merge_codex(raw, python, script, home, *, remove=False):
    return core.merge_codex_command(raw, core.command_spec(python, home, script),
                                    remove=remove, command_note=POSIX_COMMAND_NOTE)


def probe_python(python):
    """The pinned runtime must be >= 3.11 with Tk; returns its Tk patch level."""
    try:
        result = subprocess.run(
            [str(python), "-I", "-c",
             "import sys, tkinter; assert sys.version_info >= (3, 11); "
             "print(tkinter.Tcl().eval('info patchlevel'))"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        _fail(f"Không chạy được Python {python} ({exc})",
              "cài Python 3.14 bản python.org (có Tk) rồi chạy lại")
    if result.returncode != 0:
        _fail(f"Python {python} thiếu Tk hoặc thấp hơn 3.11",
              "cài Python 3.14 bản python.org (có Tk) rồi chạy lại")
    return result.stdout.strip()


def probe_arm64(python, *, runner=subprocess.run):
    """CHỐT #327 M2: True on Apple Silicon once the pinned Python runs natively as arm64.

    LaunchServices starts a shell-script launcher under Rosetta (x86_64), which turns drag and
    drop off in the view. Intel Macs keep the plain launcher. hw.optional.arm64 stays 1 even
    when this installer itself runs under Rosetta.
    """
    try:
        machine = runner(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    if machine.returncode != 0 or machine.stdout.strip() != "1":
        return False
    try:
        result = runner(["/usr/bin/arch", "-arm64", str(python), "-I", "-c",
                         "import platform, tkinter; print(platform.machine())"],
                        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        _fail(f"Không chạy được Python {python} dạng arm64 ({exc})",
              "cài Python 3.14 bản python.org universal2 rồi chạy lại")
    if result.returncode != 0 or result.stdout.strip() != "arm64":
        _fail(f"Python {python} không chạy được dạng arm64 trên máy Apple Silicon",
              "cài Python 3.14 bản python.org universal2 rồi chạy lại")
    return True


def launcher_script(python, script, home, *, arm64=False):
    q = shlex.quote
    prefix = "/usr/bin/arch -arm64 " if arm64 else ""
    return ("#!/bin/sh\n"
            "# TraoDoi launcher written by install_mac.py; the runtime is pinned, no PATH lookup.\n"
            f"exec {prefix}{q(str(python))} -B {q(str(script))} --home {q(str(home))} view\n")


def launcher_plist():
    return {
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleName": DISPLAY_NAME,
        "CFBundleDisplayName": DISPLAY_NAME,
        "CFBundleExecutable": LAUNCHER_EXECUTABLE,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
    }


def _owned_launcher(path):
    try:
        with (Path(path) / "Contents" / "Info.plist").open("rb") as stream:
            return plistlib.load(stream).get("CFBundleIdentifier") == BUNDLE_ID
    except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
        return False


def write_launcher(path, python, script, home, *, arm64=False):
    path = Path(path)
    if path.exists() and not _owned_launcher(path):
        _fail(f"Đã có ứng dụng khác tại {path}", "đổi tên ứng dụng đó rồi chạy lại")
    staging = path.with_name(path.name + ".installing")
    shutil.rmtree(staging, ignore_errors=True)
    executable = staging / "Contents" / "MacOS" / LAUNCHER_EXECUTABLE
    executable.parent.mkdir(parents=True)
    with (staging / "Contents" / "Info.plist").open("wb") as stream:
        plistlib.dump(launcher_plist(), stream)
    executable.write_text(launcher_script(python, script, home, arm64=arm64), encoding="utf-8")
    executable.chmod(0o755)
    previous = path.with_name(path.name + ".previous")
    shutil.rmtree(previous, ignore_errors=True)
    if path.exists():
        os.replace(path, previous)
    os.replace(staging, path)
    shutil.rmtree(previous, ignore_errors=True)


def link_desktop(link, launcher, printer=print):
    link, launcher = Path(link), Path(launcher)
    if link.is_symlink() and Path(os.readlink(link)) == launcher:
        return
    if link.exists() or link.is_symlink():
        printer(f"Giữ nguyên {link} (không phải liên kết của TraoDoi); mở app trong {launcher.parent}.")
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(launcher, link)


def verify_installed(paths, python):
    result = subprocess.run(
        [str(python), "-B", "-c",
         "import traodoi, traodoi_agents, traodoi_antigravity, traodoi_session_lock, traodoi_sessions, traodoi_session_lock_ui, traodoi_keychain, traodoi_clipboard, traodoi_version; "
         "print(traodoi_version.VERSION)"],
        cwd=paths["app"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    if result.returncode != 0 or result.stdout.strip() != VERSION:
        _fail(f"Runtime vừa cài không chạy được ({result.stderr.strip()[-300:]})",
              "giữ backup, sửa lỗi rồi chạy lại")


def install_antigravity_plugin(paths, *, python=PYTHON, scope="project", project=None,
                               config_dir=None, backup_dir=None, enable_sidecar=False,
                               sidecar_project_id=None, prune_orphaned_project_id=None):
    script = paths["app"] / "traodoi.py"
    return core.install_antigravity_plugin(
        core.command_spec(python, paths["home"], script),
        scope=scope, project=project, config_dir=config_dir,
        backup_dir=backup_dir, enable_sidecar=enable_sidecar,
        sidecar_project_id=sidecar_project_id,
        prune_orphaned_project_id=(
            bool(enable_sidecar) if prune_orphaned_project_id is None else prune_orphaned_project_id
        ),
        command_note=POSIX_COMMAND_NOTE,
    )


def preflight(paths, *, python=PYTHON, python_probe=probe_python, codex_probe=None,
              writable_probe=core._writable, arm64_probe=probe_arm64):
    if sys.platform != "darwin" and python_probe is probe_python:
        _fail("install_mac.py chỉ dành cho macOS", "dùng INSTALL.cmd trên Windows")
    core._runtime_locations(paths)
    core.source_package_manifest(paths["source"])
    raw = {key: core._current_bytes(paths[key]) for key in ("claude", "codex")}
    from traodoi_autonomy import claude_hooks_runtime_version, runtime_version_for_path
    existing_ver = runtime_version_for_path(paths["app"]) if paths["app"].is_dir() else None
    core._require_safe_downgrade_target(
        paths["home"], existing_ver,
        config_dir=core._antigravity_config_dir(paths),
        action_label="cài nguồn macOS có khả năng rollback",
    )
    core._require_safe_downgrade_target(
        paths["home"], claude_hooks_runtime_version(raw["claude"], paths["home"]),
        config_dir=core._antigravity_config_dir(paths),
        action_label="cài nguồn macOS có khả năng giữ hook Claude cũ",
    )
    script = paths["app"] / "traodoi.py"
    merge_claude(raw["claude"], python, script, paths["home"])
    merge_codex(raw["codex"], python, script, paths["home"])
    for name in RUNTIME_FILES:
        if not (paths["source"] / name).is_file():
            _fail(f"Thiếu tệp nguồn {name}", "lấy lại trọn bộ mã nguồn TraoDoi")
    tk = python_probe(python)
    arm64 = arm64_probe(python) is True
    if codex_probe is None:
        from traodoi_bridge import resolve_codex_executable
        codex_probe = resolve_codex_executable
    codex = codex_probe()
    if not codex:
        _fail("Không tìm thấy Codex CLI (ChatGPT.app)", "cài hoặc mở ChatGPT/Codex rồi chạy lại")
    if paths["launcher"].exists() and not _owned_launcher(paths["launcher"]):
        _fail(f"Đã có ứng dụng khác tại {paths['launcher']}", "đổi tên ứng dụng đó rồi chạy lại")
    for path in (paths["app"].parent, paths["home"], paths["claude"].parent,
                 paths["codex"].parent, paths["launcher"].parent):
        if not writable_probe(path):
            _fail(f"Không có quyền ghi tại {path}", "chạy bằng tài khoản người dùng này")
    return {"raw": raw, "codex": codex, "tk": tk, "arm64": arm64}


def install(paths, *, python=PYTHON, probes=None, printer=print, verify=verify_installed):
    checks = preflight(paths, python=python, **(probes or {}))
    backup = core.backup_globals(paths, {**checks["raw"], "shortcut": None}, printer)
    step = "phục hồi runtime"
    try:
        core.recover_runtime(paths)
        step = "cài runtime"
        runtime = core.stage_runtime(paths, python)
        script = paths["app"] / "traodoi.py"
        payloads = {
            "claude": merge_claude(checks["raw"]["claude"], python, script, paths["home"]),
            "codex": merge_codex(checks["raw"]["codex"], python, script, paths["home"]),
        }
        for step in ("claude", "codex"):
            core._write_if_unchanged(paths[step], checks["raw"][step], payloads[step])
        step = "launcher"
        write_launcher(paths["launcher"], python, script, paths["home"], arm64=checks["arm64"])
        link_desktop(paths["desktop"], paths["launcher"], printer)
        step = "kiểm tra runtime"
        verify(paths, python)
        if runtime["previous"]:
            core._remove_runtime_dir(paths, runtime["previous"])
    except Exception as exc:
        printer(f"[LỖI] Bước {step} thất bại. Backup: {backup}. "
                "Hãy sửa điều kiện lỗi rồi chạy lại install_mac.py.")
        if isinstance(exc, InstallError):
            raise
        raise InstallError(str(exc)) from exc
    return {"backup": backup, "manifest": runtime["manifest"], "codex": checks["codex"],
            "tk": checks["tk"]}


def uninstall(paths, *, python=PYTHON, printer=print, allow_active_antigravity=False):
    """Remove hooks, the Codex block, launcher and runtime; keep ~/.traodoi data."""
    if not allow_active_antigravity:
        core._require_safe_downgrade_target(
            paths["home"], None,
            config_dir=core._antigravity_config_dir(paths),
            action_label="gỡ tích hợp TraoDoi 4.1.0",
        )
    raw = {key: core._current_bytes(paths[key]) for key in ("claude", "codex")}
    backup = core.backup_globals(paths, {**raw, "shortcut": None}, printer)
    script = paths["app"] / "traodoi.py"
    for key, merge in (("claude", merge_claude), ("codex", merge_codex)):
        if raw[key] is not None:
            core._write_if_unchanged(paths[key], raw[key],
                                     merge(raw[key], python, script, paths["home"], remove=True))
    if paths["desktop"].is_symlink() and Path(os.readlink(paths["desktop"])) == paths["launcher"]:
        paths["desktop"].unlink()
    if paths["launcher"].exists() and _owned_launcher(paths["launcher"]):
        shutil.rmtree(paths["launcher"])
    app, staging, previous = core._runtime_locations(paths)
    for path in (staging, previous):
        core._remove_runtime_dir(paths, path)
    if app.is_dir() and (app / "install-manifest.json").is_file():
        shutil.rmtree(app)
    return backup


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ["--uninstall"]):
        print("Dùng: install_mac.py [--uninstall]")
        return 2
    paths = layout()
    try:
        if argv == ["--uninstall"]:
            backup = uninstall(paths)
            print(f"Đã gỡ tích hợp TraoDoi; dữ liệu {paths['home']} được giữ. Backup: {backup}")
            return 0
        result = install(paths)
    except InstallError as exc:
        print(f"[LỖI] {exc}")
        return 1
    print(f"Đã cài TraoDoi {VERSION} tại: {paths['app']}")
    print(f"Mở bằng: {paths['launcher']} (liên kết trên Desktop) | Tk {result['tk']}")
    print(f"Codex CLI: {result['codex']} | Backup: {result['backup']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
