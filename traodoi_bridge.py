from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class InvalidStateError(RuntimeError):
    """Raised when persisted state has an unexpected shape."""


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    home: Path

    @classmethod
    def resolve(cls) -> RuntimePaths:
        override = os.environ.get("TRAODOI_HOME")
        if override:
            return cls(home=Path(override).expanduser())

        return cls(home=Path.home() / ".traodoi")


_APP_FIELDS = {
    "pid", "heartbeat_at", "project", "channel",
    "claude_session", "codex_session",
}


def _project(path: str | os.PathLike[str]) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def _read_app(paths: RuntimePaths) -> dict[str, Any]:
    state = read_mapping(paths.home / "app.json")
    heartbeat = state.get("heartbeat_at")
    if state and (
        set(state) != _APP_FIELDS
        or isinstance(heartbeat, bool)
        or not isinstance(heartbeat, (int, float))
        or not isinstance(state.get("project"), str)
        or not isinstance(state.get("channel"), str)
    ):
        raise InvalidStateError("Invalid app.json")
    return state


def _app_live(state: Mapping[str, Any], now: float | None = None) -> bool:
    return bool(state) and (time.time() if now is None else now) - float(
        state["heartbeat_at"]
    ) <= 30


def touch_app(paths, project, channel, *, pid=None, now=None):
    current = _read_app(paths)
    canonical = str(_project(project))
    app_pid = os.getpid() if pid is None else pid
    same_scope = (
        current.get("project") == canonical and current.get("channel") == channel
        and current.get("pid") == app_pid
    )
    state = {
        "pid": app_pid,
        "heartbeat_at": time.time() if now is None else now,
        "project": canonical,
        "channel": channel,
        "claude_session": current.get("claude_session") if same_scope else None,
        "codex_session": current.get("codex_session") if same_scope else None,
    }
    write_mapping_atomic(paths.home / "app.json", state)
    return state


def bind_session(paths, agent, project, session, *, now=None):
    if agent not in {"claude", "codex"} or not session:
        return None
    state = _read_app(paths)
    if (
        not _app_live(state, now)
        or _project(state["project"]) != _project(project)
        or not state["channel"]
    ):
        return None
    state[f"{agent}_session"] = session
    write_mapping_atomic(paths.home / "app.json", state)
    return state["channel"]


def listener_status(paths, agent, *, now=None):
    try:
        state = _read_app(paths)
    except (InvalidStateError, OSError, json.JSONDecodeError):
        return "ERROR"
    if not state or not state.get(f"{agent}_session"):
        return "OFF"
    return "LISTENING" if _app_live(state, now) else "BOUND_NOT_LISTENING"


def active_channel(
    paths: RuntimePaths,
    agent: str,
    project: str,
    session: str,
    *,
    now: float | None = None,
) -> str | None:
    """Return the one live channel bound to this exact project/session."""
    state = _read_app(paths)
    if not state:
        return None
    if not _app_live(state, now):
        return None
    if _project(state["project"]) != _project(project):
        return None
    if state.get(f"{agent}_session") != session:
        return None
    return state["channel"] or None


def read_mapping(path: str | os.PathLike[str]) -> dict[str, Any]:
    state_path = Path(path)
    try:
        with state_path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError:
        return {}

    if not isinstance(value, dict):
        raise InvalidStateError(f"Expected a JSON mapping in {state_path}")
    return value


def write_mapping_atomic(
    path: str | os.PathLike[str],
    value: Mapping[str, Any],
) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        dir=state_path.parent,
        prefix=f".{state_path.name}.",
        suffix=".tmp",
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(
            descriptor,
            "w",
            encoding="utf-8",
            newline="\n",
        ) as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, state_path)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def append_jsonl(
    path: str | os.PathLike[str],
    record: Mapping[str, Any],
) -> None:
    log_path = Path(path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
