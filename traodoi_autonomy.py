"""Project-scoped standing permission for read-only agent discussion.

Callers must enforce owner authority before changing policy, and re-read policy
before consuming a revision-fenced request. This module never binds a session or
changes thread/cursor state.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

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


def _read(home, project):
    path = _policy_path(home, project)
    try:
        with path.open("r", encoding="utf-8") as handle:
            policy = json.load(handle)
    except FileNotFoundError:
        return {"version": 1, "project": project, "enabled": False,
                "revision": 0, "blocked": False}
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AutonomyPolicyError(f"Cannot read autonomy policy: {path}") from exc
    return _validate(policy, project)


def read_policy(home, project):
    """Read current policy without creating state; an absent policy is OFF."""
    return _read(home, _canonical(project))


def _update(home, project, *, enabled=None, blocked=None, resume_only=False):
    project = _canonical(project)
    with _project_state_transaction(RuntimePaths(Path(home)), project):
        policy = _read(home, project)
        if resume_only and not policy["blocked"]:
            return policy
        policy["revision"] += 1
        if enabled is not None:
            policy["enabled"] = enabled
        if blocked is not None:
            policy["blocked"] = blocked
        write_mapping_atomic(_policy_path(home, project), policy)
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
