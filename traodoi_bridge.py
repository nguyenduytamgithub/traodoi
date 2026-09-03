from __future__ import annotations

import copy
import json
import math
import os
import subprocess
import tempfile
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    import msvcrt
else:
    import fcntl


_FILE_LOCK_TIMEOUT_SECONDS = 5.0
_FILE_LOCK_POLL_SECONDS = 0.01
_REPLACE_ATTEMPTS = 5
_REPLACE_BASE_DELAY_SECONDS = 0.01
_REPLACE_MAX_DELAY_SECONDS = 0.08
_SCHEMA_VERSION = 1
_DEFAULT_LEASE_MAX_AGE_SECONDS = 30.0
_DEFAULT_CLEAN_TOKEN_TTL_SECONDS = 30.0
_MAX_CLEAN_TOKEN_TTL_SECONDS = 300.0


class InvalidStateError(RuntimeError):
    """Raised when persisted state has an unexpected shape."""


class BindingConflictError(RuntimeError):
    """Raised when another enabled session already owns a binding."""


class CleanJoinError(RuntimeError):
    """Raised when a clean-join token cannot be claimed safely."""


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    home: Path

    @property
    def app_lease_path(self) -> Path:
        return self.home / "app-lease.json"

    @property
    def bindings_path(self) -> Path:
        return self.home / "bindings.json"

    @classmethod
    def resolve(cls) -> RuntimePaths:
        override = os.environ.get("TRAODOI_HOME")
        if override:
            return cls(home=Path(override).expanduser())

        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise InvalidStateError(
                "LOCALAPPDATA is required when TRAODOI_HOME is not set"
            )
        return cls(home=Path(local_app_data).expanduser() / "TraoDoi")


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


def _replace_with_retry(source: Path, destination: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            delay = min(
                _REPLACE_BASE_DELAY_SECONDS * (2**attempt),
                _REPLACE_MAX_DELAY_SECONDS,
            )
            time.sleep(delay)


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
    descriptor_open = True
    try:
        handle = os.fdopen(
            descriptor,
            "w",
            encoding="utf-8",
            newline="\n",
        )
        descriptor_open = False
        with handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temp_path, state_path)
    except BaseException:
        if descriptor_open:
            try:
                os.close(descriptor)
            except OSError:
                pass
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _try_lock(handle) -> None:
    handle.seek(0)
    if os.name == "nt":
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle) -> None:
    handle.seek(0)
    if os.name == "nt":
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _exclusive_file_lock(
    target_path: Path,
    *,
    timeout: float = _FILE_LOCK_TIMEOUT_SECONDS,
):
    # Keep one stable anchor: unlinking it could split waiters across file identities.
    # The OS releases the advisory lock when this handle closes or a process exits.
    target_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target_path.with_name(f".{target_path.name}.lock")
    with lock_path.open("a+b", buffering=0) as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            os.fsync(handle.fileno())

        deadline = time.monotonic() + timeout
        while True:
            try:
                _try_lock(handle)
                break
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"Timed out waiting for file lock {lock_path}"
                    ) from exc
                time.sleep(min(_FILE_LOCK_POLL_SECONDS, remaining))

        try:
            yield
        finally:
            try:
                _unlock(handle)
            except OSError:
                # Closing the handle releases a stale OS lock after any failure.
                pass


@contextmanager
def _append_lock(log_path: Path):
    with _exclusive_file_lock(log_path):
        yield


def _timestamp(value: float | None) -> float:
    timestamp = time.time() if value is None else value
    if (
        isinstance(timestamp, bool)
        or not isinstance(timestamp, (int, float))
        or not math.isfinite(timestamp)
        or timestamp < 0
    ):
        raise ValueError("timestamp must be a finite non-negative number")
    return float(timestamp)


def _validate_timestamp(value: Any, field_name: str) -> float:
    try:
        return _timestamp(value)
    except ValueError as exc:
        raise InvalidStateError(f"Invalid {field_name} in persisted state") from exc


def _validate_uuid(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise InvalidStateError(f"Invalid {field_name} in persisted state")
    try:
        parsed = str(uuid.UUID(value))
    except (ValueError, AttributeError) as exc:
        raise InvalidStateError(f"Invalid {field_name} in persisted state") from exc
    if parsed != value:
        raise InvalidStateError(f"Invalid {field_name} in persisted state")
    return value


def _read_persisted_mapping(path: Path) -> dict[str, Any]:
    try:
        return read_mapping(path)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidStateError(f"Invalid JSON mapping in {path}") from exc


def _validate_lease_state(state: Mapping[str, Any]) -> dict[str, Any]:
    required = {
        "schema_version",
        "instance_id",
        "pid",
        "started_at",
        "heartbeat_at",
        "bus_path",
    }
    schema_version = state.get("schema_version")
    if (
        not required.issubset(state)
        or type(schema_version) is not int
        or schema_version != _SCHEMA_VERSION
    ):
        raise InvalidStateError("Invalid app lease schema")
    instance_id = _validate_uuid(state["instance_id"], "instance_id")
    pid = state["pid"]
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise InvalidStateError("Invalid pid in persisted app lease")
    started_at = _validate_timestamp(state["started_at"], "started_at")
    heartbeat_at = _validate_timestamp(state["heartbeat_at"], "heartbeat_at")
    if heartbeat_at < started_at:
        raise InvalidStateError("App lease heartbeat predates its start")
    bus_path = state["bus_path"]
    if not isinstance(bus_path, str) or not bus_path or not Path(bus_path).is_absolute():
        raise InvalidStateError("Invalid bus_path in persisted app lease")
    return {
        **state,
        "instance_id": instance_id,
        "pid": pid,
        "started_at": started_at,
        "heartbeat_at": heartbeat_at,
        "bus_path": bus_path,
    }


def _load_lease_state(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return _validate_lease_state(_read_persisted_mapping(path))


def _default_process_alive(pid: int) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        open_process.restype = wintypes.HANDLE
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = (wintypes.HANDLE,)
        close_handle.restype = wintypes.BOOL
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        get_exit_code.restype = wintypes.BOOL
        handle = open_process(process_query_limited_information, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            exit_code = wintypes.DWORD()
            return bool(get_exit_code(handle, ctypes.byref(exit_code))) and exit_code.value == still_active
        finally:
            close_handle(handle)

    proc_path = Path("/proc") / str(pid)
    if Path("/proc").is_dir():
        return proc_path.is_dir()
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "pid="],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == str(pid)


@dataclass(frozen=True, slots=True)
class AppLease:
    path: Path
    instance_id: str
    pid: int
    started_at: float
    bus_path: Path

    @classmethod
    def acquire(
        cls,
        path: str | os.PathLike[str],
        bus_path: str | os.PathLike[str],
        *,
        pid: int | None = None,
        now: float | None = None,
    ) -> AppLease:
        lease_path = Path(path)
        absolute_bus_path = Path(bus_path).expanduser().resolve(strict=False)
        owner_pid = os.getpid() if pid is None else pid
        if isinstance(owner_pid, bool) or not isinstance(owner_pid, int) or owner_pid <= 0:
            raise ValueError("pid must be a positive integer")
        timestamp = _timestamp(now)
        instance_id = str(uuid.uuid4())
        record = {
            "schema_version": _SCHEMA_VERSION,
            "instance_id": instance_id,
            "pid": owner_pid,
            "started_at": timestamp,
            "heartbeat_at": timestamp,
            "bus_path": str(absolute_bus_path),
        }
        with _exclusive_file_lock(lease_path):
            if lease_path.exists():
                _load_lease_state(lease_path)
            write_mapping_atomic(lease_path, record)
        return cls(
            path=lease_path,
            instance_id=instance_id,
            pid=owner_pid,
            started_at=timestamp,
            bus_path=absolute_bus_path,
        )

    @classmethod
    def is_live(
        cls,
        path: str | os.PathLike[str],
        *,
        now: float | None = None,
        max_age: float = _DEFAULT_LEASE_MAX_AGE_SECONDS,
        process_alive: Callable[[int], bool] | None = None,
    ) -> bool:
        if (
            isinstance(max_age, bool)
            or not isinstance(max_age, (int, float))
            or not math.isfinite(max_age)
            or max_age < 0
        ):
            raise ValueError("max_age must be a finite non-negative number")
        lease_path = Path(path)
        with _exclusive_file_lock(lease_path):
            state = _load_lease_state(lease_path)
        if state is None:
            return False
        age = _timestamp(now) - state["heartbeat_at"]
        if age < 0 or age > float(max_age):
            return False
        alive = _default_process_alive if process_alive is None else process_alive
        return bool(alive(state["pid"]))

    def heartbeat(self, *, now: float | None = None) -> bool:
        timestamp = _timestamp(now)
        with _exclusive_file_lock(self.path):
            state = _load_lease_state(self.path)
            if state is None or state["instance_id"] != self.instance_id:
                return False
            if timestamp < state["started_at"]:
                raise ValueError("heartbeat cannot predate lease start")
            state["heartbeat_at"] = timestamp
            write_mapping_atomic(self.path, state)
        return True

    def close(self) -> bool:
        with _exclusive_file_lock(self.path):
            state = _load_lease_state(self.path)
            if state is None or state["instance_id"] != self.instance_id:
                return False
            self.path.unlink()
        return True


def _canonical_project_root(project_root: str | os.PathLike[str]) -> str:
    raw_path = os.fspath(project_root)
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("project_root must be non-empty")
    resolved = Path(raw_path).expanduser().resolve(strict=False)
    return os.path.normcase(str(resolved))


def _canonical_binding_key(
    project_root: str | os.PathLike[str],
    channel_id: str,
    agent: str,
) -> tuple[str, str, str]:
    if not isinstance(channel_id, str) or not channel_id.strip():
        raise ValueError("channel_id must be non-empty")
    if agent not in {"claude", "codex"}:
        raise ValueError("agent must be 'claude' or 'codex'")
    return (_canonical_project_root(project_root), channel_id, agent)


def _binding_key_text(key: tuple[str, str, str]) -> str:
    return json.dumps(list(key), ensure_ascii=False, separators=(",", ":"))


def _binding_key_from_text(value: Any) -> tuple[str, str, str]:
    if not isinstance(value, str):
        raise InvalidStateError("Invalid persisted binding key")
    try:
        parts = json.loads(value)
    except json.JSONDecodeError as exc:
        raise InvalidStateError("Invalid persisted binding key") from exc
    if not isinstance(parts, list) or len(parts) != 3:
        raise InvalidStateError("Invalid persisted binding key")
    try:
        key = _canonical_binding_key(parts[0], parts[1], parts[2])
    except (TypeError, ValueError) as exc:
        raise InvalidStateError("Invalid persisted binding key") from exc
    if _binding_key_text(key) != value:
        raise InvalidStateError("Persisted binding key is not canonical")
    return key


def _validate_session_id(value: Any, field_name: str = "session_id") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be non-empty")
    return value


def _validate_binding_record(
    key_text: str,
    record: Any,
) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise InvalidStateError("Persisted binding must be a mapping")
    required = {
        "project_root",
        "channel_id",
        "agent",
        "session_id",
        "generation",
        "enabled",
        "last_seen",
        "adapter_receipt",
    }
    if not required.issubset(record):
        raise InvalidStateError("Persisted binding is missing required fields")
    key = _binding_key_from_text(key_text)
    if (record["project_root"], record["channel_id"], record["agent"]) != key:
        raise InvalidStateError("Persisted binding fields do not match its key")
    try:
        _validate_session_id(record["session_id"])
    except ValueError as exc:
        raise InvalidStateError("Invalid persisted binding session_id") from exc
    generation = record["generation"]
    if isinstance(generation, bool) or not isinstance(generation, int) or generation <= 0:
        raise InvalidStateError("Invalid persisted binding generation")
    if not isinstance(record["enabled"], bool):
        raise InvalidStateError("Invalid persisted binding enabled flag")
    _validate_timestamp(record["last_seen"], "last_seen")
    if not isinstance(record["adapter_receipt"], dict):
        raise InvalidStateError("Invalid persisted adapter_receipt")
    return record


@dataclass(frozen=True, slots=True)
class CleanJoinToken:
    token_id: str
    project_root: str
    channel_id: str
    agent: str
    expected_generation: int
    expires_at: float

    @property
    def binding_key(self) -> tuple[str, str, str]:
        return (self.project_root, self.channel_id, self.agent)


def _clean_token_from_record(token_id: str, record: Any) -> CleanJoinToken:
    if not isinstance(record, dict):
        raise InvalidStateError("Persisted clean-join token must be a mapping")
    required = {
        "token_id",
        "project_root",
        "channel_id",
        "agent",
        "expected_generation",
        "expires_at",
    }
    if not required.issubset(record) or record["token_id"] != token_id:
        raise InvalidStateError("Invalid persisted clean-join token")
    _validate_uuid(token_id, "token_id")
    try:
        binding_key = _canonical_binding_key(
            record["project_root"],
            record["channel_id"],
            record["agent"],
        )
    except (TypeError, ValueError) as exc:
        raise InvalidStateError("Invalid clean-join binding key") from exc
    generation = record["expected_generation"]
    if isinstance(generation, bool) or not isinstance(generation, int) or generation <= 0:
        raise InvalidStateError("Invalid clean-join expected_generation")
    expires_at = _validate_timestamp(record["expires_at"], "expires_at")
    return CleanJoinToken(
        token_id=token_id,
        project_root=binding_key[0],
        channel_id=binding_key[1],
        agent=binding_key[2],
        expected_generation=generation,
        expires_at=expires_at,
    )


def _new_binding_state() -> dict[str, Any]:
    return {
        "schema_version": _SCHEMA_VERSION,
        "bindings": {},
        "clean_join_tokens": {},
    }


def _load_binding_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _new_binding_state()
    state = _read_persisted_mapping(path)
    schema_version = state.get("schema_version")
    if type(schema_version) is not int or schema_version != _SCHEMA_VERSION:
        raise InvalidStateError("Invalid bindings schema_version")
    bindings = state.get("bindings")
    tokens = state.get("clean_join_tokens")
    if not isinstance(bindings, dict) or not isinstance(tokens, dict):
        raise InvalidStateError("Invalid bindings registry schema")
    for key_text, record in bindings.items():
        _validate_binding_record(key_text, record)
    for token_id, record in tokens.items():
        _clean_token_from_record(token_id, record)
    return state


def _adapter_receipt(
    value: Mapping[str, Any] | None,
    current: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if value is None:
        previous = {} if current is None else current["adapter_receipt"]
        return copy.deepcopy(previous)
    if not isinstance(value, Mapping):
        raise ValueError("adapter_receipt must be a mapping")
    return copy.deepcopy(dict(value))


class BindingRegistry:
    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        lock_timeout: float = _FILE_LOCK_TIMEOUT_SECONDS,
    ) -> None:
        if (
            isinstance(lock_timeout, bool)
            or not isinstance(lock_timeout, (int, float))
            or not math.isfinite(lock_timeout)
            or lock_timeout < 0
        ):
            raise ValueError("lock_timeout must be a finite non-negative number")
        self.path = Path(path)
        self.lock_timeout = float(lock_timeout)

    @staticmethod
    def canonical_key(
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
    ) -> tuple[str, str, str]:
        return _canonical_binding_key(project_root, channel_id, agent)

    @contextmanager
    def _transaction(self):
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            yield _load_binding_state(self.path)

    def get(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
    ) -> dict[str, Any] | None:
        key_text = _binding_key_text(self.canonical_key(project_root, channel_id, agent))
        with self._transaction() as state:
            binding = state["bindings"].get(key_text)
            if binding is None or not binding["enabled"]:
                return None
            return copy.deepcopy(binding)

    def bind(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
        session_id: str,
        *,
        adapter_receipt: Mapping[str, Any] | None = None,
        takeover: bool = False,
        now: float | None = None,
    ) -> dict[str, Any]:
        key = self.canonical_key(project_root, channel_id, agent)
        key_text = _binding_key_text(key)
        session_id = _validate_session_id(session_id)
        timestamp = _timestamp(now)
        if not isinstance(takeover, bool):
            raise ValueError("takeover must be a boolean")
        with self._transaction() as state:
            current = state["bindings"].get(key_text)
            if current is None:
                generation = 1
            elif current["session_id"] == session_id:
                generation = current["generation"]
            else:
                if not takeover:
                    raise BindingConflictError(
                        f"Binding already belongs to session {current['session_id']}"
                    )
                generation = current["generation"] + 1
            binding = {
                "project_root": key[0],
                "channel_id": key[1],
                "agent": key[2],
                "session_id": session_id,
                "generation": generation,
                "enabled": True,
                "last_seen": timestamp,
                "adapter_receipt": _adapter_receipt(adapter_receipt, current),
            }
            state["bindings"][key_text] = binding
            write_mapping_atomic(self.path, state)
            return copy.deepcopy(binding)

    def disable(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
        *,
        expected_session_id: str,
        expected_generation: int,
        now: float | None = None,
    ) -> bool:
        key = self.canonical_key(project_root, channel_id, agent)
        key_text = _binding_key_text(key)
        expected_session_id = _validate_session_id(
            expected_session_id,
            "expected_session_id",
        )
        if (
            isinstance(expected_generation, bool)
            or not isinstance(expected_generation, int)
            or expected_generation <= 0
        ):
            raise ValueError("expected_generation must be a positive integer")
        timestamp = _timestamp(now)
        with self._transaction() as state:
            binding = state["bindings"].get(key_text)
            if binding is None or not binding["enabled"]:
                return False
            if (
                binding["session_id"] != expected_session_id
                or binding["generation"] != expected_generation
            ):
                return False
            binding["enabled"] = False
            binding["last_seen"] = timestamp
            token_ids = [
                token_id
                for token_id, record in state["clean_join_tokens"].items()
                if _clean_token_from_record(token_id, record).binding_key == key
            ]
            for token_id in token_ids:
                del state["clean_join_tokens"][token_id]
            write_mapping_atomic(self.path, state)
            return True

    def issue_clean_join_token(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
        *,
        ttl_seconds: float = _DEFAULT_CLEAN_TOKEN_TTL_SECONDS,
        now: float | None = None,
    ) -> CleanJoinToken:
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, (int, float))
            or not math.isfinite(ttl_seconds)
            or ttl_seconds <= 0
            or ttl_seconds > _MAX_CLEAN_TOKEN_TTL_SECONDS
        ):
            raise ValueError(
                f"ttl_seconds must be greater than zero and at most {_MAX_CLEAN_TOKEN_TTL_SECONDS:g}"
            )
        key = self.canonical_key(project_root, channel_id, agent)
        key_text = _binding_key_text(key)
        timestamp = _timestamp(now)
        with self._transaction() as state:
            binding = state["bindings"].get(key_text)
            if binding is None or not binding["enabled"]:
                raise CleanJoinError("Cannot issue a token for an inactive binding")
            token_id = str(uuid.uuid4())
            token = CleanJoinToken(
                token_id=token_id,
                project_root=key[0],
                channel_id=key[1],
                agent=key[2],
                expected_generation=binding["generation"],
                expires_at=timestamp + float(ttl_seconds),
            )
            state["clean_join_tokens"][token_id] = {
                "token_id": token.token_id,
                "project_root": token.project_root,
                "channel_id": token.channel_id,
                "agent": token.agent,
                "expected_generation": token.expected_generation,
                "expires_at": token.expires_at,
            }
            write_mapping_atomic(self.path, state)
            return token

    def claim_clean_join(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
        *,
        token_id: str,
        new_session_id: str,
        adapter_receipt: Mapping[str, Any] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        key = self.canonical_key(project_root, channel_id, agent)
        key_text = _binding_key_text(key)
        new_session_id = _validate_session_id(new_session_id, "new_session_id")
        timestamp = _timestamp(now)
        if not isinstance(token_id, str):
            raise CleanJoinError("Unknown clean-join token")
        with self._transaction() as state:
            token_record = state["clean_join_tokens"].get(token_id)
            if token_record is None:
                raise CleanJoinError("Unknown or already consumed clean-join token")
            token = _clean_token_from_record(token_id, token_record)
            binding = state["bindings"].get(key_text)
            if token.binding_key != key:
                raise CleanJoinError("Clean-join token belongs to another binding")
            if binding is None or not binding["enabled"]:
                raise CleanJoinError("Binding is not enabled")
            if timestamp >= token.expires_at:
                raise CleanJoinError("Clean-join token has expired")
            if binding["generation"] != token.expected_generation:
                raise CleanJoinError("Clean-join generation no longer matches")
            if binding["session_id"] == new_session_id:
                raise CleanJoinError("Clean-join session must be new")
            claimed = {
                "project_root": key[0],
                "channel_id": key[1],
                "agent": key[2],
                "session_id": new_session_id,
                "generation": binding["generation"] + 1,
                "enabled": True,
                "last_seen": timestamp,
                "adapter_receipt": _adapter_receipt(adapter_receipt, binding),
            }
            state["bindings"][key_text] = claimed
            del state["clean_join_tokens"][token_id]
            write_mapping_atomic(self.path, state)
            return copy.deepcopy(claimed)


def append_jsonl(
    path: str | os.PathLike[str],
    record: Mapping[str, Any],
) -> None:
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    log_path = Path(path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with _append_lock(log_path):
        with log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
