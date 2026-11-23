"""Project-scoped standing permission for read-only agent discussion.

Callers must enforce owner authority before changing policy, and re-read policy
before consuming a revision-fenced request. This module never binds a session or
changes thread/cursor state.
"""
from __future__ import annotations

import hashlib
import json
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


def _read(home, project):
    policy = _read_path(_policy_path(home, project), project)
    if policy is None:
        return {"version": 1, "project": project, "enabled": False,
                "revision": 0, "blocked": False}
    return policy


def _active_work_uses_antigravity(home, project) -> bool:
    """Return True if any open work for ``project`` has an Antigravity participant group."""
    threads_dir = Path(home) / "threads"
    if not threads_dir.is_dir():
        return False
    for path in sorted(threads_dir.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        meta = None
        status = "open"
        thread_project = ""
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("kind")
            if kind == "meta":
                meta = ev
                if isinstance(ev.get("project"), str):
                    thread_project = ev["project"]
            elif kind == "meta_update":
                if isinstance(ev.get("project"), str):
                    thread_project = ev["project"]
                if isinstance(ev.get("status"), str):
                    if not (ev.get("status") == "awaiting_decision"
                            and ev.get("reason") == "het vong phan bien"):
                        status = ev["status"]
        if meta is None or status == "closed" or not thread_project:
            continue
        try:
            if canonical_project(thread_project) != project:
                continue
        except (InvalidStateError, OSError, TypeError, ValueError):
            continue
        if uses_antigravity(work_participants([meta])):
            return True
    return False


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def sync_policy_for_work(home, project, *, uses_v2: bool):
    """Keep legacy ``autonomy/<hash>.json`` safe across 2-agent <-> Antigravity-group switches.

    While an Antigravity-group work is active on ``project`` and autonomy is ON,
    legacy ``autonomy/<hash>.json`` is kept schema-valid with ``blocked=True`` so
    legacy f215/2d runtimes refuse standing compose/POST on the v2 work (preventing
    excluded-agent writes, wake leaks, and cursor/index desync), while TraoDoi 4.1.0
    serves the live policy from ``autonomy_v2/<hash>.json``. Switching back to a
    2-agent work via ``Việc mới`` / ``reopen`` cleanly restores ``autonomy/<hash>.json``.
    """
    project = _canonical(project)
    with _project_state_transaction(RuntimePaths(Path(home)), project):
        legacy = _read(home, project)
        v2_path = _policy_v2_path(home, project)
        v2 = _read_path(v2_path, project)
        if uses_v2:
            effective = v2 if v2 is not None else legacy
            if not effective["enabled"]:
                _unlink_quiet(v2_path)
                return legacy
            if v2 is not None and legacy["blocked"] and legacy["revision"] == v2["revision"]:
                return v2
            rev = max(legacy["revision"], v2["revision"] if v2 is not None else 0) + 1
            next_v2 = {"version": 1, "project": project, "enabled": True,
                       "revision": rev, "blocked": effective["blocked"]}
            next_legacy = {"version": 1, "project": project, "enabled": True,
                           "revision": rev, "blocked": True}
            write_mapping_atomic(v2_path, next_v2)
            write_mapping_atomic(_policy_path(home, project), next_legacy)
            return next_v2
        if v2 is None:
            return legacy
        rev = max(legacy["revision"], v2["revision"]) + 1
        restored = {"version": 1, "project": project, "enabled": v2["enabled"],
                    "revision": rev, "blocked": v2["blocked"]}
        write_mapping_atomic(_policy_path(home, project), restored)
        _unlink_quiet(v2_path)
        return restored


def read_policy(home, project):
    """Read current policy without creating state; an absent policy is OFF."""
    canonical = _canonical(project)
    if _active_work_uses_antigravity(home, canonical):
        v2 = _read_path(_policy_v2_path(home, canonical), canonical)
        if v2 is not None:
            return v2
    return _read(home, canonical)


def _update(home, project, *, enabled=None, blocked=None, resume_only=False):
    project = _canonical(project)
    with _project_state_transaction(RuntimePaths(Path(home)), project):
        legacy = _read(home, project)
        v2_path = _policy_v2_path(home, project)
        v2 = _read_path(v2_path, project)
        active_v2 = _active_work_uses_antigravity(home, project)
        if active_v2:
            base = v2 if v2 is not None else legacy
            if resume_only and not base["blocked"]:
                if base["enabled"] and (v2 is None or not legacy["blocked"]):
                    rev = max(legacy["revision"], base["revision"]) + 1
                    next_v2 = {**base, "revision": rev}
                    next_legacy = {"version": 1, "project": project, "enabled": True,
                                   "revision": rev, "blocked": True}
                    write_mapping_atomic(v2_path, next_v2)
                    write_mapping_atomic(_policy_path(home, project), next_legacy)
                    return next_v2
                return base
            rev = max(legacy["revision"], base["revision"]) + 1
            next_enabled = base["enabled"] if enabled is None else enabled
            next_blocked = base["blocked"] if blocked is None else blocked
            if next_enabled:
                next_v2 = {"version": 1, "project": project, "enabled": True,
                           "revision": rev, "blocked": next_blocked}
                next_legacy = {"version": 1, "project": project, "enabled": True,
                               "revision": rev, "blocked": True}
                write_mapping_atomic(v2_path, next_v2)
                write_mapping_atomic(_policy_path(home, project), next_legacy)
                return next_v2
            next_legacy = {"version": 1, "project": project, "enabled": False,
                           "revision": rev, "blocked": next_blocked}
            write_mapping_atomic(_policy_path(home, project), next_legacy)
            _unlink_quiet(v2_path)
            return next_legacy

        policy = dict(v2 if v2 is not None else legacy)
        if resume_only and not policy["blocked"] and v2 is None:
            return policy
        policy["revision"] = max(legacy["revision"], policy["revision"]) + 1
        if enabled is not None:
            policy["enabled"] = enabled
        if blocked is not None:
            policy["blocked"] = blocked
        write_mapping_atomic(_policy_path(home, project), policy)
        _unlink_quiet(v2_path)
        return policy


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
