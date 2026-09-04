from __future__ import annotations

import hashlib, json, msvcrt, os, shutil, subprocess
import tempfile
import time
from collections.abc import Mapping
from collections import namedtuple
from dataclasses import dataclass
from datetime import datetime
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

_APP_FIELDS = {"pid", "heartbeat_at", "project", "channel",
               "claude_session", "codex_session"}
def _project(path):
    return Path(path).expanduser().resolve(strict=False)
def _read_app(paths):
    state = read_mapping(paths.home / "app.json"); heartbeat = state.get("heartbeat_at")
    invalid = state and (set(state) != _APP_FIELDS or isinstance(heartbeat, bool)
        or not isinstance(heartbeat, (int, float))
        or not isinstance(state.get("project"), str)
        or not isinstance(state.get("channel"), str))
    if invalid:
        raise InvalidStateError("Invalid app.json")
    return state
def _app_live(state, now=None):
    return bool(state) and (time.time() if now is None else now) - state["heartbeat_at"] <= 30
def touch_app(paths, project, channel, *, pid=None, now=None):
    current = _read_app(paths); canonical = str(_project(project))
    app_pid = os.getpid() if pid is None else pid
    same = current.get("project") == canonical and current.get("pid") == app_pid
    state = {"pid": app_pid, "heartbeat_at": time.time() if now is None else now,
             "project": canonical, "channel": channel,
             "claude_session": current.get("claude_session") if same else None,
             "codex_session": current.get("codex_session") if same else None}
    write_mapping_atomic(paths.home / "app.json", state)
    return state
def bind_session(paths, agent, project, session, *, now=None):
    if agent not in {"claude", "codex"} or not session:
        return None
    state = _read_app(paths)
    if not _app_live(state, now) or _project(state["project"]) != _project(project) or not state["channel"]:
        return None
    state[f"{agent}_session"] = session
    write_mapping_atomic(paths.home / "app.json", state)
    return state["channel"]
def active_channel(paths, agent, project, session, *, now=None):
    state = _read_app(paths)
    if (not _app_live(state, now) or _project(state["project"]) != _project(project)
            or state.get(f"{agent}_session") != session):
        return None
    return state["channel"] or None
def _messages(paths, channel):
    try:
        lines = (paths.home / "threads" / f"{channel}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("kind") in {"message", "decision"}:
            events.append(event)
    return events
def channel_message_count(paths, channel):
    return len(_messages(paths, channel))
def unread_info(paths, agent, channel, *, now=None):
    try:
        seen = int(read_mapping(paths.home / "cursors" / f"{agent}.json").get(channel, 0))
    except (InvalidStateError, OSError, ValueError, json.JSONDecodeError):
        seen = 0
    events = _messages(paths, channel)
    unread = [event for i, event in enumerate(events, 1)
              if i > seen and event.get("from") != agent]
    if not unread:
        return 0, 0, None
    try:
        oldest = min(datetime.fromisoformat(event["at"]).timestamp() for event in unread)
    except (KeyError, TypeError, ValueError):
        return len(events), len(unread), None
    return len(events), len(unread), max(0, int((time.time() if now is None else now) - oldest))
def listener_status(paths, agent, *, now=None):
    try:
        state = _read_app(paths)
        if not state or not state.get(f"{agent}_session") or not state["channel"]:
            return "OFF"
        if not _app_live(state, now):
            return "STALE/ERROR"
        _, count, age = unread_info(paths, agent, state["channel"], now=now)
        return ("CÓ TIN CHƯA ĐỌC" + (f" ({age}s)" if age is not None else "")) if count else "BOUND"
    except (InvalidStateError, OSError, ValueError, json.JSONDecodeError):
        return "STALE/ERROR"
def _unread_upto(paths, agent, channel):
    return unread_info(paths, agent, channel)[0]
def session_lock(paths, session):
    path = paths.home / "locks" / (hashlib.sha256(session.encode()).hexdigest() + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True); handle = path.open("a+b")
    if not path.stat().st_size:
        handle.write(b"0"); handle.flush()
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return handle
    except OSError:
        handle.close(); return None
def wait_for_unread(paths, project, session, *, timeout=32390, interval=2,
                    after=0, exclusive=False, channel=None):
    holder = session_lock(paths, session) if exclusive else None
    if exclusive and holder is None:
        return False
    deadline = time.monotonic() + timeout
    try:
        while True:
            current = active_channel(paths, "claude", project, session)
            if not current: return False
            if channel and current != channel: channel, after = current, 0
            if _unread_upto(paths, "claude", current) > after:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)
    finally:
        if holder: holder.close()
QueueResult = namedtuple("QueueResult", "queued attempted status")
def resolve_codex_executable(*, local_app_data=None, which=shutil.which):
    found = which("codex")
    if found: return found
    base = Path(local_app_data or os.environ.get("LOCALAPPDATA", "")) / "OpenAI/Codex/bin"
    candidates = [path for path in base.glob("*/codex.exe") if path.is_file()]
    return str(max(candidates, key=lambda path: path.stat().st_mtime)) if candidates else None
def queue_codex_once(paths, project, *, after=0, attempted=0, executable=None,
                     runner=subprocess.Popen):
    try:
        state = _read_app(paths)
        if (not _app_live(state) or _project(state["project"]) != _project(project)
                or not state.get("codex_session")):
            return QueueResult(after, attempted, "IDLE")
        upto = _unread_upto(paths, "codex", state["channel"])
        if not upto: return QueueResult(after, 0, "IDLE")
        if upto <= attempted: return QueueResult(after, attempted, "IDLE")
        executable = executable or resolve_codex_executable()
        if not executable: return QueueResult(after, upto, "WAKE_ERROR")
        try:
            runner([executable, "queue", "--thread", state["codex_session"], "--message",
                    "[TRAODOI_WAKE] Run the configured TraoDoi join."],
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return QueueResult(after, upto, "WAKE_ERROR")
        return QueueResult(upto, upto, "QUEUED")
    except (InvalidStateError, OSError, ValueError, json.JSONDecodeError):
        return QueueResult(after, attempted, "WAKE_ERROR")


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
