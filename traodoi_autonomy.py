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

from traodoi_agents import uses_antigravity, work_participants
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    _project_state_transaction,
    canonical_project,
    write_mapping_atomic,
)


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
    """List currently open Antigravity-group works in ``home`` via line-1 meta streaming."""
    threads_dir = Path(home) / "threads"
    if not threads_dir.is_dir():
        return []
    found = []
    try:
        with os.scandir(threads_dir) as entries:
            names = sorted(
                entry.name for entry in entries
                if entry.name.endswith(".jsonl") and entry.is_file()
            )
    except OSError:
        return []
    for name in names:
        path = threads_dir / name
        try:
            with path.open("rb") as handle:
                meta = None
                for raw_line in handle:
                    if not raw_line.strip():
                        continue
                    ev = json.loads(raw_line.decode("utf-8"))
                    if isinstance(ev, dict) and ev.get("kind") == "meta":
                        meta = ev
                    break
                if meta is None or not uses_antigravity(work_participants([meta])):
                    continue
                status = "open"
                proj = meta.get("project") if isinstance(meta.get("project"), str) else ""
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
                        proj = ev["project"]
                    if isinstance(ev.get("status"), str) and not (
                            ev.get("status") == "awaiting_decision"
                            and ev.get("reason") == "het vong phan bien"):
                        status = ev["status"]
                if status != "closed":
                    found.append({"thread": path.stem, "project": proj})
        except (OSError, UnicodeDecodeError, ValueError):
            continue
    return found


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
