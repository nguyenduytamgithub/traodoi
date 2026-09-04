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


def active_channel(
    paths: RuntimePaths,
    agent: str,
    project: str,
    session: str,
    *,
    now: float | None = None,
) -> str | None:
    """Return the one live channel bound to this exact project/session."""
    state = read_mapping(paths.home / "app.json")
    if not state:
        return None
    required = {
        "pid", "heartbeat_at", "project", "channel",
        "claude_session", "codex_session",
    }
    heartbeat = state.get("heartbeat_at")
    if (
        not required.issubset(state)
        or isinstance(heartbeat, bool)
        or not isinstance(heartbeat, (int, float))
        or not isinstance(state.get("channel"), str)
    ):
        raise InvalidStateError("Invalid app.json")
    if (time.time() if now is None else now) - float(heartbeat) > 30:
        return None
    expected_project = Path(project).expanduser().resolve(strict=False)
    actual_project = Path(state.get("project", "")).expanduser().resolve(strict=False)
    if actual_project != expected_project:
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
