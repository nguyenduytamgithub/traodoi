"""Project-scoped standing permission for read-only agent discussion.

Callers must enforce owner authority before changing policy, and re-read policy
before consuming a revision-fenced request. This module never binds a session or
changes thread/cursor state.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys

from traodoi_agents import uses_antigravity, work_participants
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    _process_birth,
    _project_state_transaction,
    canonical_project,
    process_alive,
    read_mapping,
    read_project_window_owner,
    write_mapping_atomic,
)
from traodoi_version import version_tuple


class AutonomyPolicyError(ValueError):
    """Policy is malformed, disabled, blocked, or has a stale revision."""


_FIELDS = {"version", "project", "enabled", "revision", "blocked"}
_V2_GUARD_FIELDS = {"version", "guard", "project"}
_V2_GUARD_NAME = "antigravity_active_work"
_GUARD_PRESENT = object()


def _make_v2_guard(project: str) -> dict:
    return {"version": 2, "guard": _V2_GUARD_NAME, "project": project}


def _is_v2_guard(policy, project=None) -> bool:
    return (
        isinstance(policy, dict)
        and set(policy) == _V2_GUARD_FIELDS
        and type(policy.get("version")) is int and policy["version"] == 2
        and policy.get("guard") == _V2_GUARD_NAME
        and isinstance(policy.get("project"), str) and bool(policy["project"])
        and (project is None or policy["project"] == project)
    )


def _validate(policy, project=None):
    if (not isinstance(policy, dict) or set(policy) != _FIELDS
            or type(policy.get("version")) is not int or policy["version"] != 1
            or not isinstance(policy.get("project"), str) or not policy["project"]
            or (project is not None and policy["project"] != project)
            or type(policy.get("enabled")) is not bool
            or type(policy.get("blocked")) is not bool
            or type(policy.get("revision")) is not int or policy["revision"] < 0):
        raise AutonomyPolicyError("Invalid project autonomy policy")
    return dict(policy)


def _canonical(project):
    try:
        return canonical_project(project)
    except (InvalidStateError, OSError, TypeError, ValueError) as exc:
        raise AutonomyPolicyError("Invalid autonomy project") from exc


def _policy_path(home, project):
    key = hashlib.sha256(project.encode("utf-8")).hexdigest()
    return Path(home) / "autonomy" / f"{key}.json"


def _policy_v2_path(home, project):
    """Option A extension for autonomy policy while an Antigravity-group work is active."""
    key = hashlib.sha256(project.encode("utf-8")).hexdigest()
    return Path(home) / "autonomy_v2" / f"{key}.json"


def _read_path(path, project):
    try:
        with path.open("r", encoding="utf-8") as handle:
            policy = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AutonomyPolicyError(f"Cannot read autonomy policy: {path}") from exc
    return _validate(policy, project)


def _read_legacy_or_guard(home, project):
    """Return validated v1 policy dict (default rev=0 if absent), or _GUARD_PRESENT."""
    path = _policy_path(home, project)
    try:
        with path.open("r", encoding="utf-8") as handle:
            policy = json.load(handle)
    except FileNotFoundError:
        return {"version": 1, "project": project, "enabled": False,
                "revision": 0, "blocked": False}
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AutonomyPolicyError(f"Cannot read autonomy policy: {path}") from exc
    if _is_v2_guard(policy, project):
        return _GUARD_PRESENT
    return _validate(policy, project)


def _read(home, project):
    policy = _read_path(_policy_path(home, project), project)
    if policy is None:
        return {"version": 1, "project": project, "enabled": False,
                "revision": 0, "blocked": False}
    return policy


def _active_channel_for_project(home, project) -> str | None:
    """Best-effort read of this project's active channel from apps/<hash>.json."""
    try:
        app_path = RuntimePaths(Path(home)).app_file(project)
        raw = app_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        ch = data.get("channel") if isinstance(data, dict) else None
        if isinstance(ch, str) and ch and Path(ch).name == ch and ch not in (".", ".."):
            return ch
    except (OSError, UnicodeError, ValueError, InvalidStateError):
        pass
    return None


def _inspect_thread_for_project(path: Path, project: str, *, is_active_channel: bool) -> bool:
    """Inspect one thread file without reading/parsing non-v2 or foreign bodies.

    Reads only the first non-empty line (``meta``) for non-Antigravity works
    because ``participants`` is locked on ``meta``. Raises
    ``AutonomyPolicyError`` if this project's own active channel or Antigravity
    work history is unreadable or corrupt.
    """
    try:
        handle = path.open("rb")
    except FileNotFoundError:
        return False
    except OSError as exc:
        if is_active_channel:
            raise AutonomyPolicyError(f"Cannot read project history for autonomy policy: {path}") from exc
        return False
    with handle:
        meta = None
        for raw_line in handle:
            if not raw_line.strip():
                continue
            try:
                ev = json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                if is_active_channel:
                    raise AutonomyPolicyError(f"Corrupt project history for autonomy policy: {path}") from exc
                return False
            if isinstance(ev, dict) and ev.get("kind") == "meta":
                meta = ev
            break
        if meta is None:
            return False
        if not uses_antigravity(work_participants([meta])):
            return False
        thread_project = meta.get("project") if isinstance(meta.get("project"), str) else ""
        try:
            belongs_to_project = bool(thread_project) and canonical_project(thread_project) == project
        except (InvalidStateError, OSError, TypeError, ValueError):
            belongs_to_project = False
        if not belongs_to_project and not is_active_channel:
            status = "open"
            migrated_here = False
            for raw_line in handle:
                if b"meta_update" not in raw_line and b"\\u" not in raw_line:
                    continue
                try:
                    ev = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                if not isinstance(ev, dict) or ev.get("kind") != "meta_update":
                    continue
                if isinstance(ev.get("project"), str):
                    try:
                        migrated_here = canonical_project(ev["project"]) == project
                    except (InvalidStateError, OSError, TypeError, ValueError):
                        migrated_here = False
                if isinstance(ev.get("status"), str):
                    if not (ev.get("status") == "awaiting_decision"
                            and ev.get("reason") == "het vong phan bien"):
                        status = ev["status"]
            return migrated_here and status != "closed"
        status = "open"
        still_belongs = belongs_to_project
        for raw_line in handle:
            if not raw_line.strip():
                continue
            try:
                ev = json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise AutonomyPolicyError(f"Corrupt Antigravity work history for autonomy policy: {path}") from exc
            if not isinstance(ev, dict) or ev.get("kind") != "meta_update":
                continue
            if isinstance(ev.get("project"), str):
                try:
                    still_belongs = canonical_project(ev["project"]) == project
                except (InvalidStateError, OSError, TypeError, ValueError):
                    still_belongs = False
            if isinstance(ev.get("status"), str):
                if not (ev.get("status") == "awaiting_decision"
                        and ev.get("reason") == "het vong phan bien"):
                    status = ev["status"]
        return still_belongs and status != "closed"


def _active_work_uses_antigravity(home, project) -> bool:
    """Return True if any open work for ``project`` has an Antigravity participant group.

    Checks this project's bound active channel first (O(1), avoiding all
    unrelated histories on the common path). Falls back to a line-1-only
    ``meta`` scan so non-Antigravity histories are never read past their first
    line and corrupt UTF-8/JSON in foreign histories never breaks this project,
    while own active channel / own v2 corruption fails closed.
    """
    threads_dir = Path(home) / "threads"
    if not threads_dir.is_dir():
        return False
    active_channel = _active_channel_for_project(home, project)
    checked_name = None
    if active_channel is not None:
        checked_name = f"{active_channel}.jsonl"
        if _inspect_thread_for_project(threads_dir / checked_name, project, is_active_channel=True):
            return True
    try:
        with os.scandir(threads_dir) as entries:
            names = sorted(
                entry.name for entry in entries
                if entry.name.endswith(".jsonl") and entry.name != checked_name and entry.is_file()
            )
    except OSError:
        return False
    for name in names:
        if _inspect_thread_for_project(threads_dir / name, project, is_active_channel=False):
            return True
    return False


def active_antigravity_works(home) -> list[dict]:
    """List open Antigravity-group works (and fail-closed unreadable thread files) in ``home``.

    Reads only line 1 (``meta``) of non-Antigravity works so unrelated bodies are never
    scanned or parsed. Any unreadable/corrupt ``threads/`` directory, line-1 header, or
    Antigravity work metadata is returned as an ``unreadable=True`` blocker rather than
    silently treated as absent.
    """
    threads_dir = Path(home) / "threads"
    if not threads_dir.exists():
        return []
    if not threads_dir.is_dir():
        return [{"thread": "threads", "project": "", "unreadable": True, "reason": "threads path is not a directory"}]
    found = []
    try:
        with os.scandir(threads_dir) as entries:
            names = sorted(
                entry.name for entry in entries
                if entry.name.endswith(".jsonl") and entry.is_file()
            )
    except OSError as exc:
        return [{"thread": "threads", "project": "", "unreadable": True, "reason": str(exc)}]
    for name in names:
        path = threads_dir / name
        try:
            with path.open("rb") as handle:
                meta = None
                saw_line = False
                for raw_line in handle:
                    if not raw_line.strip():
                        continue
                    saw_line = True
                    ev = json.loads(raw_line.decode("utf-8"))
                    if not isinstance(ev, dict):
                        raise ValueError("line 1 is not a JSON object")
                    if ev.get("kind") == "meta":
                        meta = ev
                    break
                if not saw_line:
                    continue
                if meta is None or not uses_antigravity(work_participants([meta])):
                    continue
                status = "open"
                proj = meta.get("project") if isinstance(meta.get("project"), str) else ""
                for raw_line in handle:
                    if not raw_line.strip():
                        continue
                    if b"meta_update" not in raw_line and b"\\u" not in raw_line:
                        continue
                    ev = json.loads(raw_line.decode("utf-8"))
                    if not isinstance(ev, dict) or ev.get("kind") != "meta_update":
                        continue
                    if isinstance(ev.get("project"), str):
                        proj = ev["project"]
                    if isinstance(ev.get("status"), str) and not (
                            ev.get("status") == "awaiting_decision"
                            and ev.get("reason") == "het vong phan bien"):
                        status = ev["status"]
                if status != "closed":
                    found.append({"thread": path.stem, "project": proj})
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            found.append({"thread": path.stem, "project": "", "unreadable": True, "reason": str(exc)})
    return found


_MIN_ANTIGRAVITY_VERSION = (4, 1, 0)
_VERSION_ASSIGN_RE = re.compile(r'^\s*VERSION\s*=\s*["\']([0-9]+(?:\.[0-9]+)*)["\']', re.M)


def active_policy_guards(home) -> list[dict]:
    """List remaining version-2 guards, ``autonomy_v2`` files, or unreadable/incompatible policy files."""
    home = Path(home)
    found = []
    seen = set()
    autonomy_dir = home / "autonomy"
    if autonomy_dir.exists():
        if not autonomy_dir.is_dir():
            found.append({"kind": "autonomy_unreadable", "path": str(autonomy_dir), "project": "", "reason": "not a directory"})
        else:
            try:
                paths_list = sorted(autonomy_dir.glob("*.json"))
            except OSError as exc:
                found.append({"kind": "autonomy_unreadable", "path": str(autonomy_dir), "project": "", "reason": str(exc)})
                paths_list = []
            for path in paths_list:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, ValueError) as exc:
                    found.append({"kind": "autonomy_unreadable", "path": str(path), "project": "", "reason": str(exc)})
                    continue
                if _is_v2_guard(data):
                    entry = {"kind": "v2_guard", "path": str(path), "project": data["project"]}
                    found.append(entry)
                    seen.add(data["project"])
                else:
                    try:
                        _validate(data)
                    except AutonomyPolicyError as exc:
                        found.append({"kind": "autonomy_unreadable", "path": str(path), "project": "", "reason": str(exc)})
    v2_dir = home / "autonomy_v2"
    if v2_dir.exists():
        if not v2_dir.is_dir():
            found.append({"kind": "autonomy_v2_unreadable", "path": str(v2_dir), "project": "", "reason": "not a directory"})
        else:
            try:
                v2_paths = sorted(v2_dir.glob("*.json"))
            except OSError as exc:
                found.append({"kind": "autonomy_v2_unreadable", "path": str(v2_dir), "project": "", "reason": str(exc)})
                v2_paths = []
            for path in v2_paths:
                proj = ""
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("project"), str):
                        proj = data["project"]
                except (OSError, UnicodeError, ValueError):
                    pass
                if not proj or proj not in seen:
                    found.append({"kind": "autonomy_v2", "path": str(path), "project": proj})
    return found


def _known_projects_in_home(home) -> list[str]:
    home = Path(home)
    projects = []
    seen = set()

    def _add(proj):
        if isinstance(proj, str) and proj and proj not in seen:
            seen.add(proj)
            projects.append(proj)

    for folder in ("apps", "autonomy", "autonomy_v2"):
        directory = home / folder
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        _add(data.get("project"))
                except (OSError, UnicodeError, ValueError):
                    continue
    bindings = home / "bindings.json"
    if bindings.is_file():
        try:
            data = json.loads(bindings.read_text(encoding="utf-8"))
            for proj in (data.get("projects") or {}):
                _add(proj)
        except (OSError, UnicodeError, ValueError):
            pass
    return projects


def installed_antigravity_plugins(home, *, config_dir=None, projects=None) -> list[dict]:
    """Detect TraoDoi-owned Antigravity plugins and standalone sidecar registrations for ``home``."""
    from install import (
        inspect_antigravity_plugin_dir,
        inspect_antigravity_sidecar_dir,
        is_owned_standalone_sidecar_id,
    )
    try:
        norm_home = os.path.normcase(str(Path(home).resolve()))
    except OSError:
        norm_home = os.path.normcase(os.path.abspath(str(home)))
    found = []
    if config_dir is not None:
        cfg_root = Path(config_dir)
        global_plugin = cfg_root / "plugins" / "traodoi"
        gp_other_or_foreign = False
        if global_plugin.exists():
            p_info = inspect_antigravity_plugin_dir(global_plugin)
            if p_info["owned"] and p_info["home"] == norm_home:
                found.append({"scope": "global", "kind": "plugin_dir", "path": str(global_plugin)})
            else:
                gp_other_or_foreign = True
        ignored_sidecar_keys = set()
        sidecars_root = cfg_root / "sidecars"
        if sidecars_root.is_dir():
            try:
                entries = sorted(sidecars_root.iterdir(), key=lambda p: p.name)
            except OSError:
                found.append({"scope": "global", "kind": "sidecars_dir_unreadable", "path": str(sidecars_root)})
                entries = []
            for entry in entries:
                if not is_owned_standalone_sidecar_id(entry.name):
                    continue
                s_info = inspect_antigravity_sidecar_dir(entry)
                if s_info["owned"] and s_info["home"] == norm_home:
                    found.append({"scope": "global", "kind": "sidecar_dir", "id": entry.name, "path": str(entry)})
                elif s_info.get("unreadable"):
                    found.append({"scope": "global", "kind": "sidecar_unreadable", "id": entry.name, "path": str(entry)})
                elif (entry / "sidecar.json").is_file():
                    ignored_sidecar_keys.add(entry.name)
        cfg_file = cfg_root / "config.json"
        if cfg_file.is_file():
            try:
                cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
                if isinstance(cfg, dict):
                    if isinstance(cfg.get("plugins"), dict) and "traodoi" in cfg["plugins"] and not gp_other_or_foreign:
                        found.append({"scope": "global", "kind": "config_plugin_key", "path": str(cfg_file)})
                    if isinstance(cfg.get("sidecars"), dict):
                        if "traodoi/traodoi-bridge" in cfg["sidecars"] and not gp_other_or_foreign:
                            found.append({
                                "scope": "global", "kind": "config_sidecar_key",
                                "key": "traodoi/traodoi-bridge", "path": str(cfg_file),
                            })
                        for sc_key in sorted(cfg["sidecars"]):
                            if is_owned_standalone_sidecar_id(sc_key) and sc_key not in ignored_sidecar_keys:
                                found.append({
                                    "scope": "global", "kind": "config_sidecar_key",
                                    "key": sc_key, "path": str(cfg_file),
                                })
            except (OSError, UnicodeError, ValueError):
                found.append({"scope": "global", "kind": "config_unreadable", "path": str(cfg_file)})
    all_projects = list(projects or ()) + _known_projects_in_home(home)
    seen_dirs = set()
    for proj in all_projects:
        try:
            pdir = Path(proj) / ".agents" / "plugins" / "traodoi"
            norm = os.path.normcase(str(pdir))
            if norm in seen_dirs:
                continue
            seen_dirs.add(norm)
            if pdir.exists():
                p_info = inspect_antigravity_plugin_dir(pdir)
                if p_info["owned"] and p_info["home"] == norm_home:
                    found.append({"scope": "project", "kind": "plugin_dir", "project": str(proj), "path": str(pdir)})
        except OSError:
            continue
    return found


def antigravity_downgrade_blockers(home, *, config_dir=None, projects=None) -> dict:
    """Return active AGY works, remaining v2 policy guards, and installed AGY plugins."""
    return {
        "active_works": active_antigravity_works(home),
        "policy_guards": active_policy_guards(home),
        "installed_plugins": installed_antigravity_plugins(home, config_dir=config_dir, projects=projects),
    }


def has_downgrade_blockers(blockers: dict) -> bool:
    return bool(blockers.get("active_works") or blockers.get("policy_guards") or blockers.get("installed_plugins"))


def format_downgrade_blockers(blockers: dict) -> str:
    parts = []
    if blockers.get("active_works"):
        tids = ", ".join(
            f"{item['thread']}[không đọc được]" if item.get("unreadable") else item["thread"]
            for item in blockers["active_works"]
        )
        parts.append(f"công việc Antigravity đang mở/không xác minh được ({tids})")
    if blockers.get("policy_guards"):
        paths = ", ".join(
            f"{Path(item['path']).name}[{item['kind']}]" if item.get("kind") != "v2_guard" else Path(item["path"]).name
            for item in blockers["policy_guards"]
        )
        parts.append(f"guard/chính sách chưa hoàn trả hoặc không đọc được ({paths})")
    if blockers.get("installed_plugins"):
        locs = ", ".join(item["path"] for item in blockers["installed_plugins"])
        parts.append(f"plugin Antigravity còn cài ({locs})")
    return "; ".join(parts)


def runtime_version_for_path(target) -> tuple[int, ...] | None:
    """Inspect the actual runtime version from manifest/build-info/source file, never dir names."""
    if not target:
        return None
    try:
        path = Path(target)
    except (TypeError, ValueError):
        return None

    def _parse_json_version(json_path: Path) -> tuple[int, ...] | None:
        if not json_path.is_file():
            return None
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            ver = data.get("version") if isinstance(data, dict) else None
            return version_tuple(ver) if isinstance(ver, str) else None
        except (OSError, UnicodeError, ValueError):
            return None

    def _parse_py_version(py_path: Path) -> tuple[int, ...] | None:
        if not py_path.is_file():
            return None
        try:
            text = py_path.read_text(encoding="utf-8")
            m = _VERSION_ASSIGN_RE.search(text)
            return version_tuple(m.group(1)) if m else None
        except (OSError, UnicodeError, ValueError):
            return None

    try:
        if path.is_dir():
            for candidate in (
                path / "runtime-manifest.json",
                path / "install-manifest.json",
                path / "Contents" / "Resources" / "build-info.json",
            ):
                ver = _parse_json_version(candidate)
                if ver is not None:
                    return ver
            return _parse_py_version(path / "traodoi_version.py")
        if path.is_file():
            if path.name.lower() == "traodoi.py":
                return _parse_py_version(path.parent / "traodoi_version.py")
            # Compiled executable (Windows EXE or macOS bundle binary)
            for candidate in (
                path.parent / "runtime-manifest.json",
                path.parent / "install-manifest.json",
            ):
                ver = _parse_json_version(candidate)
                if ver is not None:
                    return ver
            if path.parent.name == "MacOS" and path.parent.parent.name == "Contents":
                ver = _parse_json_version(path.parent.parent / "Resources" / "build-info.json")
                if ver is not None:
                    return ver
            return None
    except OSError:
        return None
    return None


def _extract_claude_hook_home_and_target(hook: dict) -> tuple[str | None, str | None]:
    """Extract (--home, target_path) from a TraoDoi Claude hook entry if owned."""
    if not isinstance(hook, dict) or hook.get("type") != "command":
        return None, None
    cmd = hook.get("command")
    args = hook.get("args")
    if not isinstance(cmd, str) or not cmd or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return None, None
    if "hook" not in args:
        return None, None
    try:
        home_idx = args.index("--home")
        hook_home = args[home_idx + 1]
    except (ValueError, IndexError):
        return None, None
    if home_idx == 1 and Path(args[0]).name.lower() == "traodoi.py":
        return hook_home, args[0]
    if home_idx == 0 and Path(cmd).name.lower() in ("traodoi.exe", "traodoi"):
        return hook_home, cmd
    return None, None


_REQUIRED_CLAUDE_HOOK_EVENTS = ("SessionStart", "Stop", "UserPromptSubmit", "PreToolUse")


def claude_hooks_runtime_version(raw_settings_bytes, home) -> tuple[int, ...] | None:
    """Return the lowest verified runtime version across all 4 required Claude hooks for ``home``.

    Returns ``None`` if settings are missing/unreadable, any required hook event is absent
    for ``home``, or any owned hook targeting ``home`` has an unknown/unverified version.
    """
    if raw_settings_bytes is None:
        return None
    try:
        data = json.loads(raw_settings_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    hooks_map = data.get("hooks")
    if not isinstance(hooks_map, dict):
        return None
    home_path = Path(home)
    try:
        canonical_home = os.path.normcase(str(home_path.resolve()))
    except OSError:
        canonical_home = os.path.normcase(os.path.abspath(str(home_path)))
    seen_events: set[str] = set()
    versions: list[tuple[int, ...]] = []
    for event_name, groups in hooks_map.items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            entries = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(entries, list):
                continue
            for entry in entries:
                hook_home, target = _extract_claude_hook_home_and_target(entry)
                if not hook_home or not target:
                    continue
                try:
                    norm_hook_home = os.path.normcase(str(Path(hook_home).resolve()))
                except OSError:
                    norm_hook_home = os.path.normcase(os.path.abspath(hook_home))
                if norm_hook_home != canonical_home:
                    continue
                ver = runtime_version_for_path(target)
                if ver is None:
                    return None
                seen_events.add(str(event_name))
                versions.append(ver)
    if not versions or any(ev not in seen_events for ev in _REQUIRED_CLAUDE_HOOK_EVENTS):
        return None
    return min(versions)


def _read_process_command(pid: int) -> list[str] | None:
    """Best-effort read-only inspection of a live process's command line."""
    try:
        if os.name == "nt":
            from traodoi_install_session import WindowsBackend
            return WindowsBackend().command(int(pid))
        if sys.platform == "darwin":
            try:
                from traodoi_mac_install_session import MacBackend
                argv = MacBackend(Path.home() / ".traodoi").raw_command(int(pid))
                if argv:
                    return list(argv)
            except (OSError, ValueError, RuntimeError, ImportError):
                pass
        import shlex
        import subprocess
        result = subprocess.run(
            ["/bin/ps", "-ww", "-o", "command=", "-p", str(int(pid))],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=3,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return shlex.split(result.stdout.strip())
    except Exception:
        return None


def _script_from_command(argv) -> str | None:
    if isinstance(argv, str):
        import shlex
        try:
            argv = shlex.split(argv, posix=(os.name != "nt"))
        except ValueError:
            return None
    if not isinstance(argv, (list, tuple)):
        return None
    for token in argv:
        if isinstance(token, str) and Path(token).name.lower() == "traodoi.py":
            return token
    return None


def _expected_claude_listener_paths(paths: RuntimePaths, canonical_proj: str) -> set[str]:
    expected: set[str] = set()
    try:
        app_data = read_mapping(paths.app_file(canonical_proj))
        if isinstance(app_data, dict) and isinstance(app_data.get("claude_session"), str) and app_data["claude_session"]:
            expected.add(os.path.normcase(str(paths.claude_listener_file(canonical_proj, app_data["claude_session"]))))
    except (InvalidStateError, OSError, ValueError):
        pass
    bindings_path = paths.home / "bindings.json"
    if bindings_path.is_file():
        try:
            bindings = json.loads(bindings_path.read_text(encoding="utf-8"))
            entry = (bindings.get("projects") or {}).get(canonical_proj) if isinstance(bindings, dict) else None
            if isinstance(entry, dict):
                sid = entry.get("claude_session")
                if isinstance(sid, str) and sid:
                    expected.add(os.path.normcase(str(paths.claude_listener_file(canonical_proj, sid))))
        except (OSError, UnicodeError, ValueError):
            pass
    return expected


ANTIGRAVITY_H1_LIMITATION = (
    "Giới hạn H1: quyền tự động hiện chỉ áp cho phiên con bootstrap và phiên 'Antigravity mới' "
    "do Sidecar tạo trong project managed; phiên chính Antigravity có sẵn của người dùng khi nhận wake "
    "chưa được tự cấp quyền và sẽ đo riêng ở bước sau."
)

_ANTIGRAVITY_PERMISSION_GUIDANCE = (
    "Cập nhật agent_permissions (workspace_uris + access_grants READY tối thiểu) trong sidecar.json "
    "và để Antigravity nạp lại vào config.json (sidecars[<id>].resolvedPermissions) cùng "
    "projects/<managed>.json (permissionGrants.permissionGrants.allow) trước khi mở việc nhóm Antigravity."
)


def _grants_cover_cwd(grants, *, is_windows: bool) -> bool:
    if not isinstance(grants, list):
        return False
    sample = "(Get-Location).Path" if is_windows else "pwd"
    for item in grants:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if text.startswith("command(regex:") and text.endswith(")"):
            pattern = text[len("command(regex:"):-1]
            try:
                if re.search(pattern, sample):
                    return True
            except re.error:
                continue
        elif text.startswith("command(") and text.endswith(")"):
            inner = text[len("command("):-1].strip()
            if inner == sample:
                return True
    return False


def _grants_cover_file_path(grants, expected_grant_path: str, *, tool: str = "write_file", is_windows: bool) -> bool:
    if not isinstance(grants, list):
        return False
    prefix = f"{tool}("
    expected = expected_grant_path.rstrip("/")
    expected_cmp = expected.casefold() if is_windows else expected
    for item in grants:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not (text.startswith(prefix) and text.endswith(")")):
            continue
        raw = text[len(prefix):-1].strip().rstrip("/")
        if "\\" in raw:
            continue
        if is_windows and not re.match(r"^[A-Za-z]:/", raw):
            continue
        raw_cmp = raw.casefold() if is_windows else raw
        if raw_cmp == expected_cmp:
            return True
    return False


def _grants_cover_write_path(grants, expected_grant_path: str, *, is_windows: bool) -> bool:
    return _grants_cover_file_path(grants, expected_grant_path, tool="write_file", is_windows=is_windows)


def _grants_cover_exact_command(grants, expected_grant: str) -> bool:
    if not isinstance(grants, list):
        return False
    target = expected_grant.strip()
    return any(isinstance(item, str) and item.strip() == target for item in grants)


def _inspect_sidecar_command_and_full_loop(sidecar_json: Path, home) -> tuple[object | None, bool, bool]:
    """Read-only extraction of CommandSpec and whether sidecar.json opted into full-loop / full-access grants."""
    from install import ANTIGRAVITY_FULL_ACCESS_GRANTS, ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS, command_spec
    if not sidecar_json.is_file():
        return None, False, False
    try:
        data = json.loads(sidecar_json.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None, False, False
    if not isinstance(data, dict):
        return None, False, False
    cmd_str = data.get("command")
    args = data.get("args")
    spec_obj = None
    if isinstance(cmd_str, str) and cmd_str.strip() and isinstance(args, list) and "--home" in args:
        try:
            home_idx = args.index("--home")
            script = Path(args[0]) if home_idx == 1 and Path(args[0]).name.lower() == "traodoi.py" else None
            spec_obj = command_spec(Path(cmd_str), Path(home), script)
        except (ValueError, IndexError):
            spec_obj = None
    ap = data.get("agent_permissions")
    grants = ap.get("access_grants") if isinstance(ap, dict) else None
    has_full_loop = False
    has_full_access = False
    if isinstance(grants, list):
        grant_set = {item.strip() for item in grants if isinstance(item, str)}
        if any(g in grant_set for g in ANTIGRAVITY_FULL_ACCESS_GRANTS):
            has_full_access = True
            has_full_loop = True
        if not has_full_loop:
            for item in grants:
                if not isinstance(item, str):
                    continue
                if ("antigravity_drafts" in item or "antigravity_wake_instructions" in item
                        or any(f" {sub}" in item for sub in ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS)):
                    has_full_loop = True
                    break
    return spec_obj, has_full_loop, has_full_access


def check_antigravity_permissions_ready(
    home,
    project,
    *,
    config_dir=None,
    platform_name: str | None = None,
    require_full_loop: bool | None = None,
    require_full_access: bool | None = None,
    command=None,
) -> list[dict]:
    """Read-only H1-c/N4-c/N7-a gate verifying READY (and when enabled, full-loop / full-access) permissions.

    Checks ``config.json`` ``sidecars[<id>].resolvedPermissions`` (``workspaceUris`` + ``accessGrants``)
    and ``projects/<managed>.json`` ``permissionGrants.permissionGrants.allow``.
    Never writes to disk.
    """
    from install import (
        ANTIGRAVITY_FULL_ACCESS_GRANTS,
        ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS,
        InstallError,
        antigravity_full_loop_access_grants,
    )
    from traodoi_antigravity import (
        _file_uri_to_path,
        antigravity_ready_permissions,
        resolve_antigravity_sidecar_managed_project,
    )

    is_windows = (os.name == "nt") if platform_name is None else (platform_name == "nt")
    canonical_proj = _canonical(project)
    cfg_root = Path(config_dir or (Path.home() / ".gemini" / "config")).expanduser()
    managed = resolve_antigravity_sidecar_managed_project(home, canonical_proj, config_dir=cfg_root)
    if managed["status"] != "unique":
        return [{
            "kind": "antigravity_permissions_missing",
            "sidecar_id": managed.get("sidecar_id"),
            "project_id": None,
            "missing": ["managed_project"],
            "reason": managed.get("reason") or "Chưa có project managed Antigravity hợp lệ của sidecar TraoDoi.",
            "guidance": _ANTIGRAVITY_PERMISSION_GUIDANCE,
        }]

    sidecar_id = managed["sidecar_id"]
    managed_pid = managed["project_id"]
    managed_file = Path(managed["project_file"])
    required = antigravity_ready_permissions(home, canonical_proj, platform_name=platform_name)
    dispatch_write_grant = required["access_grants"][1]
    expected_write_path = dispatch_write_grant[len("write_file("):-1]
    required_grants = list(required["access_grants"])

    sidecar_json = cfg_root / "sidecars" / sidecar_id / "sidecar.json"
    sidecar_cmd, spec_has_full_loop, spec_has_full_access = _inspect_sidecar_command_and_full_loop(sidecar_json, home)
    check_full_access = spec_has_full_access if require_full_access is None else bool(require_full_access)
    check_full_loop = (
        True if check_full_access
        else (spec_has_full_loop if require_full_loop is None else bool(require_full_loop))
    )

    full_cmd_specs: list[tuple[str, str]] = []
    expected_drafts_path: str | None = None
    expected_wake_path: str | None = None
    if check_full_loop:
        eff_cmd = command if command is not None else sidecar_cmd
        if eff_cmd is None:
            return [{
                "kind": "antigravity_permissions_missing",
                "sidecar_id": sidecar_id,
                "project_id": managed_pid,
                "missing": ["full_loop_command_spec"],
                "reason": f"Không xác định được lệnh cài đặt trong sidecar.json ({sidecar_id}) để kiểm bộ quyền cả vòng.",
                "guidance": _ANTIGRAVITY_PERMISSION_GUIDANCE,
            }]
        try:
            full_grants = antigravity_full_loop_access_grants(eff_cmd, canonical_proj, platform_name=platform_name)
        except InstallError as exc:
            return [{
                "kind": "antigravity_permissions_missing",
                "sidecar_id": sidecar_id,
                "project_id": managed_pid,
                "missing": ["full_loop_grants_invalid"],
                "reason": str(exc),
                "guidance": _ANTIGRAVITY_PERMISSION_GUIDANCE,
            }]
        required_grants.extend(full_grants)
        full_cmd_specs = list(zip(ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS, full_grants[:len(ANTIGRAVITY_FULL_LOOP_SUBCOMMANDS)]))
        expected_drafts_path = full_grants[-2][len("write_file("):-1]
        expected_wake_path = full_grants[-1][len("read_file("):-1]
    if check_full_access:
        for grant in ANTIGRAVITY_FULL_ACCESS_GRANTS:
            if grant not in required_grants:
                required_grants.append(grant)

    def _check_grant_list(grants, scope_prefix: str) -> None:
        if not _grants_cover_cwd(grants, is_windows=is_windows):
            missing.append(f"{scope_prefix}:command_cwd")
        if not _grants_cover_file_path(grants, expected_write_path, tool="write_file", is_windows=is_windows):
            missing.append(f"{scope_prefix}:write_file_dispatch")
        if check_full_loop:
            for subcmd, expected_cmd_grant in full_cmd_specs:
                if not _grants_cover_exact_command(grants, expected_cmd_grant):
                    missing.append(f"{scope_prefix}:command_{subcmd}")
            if expected_drafts_path and not _grants_cover_file_path(
                grants, expected_drafts_path, tool="write_file", is_windows=is_windows
            ):
                missing.append(f"{scope_prefix}:write_file_drafts")
            if expected_wake_path and not _grants_cover_file_path(
                grants, expected_wake_path, tool="read_file", is_windows=is_windows
            ):
                missing.append(f"{scope_prefix}:read_file_wake")
        if check_full_access:
            for fa_grant in ANTIGRAVITY_FULL_ACCESS_GRANTS:
                if not _grants_cover_exact_command(grants, fa_grant):
                    missing.append(f"{scope_prefix}:full_access:{fa_grant}")

    missing: list[str] = []

    # 1. Inspect config.json sidecars[<id>].resolvedPermissions (read-only).
    cfg_file = cfg_root / "config.json"
    if not cfg_file.is_file():
        missing.append("config.json:missing")
    else:
        try:
            cfg_data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError):
            cfg_data = None
        if not isinstance(cfg_data, dict):
            missing.append("config.json:unreadable")
        else:
            sidecars_map = cfg_data.get("sidecars")
            sc_entry = sidecars_map.get(sidecar_id) if isinstance(sidecars_map, dict) else None
            if not isinstance(sc_entry, dict):
                missing.append(f"config.json:sidecars[{sidecar_id}]")
            else:
                if sc_entry.get("enabled") is not True:
                    missing.append(f"config.json:sidecars[{sidecar_id}].enabled")
                resolved = sc_entry.get("resolvedPermissions")
                if not isinstance(resolved, dict):
                    missing.append("resolvedPermissions")
                else:
                    ws_uris = resolved.get("workspaceUris")
                    ws_matched = False
                    if isinstance(ws_uris, list):
                        for uri in ws_uris:
                            local = _file_uri_to_path(uri)
                            if not local:
                                continue
                            try:
                                if _canonical(local) == canonical_proj:
                                    ws_matched = True
                                    break
                            except (InvalidStateError, OSError, ValueError):
                                continue
                    if not ws_matched:
                        missing.append("resolvedPermissions.workspaceUris")
                    _check_grant_list(resolved.get("accessGrants"), "resolvedPermissions.accessGrants")

    # 2. Inspect projects/<managed>.json permissionGrants.permissionGrants.allow (read-only).
    try:
        proj_data = json.loads(managed_file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        proj_data = None
    if not isinstance(proj_data, dict):
        missing.append("managed_project:unreadable")
    else:
        pg_outer = proj_data.get("permissionGrants")
        pg_inner = pg_outer.get("permissionGrants") if isinstance(pg_outer, dict) else None
        allow = pg_inner.get("allow") if isinstance(pg_inner, dict) else None
        _check_grant_list(allow, "permissionGrants.allow")

    if not missing:
        return []
    label = "toàn quyền + vòng trọn" if check_full_access else ("vòng trọn + READY" if check_full_loop else "READY")
    return [{
        "kind": "antigravity_permissions_missing",
        "sidecar_id": sidecar_id,
        "project_id": managed_pid,
        "full_loop": check_full_loop,
        "full_access": check_full_access,
        "missing": missing,
        "required_grants": required_grants,
        "reason": (
            f"Thiếu quyền {label} Antigravity cho sidecar {sidecar_id} / project managed {managed_pid}: "
            + ", ".join(missing)
        ),
        "guidance": _ANTIGRAVITY_PERMISSION_GUIDANCE,
    }]


def _default_owned_claude_hook_predicate(platform_name: str | None = None):
    """Select the platform-appropriate owned Claude hook predicate, or None on import error."""
    plat = sys.platform if platform_name is None else platform_name
    try:
        if plat == "darwin":
            from install_mac_app import owned_hook
            return owned_hook
        from install import owned_claude_hook
        return owned_claude_hook
    except Exception:
        return None


def check_duplicate_claude_hooks(
    home,
    *,
    claude_settings=None,
    owned=None,
    platform_name: str | None = None,
) -> list[dict]:
    """Read-only warning check for non-owned TraoDoi Claude hooks targeting the same ``home``."""
    try:
        from install import find_foreign_same_home_claude_hooks
    except Exception:
        return []
    predicate = owned
    if predicate is None:
        predicate = _default_owned_claude_hook_predicate(platform_name=platform_name)
        if predicate is None:
            return []

    explicit_settings = claude_settings is not None
    settings_path = Path(claude_settings) if explicit_settings else (Path.home() / ".claude" / "settings.json")
    if not settings_path.is_file():
        return []
    try:
        raw = settings_path.read_bytes()
    except OSError:
        return []
    return find_foreign_same_home_claude_hooks(
        raw, home, settings_path=settings_path, owned=predicate,
    )


def check_antigravity_runtime_ready(
    home,
    project,
    *,
    claude_settings=None,
    antigravity_config_dir=None,
    require_full_loop: bool | None = None,
    require_full_access: bool | None = None,
    current_pid=None,
    process_alive_fn=None,
    process_birth_fn=None,
    process_command_fn=None,
) -> list[dict]:
    """Verify existing hooks, Claude listeners, and GUI view owners for ``project`` before opening AGY work.

    Uses only persisted hook/listener/window_owner records and OS liveness probes;
    never force-kills processes or deletes locks. Returns a list of structured
    blockers (empty means ready).
    """
    canonical_proj = _canonical(project)
    home_path = Path(home)
    try:
        canonical_home = os.path.normcase(str(home_path.resolve()))
    except OSError:
        canonical_home = os.path.normcase(os.path.abspath(str(home_path)))
    paths = RuntimePaths(home_path)
    alive_fn = process_alive if process_alive_fn is None else process_alive_fn
    birth_fn = _process_birth if process_birth_fn is None else process_birth_fn
    cmd_fn = _read_process_command if process_command_fn is None else process_command_fn
    my_pid = os.getpid() if current_pid is None else current_pid
    blockers: list[dict] = []

    # 1. Check Claude hooks targeting THIS home (explicit path or default host ~/.traodoi
    #    requires all 4 TraoDoi hook events pointing to verified >= 4.1.0; isolated temp homes
    #    without explicit settings still block any owned < 4.1.0 hook matching that temp home).
    explicit_settings = claude_settings is not None
    settings_path = Path(claude_settings) if explicit_settings else (Path.home() / ".claude" / "settings.json")
    default_home = os.path.normcase(str((Path.home() / ".traodoi").resolve()))
    strict_hooks = explicit_settings or canonical_home == default_home
    if settings_path.is_file():
        parsed_ok = False
        settings_data = None
        try:
            settings_data = json.loads(settings_path.read_text(encoding="utf-8-sig"))
            parsed_ok = True
        except (OSError, UnicodeError, ValueError) as exc:
            if strict_hooks:
                blockers.append({"kind": "claude_settings_unreadable", "path": str(settings_path), "reason": str(exc)})
        if parsed_ok and isinstance(settings_data, dict):
            hooks_map = settings_data.get("hooks")
            verified_events: set[str] = set()
            if isinstance(hooks_map, dict):
                for event_name, groups in hooks_map.items():
                    if not isinstance(groups, list):
                        continue
                    for group in groups:
                        entries = group.get("hooks") if isinstance(group, dict) else None
                        if not isinstance(entries, list):
                            continue
                        for entry in entries:
                            hook_home, target = _extract_claude_hook_home_and_target(entry)
                            if not hook_home or not target:
                                continue
                            try:
                                norm_hook_home = os.path.normcase(str(Path(hook_home).resolve()))
                            except OSError:
                                norm_hook_home = os.path.normcase(os.path.abspath(hook_home))
                            if norm_hook_home != canonical_home:
                                continue
                            ver = runtime_version_for_path(target)
                            if ver is None or ver < _MIN_ANTIGRAVITY_VERSION:
                                blockers.append({
                                    "kind": "old_claude_hook",
                                    "event": str(event_name),
                                    "target": target,
                                    "version": ".".join(map(str, ver)) if ver else "unknown",
                                })
                            else:
                                verified_events.add(str(event_name))
            if strict_hooks:
                old_events = {b["event"] for b in blockers if b["kind"] == "old_claude_hook"}
                for req_event in _REQUIRED_CLAUDE_HOOK_EVENTS:
                    if req_event not in verified_events and req_event not in old_events:
                        blockers.append({
                            "kind": "missing_claude_hook",
                            "event": req_event,
                            "path": str(settings_path),
                        })
        elif parsed_ok and strict_hooks:
            blockers.append({"kind": "claude_settings_unreadable", "path": str(settings_path), "reason": "not an object"})
    elif strict_hooks:
        blockers.append({"kind": "claude_settings_missing", "path": str(settings_path)})

    # 2. Check persisted Claude listener records for this project (never force-kill or delete locks).
    expected_listeners = _expected_claude_listener_paths(paths, canonical_proj)
    listeners_dir = home_path / "claude_listeners"
    if listeners_dir.is_dir():
        for lpath in sorted(listeners_dir.glob("*.json")):
            is_expected = os.path.normcase(str(lpath)) in expected_listeners
            try:
                rec = json.loads(lpath.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError):
                if is_expected:
                    blockers.append({"kind": "listener_record_malformed", "path": str(lpath)})
                continue
            if not isinstance(rec, dict):
                if is_expected:
                    blockers.append({"kind": "listener_record_malformed", "path": str(lpath)})
                continue
            rec_proj = rec.get("project")
            if rec_proj != canonical_proj:
                if is_expected:
                    blockers.append({"kind": "listener_record_malformed", "path": str(lpath)})
                continue
            pid = rec.get("pid")
            birth = rec.get("birth")
            phase = rec.get("phase")
            token = rec.get("token")
            if (type(rec.get("version")) is not int or rec["version"] != 1
                    or type(pid) is not int or not (0 < pid <= 0xFFFFFFFF)
                    or not isinstance(birth, str) or not birth
                    or not isinstance(rec.get("session"), str) or not rec["session"]
                    or not isinstance(rec.get("channel"), str)
                    or not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token)
                    or phase not in ("waiting", "exit")):
                blockers.append({"kind": "listener_record_malformed", "path": str(lpath)})
                continue
            rv_raw = rec.get("runtime_version")
            try:
                rv = version_tuple(rv_raw) if isinstance(rv_raw, str) and rv_raw else None
            except ValueError:
                rv = None
            current_birth = birth_fn(pid)
            if current_birth is None:
                is_alive = alive_fn(pid)
                if is_alive is False:
                    continue  # Process confirmed exited.
                if phase == "waiting" or rv is None or rv < _MIN_ANTIGRAVITY_VERSION:
                    blockers.append({
                        "kind": "listener_liveness_unknown",
                        "pid": pid,
                        "phase": phase,
                        "runtime_version": rv_raw or "unknown",
                    })
                continue
            if current_birth != birth:
                continue  # PID was recycled; original listener exited.
            # Exact original listener process is STILL LIVE!
            if rv is None or rv < _MIN_ANTIGRAVITY_VERSION:
                blockers.append({
                    "kind": "old_listener_alive",
                    "pid": pid,
                    "phase": phase,
                    "runtime_version": rv_raw or "unknown",
                })

    # 3. Check persisted GUI window_owner for THIS project (leaves separate project Q untouched).
    try:
        win_owner = read_project_window_owner(paths, canonical_proj)
    except (InvalidStateError, OSError, ValueError) as exc:
        blockers.append({"kind": "window_owner_malformed", "reason": str(exc)})
        win_owner = None
    if win_owner is not None and win_owner["pid"] != my_pid:
        win_pid = win_owner["pid"]
        is_alive = alive_fn(win_pid)
        if is_alive is None:
            blockers.append({"kind": "view_liveness_unknown", "pid": win_pid, "executable": win_owner["executable"]})
        elif is_alive:
            ver = runtime_version_for_path(win_owner["executable"])
            if ver is None and Path(win_owner["executable"]).name.lower().startswith("python"):
                script = _script_from_command(cmd_fn(win_pid))
                if script:
                    ver = runtime_version_for_path(script)
            if ver is None or ver < _MIN_ANTIGRAVITY_VERSION:
                blockers.append({
                    "kind": "old_view_alive",
                    "pid": win_pid,
                    "executable": win_owner["executable"],
                    "version": ".".join(map(str, ver)) if ver else "unknown",
                })

    # 4. Check read-only H1-c/N4-c permissions in config.json + projects/<managed>.json
    #    when targeting the live host ~/.traodoi or when an explicit antigravity_config_dir is supplied.
    if antigravity_config_dir is not None or canonical_home == default_home:
        blockers.extend(
            check_antigravity_permissions_ready(
                home_path, canonical_proj,
                config_dir=antigravity_config_dir,
                require_full_loop=require_full_loop,
                require_full_access=require_full_access,
            )
        )

    return blockers


def require_antigravity_runtime_ready(
    home,
    project,
    *,
    claude_settings=None,
    antigravity_config_dir=None,
    require_full_loop: bool | None = None,
    require_full_access: bool | None = None,
    current_pid=None,
    process_alive_fn=None,
    process_birth_fn=None,
    process_command_fn=None,
) -> None:
    """Raise ``AutonomyPolicyError`` if old runtime artifacts or missing READY/full-loop/full-access permissions block ``project``."""
    blockers = check_antigravity_runtime_ready(
        home, project,
        claude_settings=claude_settings,
        antigravity_config_dir=antigravity_config_dir,
        require_full_loop=require_full_loop,
        require_full_access=require_full_access,
        current_pid=current_pid,
        process_alive_fn=process_alive_fn,
        process_birth_fn=process_birth_fn,
        process_command_fn=process_command_fn,
    )
    if not blockers:
        return
    perm_blockers = [b for b in blockers if b.get("kind") == "antigravity_permissions_missing"]
    other_blockers = [b for b in blockers if b.get("kind") != "antigravity_permissions_missing"]
    parts = []
    if other_blockers:
        summary = "; ".join(
            f"{b['kind']}({', '.join(f'{k}={v}' for k, v in b.items() if k != 'kind')})"
            for b in other_blockers
        )
        parts.append(
            "Runtime cũ còn gắn với dự án này: "
            f"{summary}. Hãy chuyển hook sang TraoDoi >= 4.1.0 và để listener/cửa sổ cũ của dự án thoát bình thường trước."
        )
    for pb in perm_blockers:
        parts.append(
            f"antigravity_permissions_missing: {pb['reason']}. "
            f"Hướng dẫn: {pb.get('guidance') or _ANTIGRAVITY_PERMISSION_GUIDANCE} "
            f"({ANTIGRAVITY_H1_LIMITATION})"
        )
    raise AutonomyPolicyError(
        "Chưa thể mở/mở lại công việc nhóm Antigravity: " + " | ".join(parts)
    )


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _reconcile_policy(legacy: dict, v2: dict | None) -> dict:
    """Return the authoritative policy; a newer legacy revision always supersedes v2."""
    if v2 is None:
        return legacy
    if legacy["revision"] > v2["revision"]:
        return legacy
    return v2


def _restore_v1_policy(home, project: str, policy: dict) -> dict:
    """Atomically restore schema-v1 ``autonomy/<hash>.json`` and remove ``autonomy_v2``."""
    restored = {
        "version": 1, "project": project,
        "enabled": policy["enabled"],
        "revision": policy["revision"],
        "blocked": policy["blocked"],
    }
    legacy_path = _policy_path(home, project)
    v2_path = _policy_v2_path(home, project)
    if restored["revision"] == 0 and not restored["enabled"] and not restored["blocked"]:
        _unlink_quiet(legacy_path)
    else:
        write_mapping_atomic(legacy_path, restored)
    _unlink_quiet(v2_path)
    return restored


def sync_policy_for_work(home, project, *, uses_v2: bool):
    """Install or remove the version-2 active-Antigravity guard on ``autonomy/<hash>.json``.

    While an Antigravity-group work is open on ``project`` (whether autonomy is
    ON, OFF, or STOP), ``autonomy/<hash>.json`` holds a version-2 guard sentinel
    rejected by frozen f215/2d runtimes before any read or write (blocking old
    owner ON, compose, join, and resume_policy locally), while TraoDoi 4.1.0
    serves and updates the authoritative policy in ``autonomy_v2/<hash>.json``.
    Closing the Antigravity work or switching back to a 2-agent C/X work via
    ``Việc mới`` / ``reopen`` restores ``autonomy/<hash>.json`` to schema v1
    with the exact latest enabled/blocked/revision state.
    """
    project = _canonical(project)
    with _project_state_transaction(RuntimePaths(Path(home)), project):
        legacy_raw = _read_legacy_or_guard(home, project)
        v2_path = _policy_v2_path(home, project)
        v2 = _read_path(v2_path, project)
        if legacy_raw is _GUARD_PRESENT:
            if v2 is None:
                raise AutonomyPolicyError("Missing autonomy_v2 policy for active Antigravity guard")
            effective = v2
        else:
            effective = _reconcile_policy(legacy_raw, v2)
        if uses_v2:
            next_v2 = {
                "version": 1, "project": project,
                "enabled": effective["enabled"],
                "revision": effective["revision"],
                "blocked": effective["blocked"],
            }
            if legacy_raw is _GUARD_PRESENT and v2 == next_v2:
                return v2
            # Crash-safe order: persist authoritative v2 before writing guard into autonomy/.
            write_mapping_atomic(v2_path, next_v2)
            write_mapping_atomic(_policy_path(home, project), _make_v2_guard(project))
            return next_v2
        if legacy_raw is not _GUARD_PRESENT and v2 is None:
            return legacy_raw
        return _restore_v1_policy(home, project, effective)


def read_policy(home, project):
    """Read current policy without creating state; an absent policy is OFF."""
    canonical = _canonical(project)
    legacy_raw = _read_legacy_or_guard(home, canonical)
    v2 = _read_path(_policy_v2_path(home, canonical), canonical)
    if legacy_raw is _GUARD_PRESENT:
        if v2 is None:
            raise AutonomyPolicyError("Missing autonomy_v2 policy for active Antigravity guard")
        if _active_work_uses_antigravity(home, canonical):
            return v2
        return {"version": 1, "project": canonical, "enabled": False,
                "revision": v2["revision"], "blocked": v2["blocked"]}
    if v2 is None:
        return legacy_raw
    if legacy_raw["revision"] > v2["revision"]:
        return legacy_raw
    if _active_work_uses_antigravity(home, canonical):
        return v2
    return legacy_raw


def _update(home, project, *, enabled=None, blocked=None, resume_only=False):
    project = _canonical(project)
    with _project_state_transaction(RuntimePaths(Path(home)), project):
        legacy_raw = _read_legacy_or_guard(home, project)
        v2_path = _policy_v2_path(home, project)
        v2 = _read_path(v2_path, project)
        if legacy_raw is _GUARD_PRESENT:
            if v2 is None:
                raise AutonomyPolicyError("Missing autonomy_v2 policy for active Antigravity guard")
            effective = v2
        else:
            effective = _reconcile_policy(legacy_raw, v2)
            if resume_only and v2 is None and not legacy_raw["enabled"] and not legacy_raw["blocked"]:
                return legacy_raw
        active_v2 = _active_work_uses_antigravity(home, project)
        if active_v2:
            if resume_only and not effective["blocked"]:
                if legacy_raw is not _GUARD_PRESENT or v2 != effective:
                    write_mapping_atomic(v2_path, dict(effective))
                    write_mapping_atomic(_policy_path(home, project), _make_v2_guard(project))
                return effective
            next_v2 = {
                "version": 1, "project": project,
                "enabled": effective["enabled"] if enabled is None else enabled,
                "revision": effective["revision"] + 1,
                "blocked": effective["blocked"] if blocked is None else blocked,
            }
            write_mapping_atomic(v2_path, next_v2)
            write_mapping_atomic(_policy_path(home, project), _make_v2_guard(project))
            return next_v2

        if resume_only and not effective["blocked"]:
            if legacy_raw is _GUARD_PRESENT or v2 is not None:
                return _restore_v1_policy(home, project, effective)
            return effective
        policy = {
            "version": 1, "project": project,
            "enabled": effective["enabled"] if enabled is None else enabled,
            "revision": effective["revision"] + 1,
            "blocked": effective["blocked"] if blocked is None else blocked,
        }
        return _restore_v1_policy(home, project, policy)


def set_enabled(home, project, enabled):
    """Owner operation: bump revision and explicitly turn standing policy ON/OFF."""
    if type(enabled) is not bool:
        raise AutonomyPolicyError("enabled must be a boolean")
    return _update(home, project, enabled=enabled, blocked=False if enabled else None)


def stop_policy(home, project):
    """Invalidate pending requests and block discussion, retaining ON/OFF."""
    return _update(home, project, blocked=True)


def resume_policy(home, project):
    """Clear an actual stop with a new revision; otherwise preserve live grants."""
    return _update(home, project, blocked=False, resume_only=True)


def require_enabled(policy, expected_revision=None):
    """Check a freshly read policy against a previously captured revision."""
    policy = _validate(policy)
    if expected_revision is not None and (
            type(expected_revision) is not int or expected_revision < 0
            or policy["revision"] != expected_revision):
        raise AutonomyPolicyError("Stale autonomy policy revision")
    if not policy["enabled"]:
        raise AutonomyPolicyError("Project autonomy is OFF")
    if policy["blocked"]:
        raise AutonomyPolicyError("Project autonomy is blocked until owner activity")
    return policy


def policy_banner(policy, compose_command):
    """Describe exact policy and its limited authority for agent context."""
    policy = _validate(policy)
    state = "ON" if policy["enabled"] else "OFF"
    blocked = "true" if policy["blocked"] else "false"
    return (
        f"TRAODOI_AUTONOMY={state} project={policy['project']} "
        f"revision={policy['revision']} blocked={blocked}\n"
        "Scope: read-only investigation and discussion only. No auto-bind; "
        "no execution authority, product edits, deployment or business-data writes. "
        "ON requires an unblocked current revision; OFF permits no standing request.\n"
        "A fresh verified native human turn replenishes one read-only proactive turn; "
        "re-reading the same turn, wakes, schedules and subagents do not.\n"
        f"Compose command: {compose_command}"
    )
