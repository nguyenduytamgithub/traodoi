from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime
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
_DEFAULT_RECEIPT_TTL_SECONDS = 120.0
_DEFAULT_BINDING_TTL_SECONDS = 120.0
_DEFAULT_PRESENCE_TTL_SECONDS = 30.0
_DEFAULT_DISPATCH_STALE_SECONDS = 30.0
WAKE_SCHEMA_VERSION = 2


class InvalidStateError(RuntimeError):
    """Raised when persisted state has an unexpected shape."""


class DegradedStateError(RuntimeError):
    """Raised when durable delivery data cannot be read without losing messages."""


class BindingConflictError(RuntimeError):
    """Raised when another enabled session already owns a binding."""


class CleanJoinError(RuntimeError):
    """Raised when a clean-join token cannot be claimed safely."""


class StaleWakeGenerationError(RuntimeError):
    """Raised when an obsolete endpoint tries to replace a newer wake."""


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    home: Path

    @property
    def bus_path(self) -> Path:
        return self.home / "bus"

    @property
    def app_config_path(self) -> Path:
        return self.home / "app_config.json"

    @property
    def app_lease_path(self) -> Path:
        return self.home / "app-lease.json"

    @property
    def bindings_path(self) -> Path:
        return self.home / "bindings.json"

    @property
    def event_sequence_path(self) -> Path:
        return self.home / "event-sequence.json"

    @property
    def wake_outbox_path(self) -> Path:
        return self.home / "wake_outbox.json"

    @property
    def legacy_context_path(self) -> Path:
        return self.home / "legacy-context.json"

    @property
    def delivery_artifacts_path(self) -> Path:
        return self.home / "delivery_artifacts"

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


@contextmanager
def try_process_lock(path: str | os.PathLike[str]):
    """Try one OS-owned cross-process lock without waiting for another waiter."""

    try:
        with _exclusive_file_lock(Path(path), timeout=0):
            yield True
    except TimeoutError:
        yield False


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


@dataclass(frozen=True, slots=True)
class AppContext:
    project_root: str
    channel_id: str


def _app_context(project_root: str | os.PathLike[str], channel_id: str) -> AppContext:
    if not isinstance(channel_id, str) or not channel_id.strip():
        raise ValueError("channel_id must be non-empty")
    return AppContext(
        project_root=_canonical_project_root(project_root),
        channel_id=channel_id,
    )


def _load_saved_app_context(paths: RuntimePaths) -> AppContext | None:
    if not paths.app_config_path.exists():
        return None
    state = _read_persisted_mapping(paths.app_config_path)
    if (
        type(state.get("schema_version")) is not int
        or state["schema_version"] != _SCHEMA_VERSION
        or "project_root" not in state
        or "channel_id" not in state
    ):
        raise InvalidStateError("Invalid app_config schema")
    try:
        context = _app_context(state["project_root"], state["channel_id"])
    except (TypeError, ValueError) as exc:
        raise InvalidStateError("Invalid app_config context") from exc
    if context.project_root != state["project_root"]:
        raise InvalidStateError("app_config project_root is not canonical")
    return context


def save_app_context(
    paths: RuntimePaths,
    project_root: str | os.PathLike[str],
    channel_id: str,
) -> AppContext:
    context = _app_context(project_root, channel_id)
    write_mapping_atomic(
        paths.app_config_path,
        {
            "schema_version": _SCHEMA_VERSION,
            "project_root": context.project_root,
            "channel_id": context.channel_id,
        },
    )
    return context


def resolve_app_context(
    paths: RuntimePaths,
    *,
    project_root: str | os.PathLike[str] | None = None,
    channel_id: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> AppContext | None:
    """Resolve one opt-in context without inferring it from this repository."""

    if project_root is not None or channel_id is not None:
        if project_root is None or channel_id is None:
            raise ValueError("project_root and channel_id must be provided together")
        return _app_context(project_root, channel_id)

    environment = os.environ if environ is None else environ
    env_project = environment.get("TRAODOI_PROJECT_ROOT")
    env_channel = environment.get("TRAODOI_CHANNEL_ID")
    if env_project is not None or env_channel is not None:
        if env_project is None or env_channel is None:
            raise ValueError(
                "TRAODOI_PROJECT_ROOT and TRAODOI_CHANNEL_ID must be set together"
            )
        return _app_context(env_project, env_channel)

    return _load_saved_app_context(paths)


def _load_legacy_context(paths: RuntimePaths) -> AppContext | None:
    if not paths.legacy_context_path.exists():
        return None
    state = _read_persisted_mapping(paths.legacy_context_path)
    if state.get("schema_version") != 1:
        raise InvalidStateError("Invalid legacy context schema")
    try:
        context = _app_context(state["project_root"], state["channel_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidStateError("Invalid legacy context") from exc
    if context.project_root != state["project_root"]:
        raise InvalidStateError("Legacy project_root is not canonical")
    return context


def load_legacy_context(paths: RuntimePaths) -> AppContext | None:
    """Read the immutable legacy association without mutable app config."""

    return _load_legacy_context(paths)


def ensure_legacy_context(
    paths: RuntimePaths,
    project_root: str | os.PathLike[str],
    channel_id: str,
) -> AppContext:
    """Pin all pre-scope migrated events to exactly one durable context."""

    requested = _app_context(project_root, channel_id)
    with _exclusive_file_lock(paths.legacy_context_path):
        current = _load_legacy_context(paths)
        if current is not None:
            return current
        write_mapping_atomic(
            paths.legacy_context_path,
            {
                "schema_version": 1,
                "project_root": requested.project_root,
                "channel_id": requested.channel_id,
            },
        )
        return requested


def delivery_cursor_path(
    paths: RuntimePaths,
    project_root: str | os.PathLike[str],
    channel_id: str,
    agent: str,
) -> Path:
    context = _app_context(project_root, channel_id)
    if agent not in {"claude", "codex"}:
        raise ValueError("agent must be 'claude' or 'codex'")
    legacy = _load_legacy_context(paths)
    if legacy == context:
        return paths.bus_path / "cursors" / f"{agent}.json"
    identity = json.dumps(
        [context.project_root, context.channel_id, agent],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(identity).hexdigest()
    return paths.bus_path / "cursors" / "scoped" / f"{agent}-{digest}.json"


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


def _validated_adapter_receipt(
    value: Mapping[str, Any],
    *,
    session_id: str,
    generation: int,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("adapter_receipt must be a mapping")
    receipt = dict(value)
    required = {
        "adapter",
        "session_id",
        "generation",
        "verified",
        "healthy",
        "checked_at",
    }
    allowed = required | {"binary", "version", "error"}
    if set(receipt) - allowed or not required.issubset(receipt):
        raise ValueError("adapter_receipt has invalid fields")
    if not isinstance(receipt["adapter"], str) or not receipt["adapter"].strip():
        raise ValueError("adapter_receipt adapter must be non-empty")
    if receipt["session_id"] != session_id or receipt["generation"] != generation:
        raise ValueError("adapter_receipt identity must match the binding")
    if not isinstance(receipt["verified"], bool) or not isinstance(
        receipt["healthy"], bool
    ):
        raise ValueError("adapter_receipt health flags must be booleans")
    receipt["checked_at"] = _timestamp(receipt["checked_at"])
    for field_name in ("binary", "version", "error"):
        if field_name in receipt and (
            not isinstance(receipt[field_name], str) or not receipt[field_name]
        ):
            raise ValueError(f"adapter_receipt {field_name} must be non-empty")
    return copy.deepcopy(receipt)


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

    @contextmanager
    def endpoint_guard(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
    ):
        """Serialize ownership transitions and wake side effects per endpoint."""

        key_text = _binding_key_text(
            self.canonical_key(project_root, channel_id, agent)
        )
        digest = hashlib.sha256(key_text.encode("utf-8")).hexdigest()
        target = self.path.with_name(f"{self.path.name}.endpoint-{digest}")
        with _exclusive_file_lock(target, timeout=self.lock_timeout):
            yield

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

    def inspect(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
    ) -> dict[str, Any] | None:
        """Return a validated binding including disabled records for diagnostics."""

        key_text = _binding_key_text(self.canonical_key(project_root, channel_id, agent))
        with self._transaction() as state:
            binding = state["bindings"].get(key_text)
            return None if binding is None else copy.deepcopy(binding)

    def enabled_bindings(self) -> list[dict[str, Any]]:
        """Return a stable snapshot of every enabled endpoint binding."""

        with self._transaction() as state:
            return [
                copy.deepcopy(binding)
                for binding in state["bindings"].values()
                if binding["enabled"]
            ]

    def find_enabled_session(
        self,
        project_root: str | os.PathLike[str],
        agent: str,
        session_id: str,
    ) -> dict[str, Any] | None:
        """Resolve one exact enabled endpoint without mutable GUI context."""

        canonical_project = _canonical_project_root(project_root)
        if agent not in {"claude", "codex"}:
            raise ValueError("agent must be 'claude' or 'codex'")
        validated_agent = agent
        validated_session = _validate_session_id(session_id)
        matches = [
            binding
            for binding in self.enabled_bindings()
            if binding["project_root"] == canonical_project
            and binding["agent"] == validated_agent
            and binding["session_id"] == validated_session
        ]
        if len(matches) != 1:
            return None
        return matches[0]

    def find_unique_enabled_session(
        self,
        agent: str,
        session_id: str,
    ) -> dict[str, Any] | None:
        """Resolve a session globally only when it identifies one endpoint."""

        if agent not in {"claude", "codex"}:
            raise ValueError("agent must be 'claude' or 'codex'")
        validated_session = _validate_session_id(session_id)
        matches = [
            binding
            for binding in self.enabled_bindings()
            if binding["agent"] == agent
            and binding["session_id"] == validated_session
        ]
        if len(matches) != 1:
            return None
        return matches[0]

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
        with self.endpoint_guard(*key):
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
        with self.endpoint_guard(*key):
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

    def update_adapter_receipt(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
        *,
        expected_session_id: str,
        expected_generation: int,
        adapter_receipt: Mapping[str, Any],
        now: float | None = None,
    ) -> bool:
        """Update adapter health only when the exact enabled owner still matches."""

        key_text = _binding_key_text(
            self.canonical_key(project_root, channel_id, agent)
        )
        expected_session_id = _validate_session_id(
            expected_session_id, "expected_session_id"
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
            if (
                binding is None
                or not binding["enabled"]
                or binding["session_id"] != expected_session_id
                or binding["generation"] != expected_generation
            ):
                return False
            receipt = _validated_adapter_receipt(
                adapter_receipt,
                session_id=expected_session_id,
                generation=expected_generation,
            )
            previous_checked_at = _observed_timestamp(
                binding["adapter_receipt"].get("checked_at")
            )
            if (
                previous_checked_at is not None
                and receipt["checked_at"] < previous_checked_at
            ):
                return False
            binding["adapter_receipt"] = receipt
            binding["last_seen"] = max(binding["last_seen"], timestamp)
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
        with self.endpoint_guard(*key):
            with self._transaction() as state:
                return self._claim_clean_join_locked(
                    state,
                    key,
                    key_text,
                    token_id,
                    new_session_id,
                    adapter_receipt,
                    timestamp,
                )

    def claim_available_clean_join(
        self,
        project_root: str | os.PathLike[str],
        channel_id: str,
        agent: str,
        new_session_id: str,
        *,
        adapter_receipt: Mapping[str, Any] | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim the sole valid clean token for a newly opened chat."""

        key = self.canonical_key(project_root, channel_id, agent)
        key_text = _binding_key_text(key)
        new_session_id = _validate_session_id(new_session_id, "new_session_id")
        timestamp = _timestamp(now)
        with self.endpoint_guard(*key):
            with self._transaction() as state:
                binding = state["bindings"].get(key_text)
                valid_token_ids = []
                for token_id, token_record in state["clean_join_tokens"].items():
                    token = _clean_token_from_record(token_id, token_record)
                    if (
                        token.binding_key == key
                        and binding is not None
                        and binding["enabled"]
                        and timestamp < token.expires_at
                        and binding["generation"] == token.expected_generation
                        and binding["session_id"] != new_session_id
                    ):
                        valid_token_ids.append(token_id)
                if not valid_token_ids:
                    return None
                if len(valid_token_ids) != 1:
                    raise CleanJoinError(
                        "Clean join requires exactly one valid token for this binding"
                    )
                return self._claim_clean_join_locked(
                    state,
                    key,
                    key_text,
                    valid_token_ids[0],
                    new_session_id,
                    adapter_receipt,
                    timestamp,
                )

    def _claim_clean_join_locked(
        self,
        state: dict[str, Any],
        key: tuple[str, str, str],
        key_text: str,
        token_id: str,
        new_session_id: str,
        adapter_receipt: Mapping[str, Any] | None,
        timestamp: float,
    ) -> dict[str, Any]:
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


def agent_connection_status(
    paths: RuntimePaths,
    project_root: str | os.PathLike[str],
    channel_id: str,
    agent: str,
    *,
    presence: Mapping[str, Any] | None = None,
    now: float | None = None,
    process_alive: Callable[[int], bool] | None = None,
    receipt_ttl_seconds: float = _DEFAULT_RECEIPT_TTL_SECONDS,
    binding_ttl_seconds: float = _DEFAULT_BINDING_TTL_SECONDS,
    presence_ttl_seconds: float = _DEFAULT_PRESENCE_TTL_SECONDS,
) -> dict[str, Any]:
    checked_now = _timestamp(now)
    receipt_ttl = _validate_ttl(receipt_ttl_seconds, "receipt_ttl_seconds")
    binding_ttl = _validate_ttl(binding_ttl_seconds, "binding_ttl_seconds")
    presence_ttl = _validate_ttl(presence_ttl_seconds, "presence_ttl_seconds")
    registry = BindingRegistry(paths.bindings_path)
    binding = registry.inspect(project_root, channel_id, agent)
    last_seen = None if binding is None else binding["last_seen"]
    if not AppLease.is_live(
        paths.app_lease_path,
        now=checked_now,
        process_alive=process_alive,
    ):
        return {
            "agent": agent,
            "label": "DISCONNECTED",
            "reason": "TraoDoi app is not live",
            "last_seen": last_seen,
        }
    if binding is None:
        return {
            "agent": agent,
            "label": "DISCONNECTED",
            "reason": "agent is not bound",
            "last_seen": None,
        }
    if not binding["enabled"]:
        return {
            "agent": agent,
            "label": "DISCONNECTED",
            "reason": "binding is disabled",
            "last_seen": last_seen,
        }

    receipt = binding["adapter_receipt"]
    if receipt.get("verified") is not True:
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": str(
                receipt.get("error")
                or receipt.get("reason")
                or "adapter is unverified"
            ),
            "last_seen": last_seen,
        }
    if (
        receipt.get("session_id") != binding["session_id"]
        or type(receipt.get("generation")) is not int
        or receipt["generation"] != binding["generation"]
    ):
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": "adapter receipt identity does not match the binding",
            "last_seen": last_seen,
        }
    expected_adapter = "codex_queue" if agent == "codex" else "claude_hooks"
    if receipt.get("adapter") != expected_adapter:
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": "adapter receipt type does not match the agent",
            "last_seen": last_seen,
        }
    if agent == "codex" and any(
        not isinstance(receipt.get(field_name), str)
        or not receipt[field_name].strip()
        for field_name in ("binary", "version")
    ):
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": "codex executable or version verification is missing",
            "last_seen": last_seen,
        }
    if receipt.get("healthy") is not True:
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": str(
                receipt.get("error")
                or receipt.get("reason")
                or "adapter is unhealthy"
            ),
            "last_seen": last_seen,
        }
    expected_fields = {
        "adapter",
        "session_id",
        "generation",
        "verified",
        "healthy",
        "checked_at",
    }
    if agent == "codex":
        expected_fields.update({"binary", "version"})
    if set(receipt) != expected_fields:
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": "healthy adapter receipt fields are not exact",
            "last_seen": last_seen,
        }
    if not _is_fresh_timestamp(binding["last_seen"], checked_now, binding_ttl):
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": "binding last_seen is stale",
            "last_seen": last_seen,
        }
    receipt_seen = receipt.get("checked_at", receipt.get("last_seen"))
    if not _is_fresh_timestamp(receipt_seen, checked_now, receipt_ttl):
        return {
            "agent": agent,
            "label": "DEGRADED",
            "reason": "adapter receipt freshness is missing or stale",
            "last_seen": last_seen,
        }
    if (
        isinstance(presence, Mapping)
        and presence.get("state") == "thinking"
        and _is_fresh_timestamp(
            presence.get("last_seen", presence.get("at")),
            checked_now,
            presence_ttl,
        )
    ):
        return {
            "agent": agent,
            "label": "BUSY",
            "reason": "legacy presence is thinking",
            "last_seen": last_seen,
        }
    return {
        "agent": agent,
        "label": "CONNECTED",
        "reason": "adapter verified and healthy",
        "last_seen": last_seen,
    }


def _validate_ttl(value: Any, field_name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{field_name} must be a finite non-negative number")
    return float(value)


def _observed_timestamp(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value < 0:
            return None
        return float(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def _is_fresh_timestamp(value: Any, now: float, ttl_seconds: float) -> bool:
    observed = _observed_timestamp(value)
    if observed is None:
        return False
    age = now - observed
    return 0 <= age <= ttl_seconds


def _load_event_sequence_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"schema_version": _SCHEMA_VERSION, "last_event_seq": 0}
    state = _read_persisted_mapping(path)
    sequence = state.get("last_event_seq")
    if (
        type(state.get("schema_version")) is not int
        or state["schema_version"] != _SCHEMA_VERSION
        or isinstance(sequence, bool)
        or not isinstance(sequence, int)
        or sequence < 0
    ):
        raise InvalidStateError("Invalid event sequence state")
    return state


class EventJournal:
    """Assign one durable bus-wide sequence before appending an event."""

    def __init__(
        self,
        sequence_path: str | os.PathLike[str],
        *,
        lock_timeout: float = _FILE_LOCK_TIMEOUT_SECONDS,
    ) -> None:
        self.sequence_path = Path(sequence_path)
        self.lock_timeout = float(lock_timeout)

    def append(
        self,
        thread_path: str | os.PathLike[str],
        record: Mapping[str, Any],
    ) -> int:
        if not isinstance(record, Mapping):
            raise ValueError("record must be a mapping")
        with _exclusive_file_lock(self.sequence_path, timeout=self.lock_timeout):
            state = _load_event_sequence_state(self.sequence_path)
            event_seq = state["last_event_seq"] + 1
            state["last_event_seq"] = event_seq
            # The reservation is committed before the append. A crash may leave a
            # gap, but a later writer can never reuse this sequence.
            write_mapping_atomic(self.sequence_path, state)
            sequenced = dict(record)
            sequenced["event_seq"] = event_seq
            append_jsonl(thread_path, sequenced)
            return event_seq

    def append_scoped(
        self,
        thread_path: str | os.PathLike[str],
        record: Mapping[str, Any],
        *,
        requested_scope: tuple[str, str] | None,
        legacy_scope: tuple[str, str] | None,
    ) -> tuple[int, tuple[str, str] | None]:
        """Append while preserving the thread's first durable context."""

        if not isinstance(record, Mapping):
            raise ValueError("record must be a mapping")

        def normalize_scope(
            scope: tuple[str, str] | None, field_name: str
        ) -> tuple[str, str] | None:
            if scope is None:
                return None
            if not isinstance(scope, tuple) or len(scope) != 2:
                raise ValueError(f"{field_name} must be a project/channel tuple")
            context = _app_context(scope[0], scope[1])
            return (context.project_root, context.channel_id)

        requested = normalize_scope(requested_scope, "requested_scope")
        legacy = normalize_scope(legacy_scope, "legacy_scope")
        log_path = Path(thread_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with _exclusive_file_lock(self.sequence_path, timeout=self.lock_timeout):
            with _append_lock(log_path):
                events = _read_jsonl_unlocked(log_path)
                if events:
                    resolved_scope = _event_delivery_scope(
                        events,
                        thread_id=log_path.stem,
                        legacy_scope=legacy,
                    )
                    actual = (
                        None
                        if resolved_scope is _EXPLICIT_UNSCOPED_SCOPE
                        else resolved_scope
                    )
                    if (
                        resolved_scope is not _EXPLICIT_UNSCOPED_SCOPE
                        and actual is None
                    ):
                        raise DegradedStateError(
                            f"Cannot prove legacy delivery context in {log_path.stem}"
                        )
                else:
                    actual = requested

                sequenced = dict(record)
                if actual is not None:
                    sequenced["project_root"], sequenced["channel_id"] = actual
                elif not events:
                    sequenced["_traodoi_thread_scope"] = "unscoped"
                state = _load_event_sequence_state(self.sequence_path)
                event_seq = state["last_event_seq"] + 1
                state["last_event_seq"] = event_seq
                sequenced["event_seq"] = event_seq
                line = json.dumps(
                    sequenced, ensure_ascii=False, separators=(",", ":")
                ) + "\n"
                write_mapping_atomic(self.sequence_path, state)
                with log_path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(line)
                    handle.flush()
                    os.fsync(handle.fileno())
                return event_seq, actual


def _read_jsonl_unlocked(log_path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        handle = log_path.open("r", encoding="utf-8")
    except FileNotFoundError:
        return records
    try:
        with handle:
            for line_number, raw in enumerate(handle, start=1):
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise DegradedStateError(
                        f"Invalid JSONL record in {log_path} at line {line_number}"
                    ) from exc
                if not isinstance(record, dict):
                    raise DegradedStateError(
                        f"Non-mapping JSONL record in {log_path} at line {line_number}"
                    )
                records.append(record)
    except UnicodeDecodeError as exc:
        raise DegradedStateError(f"Invalid UTF-8 JSONL data in {log_path}") from exc
    return records


def read_jsonl_strict(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Read a complete JSONL snapshot or raise a typed degraded-state error."""

    log_path = Path(path)
    with _append_lock(log_path):
        return _read_jsonl_unlocked(log_path)


def _load_cursor_state(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    state = _read_persisted_mapping(path)
    for thread_id, count in state.items():
        if (
            not isinstance(thread_id, str)
            or not thread_id
            or isinstance(count, bool)
            or not isinstance(count, int)
            or count < 0
        ):
            raise InvalidStateError("Invalid delivery cursor state")
    return state


@dataclass(frozen=True, slots=True)
class DeliveryThreadSnapshot:
    thread_id: str
    events: tuple[dict[str, Any], ...]
    messages: tuple[dict[str, Any], ...]
    unread: tuple[dict[str, Any], ...]
    seen: int
    upto_message: int


@dataclass(frozen=True, slots=True)
class DeliveryOutput:
    """Rendered delivery plus the exact per-thread prefix it represents."""

    text: str
    advance_to: Mapping[str, int]


def _validated_delivery_message(
    record: Mapping[str, Any],
    *,
    thread_id: str,
    message_index: int,
) -> dict[str, Any]:
    """Return a defensive copy of one message safe for delivery rendering."""

    if not isinstance(record, Mapping):
        raise DegradedStateError(
            f"Invalid delivery message in {thread_id} at message {message_index}"
        )
    kind = record.get("kind")
    sender = record.get("from")
    text = record.get("text")
    if kind not in {"message", "decision"}:
        raise DegradedStateError(
            f"Invalid delivery kind in {thread_id} at message {message_index}"
        )
    if sender not in {"claude", "codex", "user"}:
        raise DegradedStateError(
            f"Invalid delivery sender in {thread_id} at message {message_index}"
        )
    if not isinstance(text, str):
        raise DegradedStateError(
            f"Invalid delivery text in {thread_id} at message {message_index}"
        )

    optional_types = {
        "at": str,
        "head": str,
        "agree": bool,
        "counts_round": bool,
    }
    for field_name, expected_type in optional_types.items():
        if field_name in record and type(record[field_name]) is not expected_type:
            raise DegradedStateError(
                f"Invalid delivery {field_name} in {thread_id} "
                f"at message {message_index}"
            )
    for field_name, minimum in (("event_seq", 1), ("round", 0)):
        if field_name not in record:
            continue
        value = record[field_name]
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise DegradedStateError(
                f"Invalid delivery {field_name} in {thread_id} "
                f"at message {message_index}"
            )
    return dict(record)


def _validated_delivery_messages(
    events: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    *,
    thread_id: str,
) -> tuple[dict[str, Any], ...]:
    messages = []
    allowed_event_kinds = {"meta", "meta_update", "message", "decision"}
    for record in events:
        kind = record.get("kind")
        if not isinstance(kind, str) or kind not in allowed_event_kinds:
            raise DegradedStateError(f"Invalid event kind in {thread_id}")
        if kind not in {"message", "decision"}:
            continue
        messages.append(
            _validated_delivery_message(
                record,
                thread_id=thread_id,
                message_index=len(messages) + 1,
            )
        )
    return tuple(messages)


_EXPLICIT_UNSCOPED_SCOPE = object()


def _event_delivery_scope(
    events: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    *,
    thread_id: str,
    legacy_scope: tuple[str, str] | None,
) -> tuple[str, str] | object | None:
    if _explicit_unscoped_thread(events, thread_id=thread_id):
        return _EXPLICIT_UNSCOPED_SCOPE
    scopes = set()
    has_unscoped = False
    for record in events:
        project = record.get("project_root")
        channel = record.get("channel_id")
        if project is None and channel is None:
            has_unscoped = True
            continue
        if (
            project is None
            or channel is None
            or not isinstance(channel, str)
            or not channel.strip()
        ):
            raise DegradedStateError(f"Partial delivery scope in {thread_id}")
        try:
            canonical_project = _canonical_project_root(project)
        except (TypeError, ValueError) as exc:
            raise DegradedStateError(f"Invalid delivery scope in {thread_id}") from exc
        if canonical_project != project:
            raise DegradedStateError(f"Non-canonical delivery scope in {thread_id}")
        scopes.add((canonical_project, channel))
    if len(scopes) > 1:
        raise DegradedStateError(f"Mixed delivery contexts in {thread_id}")
    if scopes:
        scoped = next(iter(scopes))
        if has_unscoped and (legacy_scope is None or scoped != legacy_scope):
            raise DegradedStateError(
                f"Unscoped legacy events conflict with scoped context in {thread_id}"
            )
        return scoped
    return legacy_scope


def _explicit_unscoped_thread(
    events: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    *,
    thread_id: str,
) -> bool:
    marker_indexes = [
        index
        for index, record in enumerate(events)
        if "_traodoi_thread_scope" in record
    ]
    if not marker_indexes:
        return False
    if (
        marker_indexes != [0]
        or events[0].get("_traodoi_thread_scope") != "unscoped"
        or any(
            "project_root" in record or "channel_id" in record
            for record in events
        )
    ):
        raise DegradedStateError(f"Invalid explicit thread scope in {thread_id}")
    return True


def deliver_unread(
    cursor_path: str | os.PathLike[str],
    agent: str,
    thread_paths: Mapping[str, str | os.PathLike[str]],
    *,
    render: Callable[
        [tuple[DeliveryThreadSnapshot, ...]],
        str | DeliveryOutput,
    ],
    output: Callable[[str], Any],
    peek: bool = False,
    lock_timeout: float = _FILE_LOCK_TIMEOUT_SECONDS,
    sequence_path: str | os.PathLike[str] | None = None,
    delivery_scope: tuple[str, str] | None = None,
    legacy_scope: tuple[str, str] | None = None,
) -> int:
    """Strictly snapshot, render, output and then commit one agent cursor."""

    if not isinstance(agent, str) or not agent:
        raise ValueError("agent must be non-empty")
    if not isinstance(thread_paths, Mapping):
        raise ValueError("thread_paths must be a mapping")
    if not isinstance(peek, bool):
        raise ValueError("peek must be a boolean")
    normalized_paths: list[tuple[str, Path]] = []
    for thread_id, thread_path in thread_paths.items():
        if not isinstance(thread_id, str) or not thread_id:
            raise ValueError("thread_id must be non-empty")
        normalized_paths.append((thread_id, Path(thread_path)))

    state_path = Path(cursor_path)
    with _exclusive_file_lock(state_path, timeout=lock_timeout):
        cursor = _load_cursor_state(state_path)
        snapshots: list[DeliveryThreadSnapshot] = []
        next_cursor = dict(cursor)
        delivered = 0
        barrier = (
            nullcontext()
            if sequence_path is None
            else _exclusive_file_lock(Path(sequence_path), timeout=lock_timeout)
        )
        # Lock order is cursor -> bus sequence -> sorted thread. Event writers
        # take bus sequence -> thread and never take a cursor lock, so a reader
        # cannot observe a later cross-thread sequence while an earlier append
        # is still between reservation and persistence.
        with barrier:
            for thread_id, thread_path in sorted(normalized_paths):
                events = read_jsonl_strict(thread_path)
                if delivery_scope is not None and _event_delivery_scope(
                    events,
                    thread_id=thread_id,
                    legacy_scope=legacy_scope,
                ) != delivery_scope:
                    continue
                messages = _validated_delivery_messages(
                    events,
                    thread_id=thread_id,
                )
                seen = cursor.get(thread_id, 0)
                unread = tuple(
                    message
                    for index, message in enumerate(messages, start=1)
                    if index > seen and message.get("from") != agent
                )
                snapshots.append(
                    DeliveryThreadSnapshot(
                        thread_id=thread_id,
                        events=tuple(events),
                        messages=messages,
                        unread=unread,
                        seen=seen,
                        upto_message=len(messages),
                    )
                )
                if len(messages) > seen:
                    next_cursor[thread_id] = len(messages)

        rendered = render(tuple(snapshots))
        if isinstance(rendered, DeliveryOutput):
            if not isinstance(rendered.text, str):
                raise TypeError("DeliveryOutput.text must be a string")
            if not isinstance(rendered.advance_to, Mapping):
                raise TypeError("DeliveryOutput.advance_to must be a mapping")
            snapshot_by_id = {snapshot.thread_id: snapshot for snapshot in snapshots}
            if any(thread_id not in snapshot_by_id for thread_id in rendered.advance_to):
                raise ValueError("DeliveryOutput contains an unknown thread")
            next_cursor = dict(cursor)
            delivered = 0
            for snapshot in snapshots:
                advanced = rendered.advance_to.get(snapshot.thread_id, snapshot.seen)
                if (
                    isinstance(advanced, bool)
                    or not isinstance(advanced, int)
                    or advanced < snapshot.seen
                    or advanced > snapshot.upto_message
                ):
                    raise ValueError("DeliveryOutput contains an invalid cursor prefix")
                if advanced > snapshot.seen:
                    next_cursor[snapshot.thread_id] = advanced
                    delivered += sum(
                        1
                        for message in snapshot.messages[snapshot.seen:advanced]
                        if message.get("from") != agent
                    )
            rendered_text = rendered.text
        elif isinstance(rendered, str):
            delivered = sum(len(snapshot.unread) for snapshot in snapshots)
            rendered_text = rendered
        else:
            raise TypeError("render must return a string or DeliveryOutput")
        output(rendered_text)
        if not peek and next_cursor != cursor:
            write_mapping_atomic(state_path, next_cursor)
        return delivered


def _wake_key(
    project_root: str | os.PathLike[str] | None,
    channel_id: str,
    agent: str,
    generation: int,
) -> tuple[str, str, str, int]:
    canonical_project = _canonical_project_root(
        Path.cwd() if project_root is None else project_root
    )
    if not isinstance(channel_id, str) or not channel_id.strip():
        raise ValueError("channel_id must be non-empty")
    if agent not in {"claude", "codex"}:
        raise ValueError("agent must be 'claude' or 'codex'")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation <= 0:
        raise ValueError("generation must be a positive integer")
    return canonical_project, channel_id, agent, generation


def _wake_key_text(key: tuple[str, str, str, int]) -> str:
    return json.dumps(list(key), ensure_ascii=False, separators=(",", ":"))


def _wake_key_from_text(value: Any) -> tuple[str, str, str, int]:
    if not isinstance(value, str):
        raise InvalidStateError("Invalid persisted wake key")
    try:
        parts = json.loads(value)
    except json.JSONDecodeError as exc:
        raise InvalidStateError("Invalid persisted wake key") from exc
    if not isinstance(parts, list) or len(parts) != 4:
        raise InvalidStateError("Invalid persisted wake key")
    try:
        key = _wake_key(parts[0], parts[1], parts[2], parts[3])
    except (TypeError, ValueError) as exc:
        raise InvalidStateError("Invalid persisted wake key") from exc
    if _wake_key_text(key) != value:
        raise InvalidStateError("Persisted wake key is not canonical")
    return key


def _validate_wake_record(key_text: str, record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise InvalidStateError("Persisted wake must be a mapping")
    required = {
        "wake_id",
        "project_root",
        "channel_id",
        "agent",
        "generation",
        "upto_event",
        "state",
        "created_at",
        "attempts",
        "last_error",
    }
    if not required.issubset(record):
        raise InvalidStateError("Persisted wake is missing required fields")
    key = _wake_key_from_text(key_text)
    if (
        record["project_root"],
        record["channel_id"],
        record["agent"],
        record["generation"],
    ) != key:
        raise InvalidStateError("Persisted wake fields do not match its key")
    _validate_uuid(record["wake_id"], "wake_id")
    upto_event = record["upto_event"]
    if (
        isinstance(upto_event, bool)
        or not isinstance(upto_event, int)
        or upto_event <= 0
    ):
        raise InvalidStateError("Invalid persisted wake upto_event")
    if record["state"] not in {
        "pending", "dispatching", "dispatched", "notified", "ambiguous"
    }:
        raise InvalidStateError("Invalid persisted wake state")
    _validate_timestamp(record["created_at"], "created_at")
    attempts = record["attempts"]
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        raise InvalidStateError("Invalid persisted wake attempts")
    if record["last_error"] is not None and not isinstance(record["last_error"], str):
        raise InvalidStateError("Invalid persisted wake last_error")
    next_retry_at = record.get("next_retry_at")
    if next_retry_at is not None:
        _validate_timestamp(next_retry_at, "next_retry_at")
    dispatched_at = record.get("dispatched_at")
    if dispatched_at is not None:
        _validate_timestamp(dispatched_at, "dispatched_at")
    notified_at = record.get("notified_at")
    if notified_at is not None:
        _validate_timestamp(notified_at, "notified_at")
    dispatch_id = record.get("dispatch_id")
    if dispatch_id is not None:
        _validate_uuid(dispatch_id, "dispatch_id")
    started_at = record.get("started_at")
    if started_at is not None:
        _validate_timestamp(started_at, "started_at")
    if record["state"] == "dispatching" and (
        dispatch_id is None or started_at is None
    ):
        raise InvalidStateError("Dispatching wake is missing ownership fields")
    return record


def _new_wake_state() -> dict[str, Any]:
    return {"schema_version": WAKE_SCHEMA_VERSION, "wakes": {}}


def _load_wake_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _new_wake_state()
    state = _read_persisted_mapping(path)
    if not isinstance(state.get("wakes"), dict):
        raise InvalidStateError("Invalid wake outbox schema")
    version = state.get("schema_version")
    if type(version) is not int:
        raise InvalidStateError("Invalid wake outbox schema")
    if version == 1:
        migrated = {"schema_version": WAKE_SCHEMA_VERSION, "wakes": {}}
        context = None
        for old_key_text, old_record in state["wakes"].items():
            if not isinstance(old_record, dict):
                raise InvalidStateError("Persisted wake must be a mapping")
            try:
                key_parts = json.loads(old_key_text)
            except (TypeError, json.JSONDecodeError) as exc:
                raise InvalidStateError("Invalid persisted wake key") from exc
            record = copy.deepcopy(old_record)
            if isinstance(key_parts, list) and len(key_parts) == 4:
                new_key_text = old_key_text
            elif isinstance(key_parts, list) and len(key_parts) == 3:
                # Validate the deployed v1 payload before trying to associate it
                # with a project.  Malformed evidence is corrupt state, while a
                # valid wake whose context cannot be proven is a degraded-state
                # condition that must remain available for recovery.
                validation_record = copy.deepcopy(record)
                validation_root = _canonical_project_root(path.parent)
                validation_record["project_root"] = validation_root
                _validate_wake_record(
                    _wake_key_text(
                        _wake_key(
                            validation_root,
                            key_parts[0],
                            key_parts[1],
                            key_parts[2],
                        )
                    ),
                    validation_record,
                )
                if context is None:
                    try:
                        migration_paths = RuntimePaths(home=path.parent)
                        context = _load_legacy_context(migration_paths)
                        if context is None:
                            saved_context = _load_saved_app_context(migration_paths)
                            if saved_context is not None:
                                # The saved app context is mutable. Pin the
                                # association before rewriting any v1 wake so a
                                # later GUI project switch cannot reinterpret
                                # the retained legacy evidence.
                                context = ensure_legacy_context(
                                    migration_paths,
                                    saved_context.project_root,
                                    saved_context.channel_id,
                                )
                    except (InvalidStateError, OSError) as exc:
                        raise DegradedStateError(
                            "Cannot prove legacy wake context; evidence retained"
                        ) from exc
                if context is None or key_parts[0] != context.channel_id:
                    raise DegradedStateError(
                        "Cannot prove legacy wake context; evidence retained"
                    )
                record["project_root"] = context.project_root
                new_key_text = _wake_key_text(
                    _wake_key(
                        context.project_root,
                        key_parts[0],
                        key_parts[1],
                        key_parts[2],
                    )
                )
            else:
                raise InvalidStateError("Invalid persisted wake key")
            if record.get("agent") == "claude" and record.get("state") == "dispatched":
                # The deployed v1 Stop hook persisted `dispatched` before its
                # stderr/exit-2 side effect. Treat that outcome as unknown and
                # retryable; a duplicate reminder is safer than permanent loss.
                record["state"] = "pending"
                record["last_error"] = "legacy Claude notification outcome unknown"
                record["next_retry_at"] = None
                record["dispatched_at"] = None
                record["dispatch_id"] = None
                record["started_at"] = None
            _validate_wake_record(new_key_text, record)
            if new_key_text in migrated["wakes"]:
                raise InvalidStateError("Duplicate wake after schema migration")
            migrated["wakes"][new_key_text] = record
        write_mapping_atomic(path, migrated)
        state = migrated
    elif version != WAKE_SCHEMA_VERSION:
        raise InvalidStateError("Invalid wake outbox schema")
    for key_text, record in state["wakes"].items():
        _validate_wake_record(key_text, record)
    return state


class WakeOutbox:
    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        default_project_root: str | os.PathLike[str] | None = None,
        lock_timeout: float = _FILE_LOCK_TIMEOUT_SECONDS,
    ) -> None:
        self.path = Path(path)
        self.default_project_root = (
            None
            if default_project_root is None
            else _canonical_project_root(default_project_root)
        )
        self.lock_timeout = float(lock_timeout)

    def _project(self, project_root: str | os.PathLike[str] | None) -> str:
        if project_root is not None:
            return _canonical_project_root(project_root)
        if self.default_project_root is not None:
            return self.default_project_root
        return _canonical_project_root(Path.cwd())

    def claim_wake(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        upto_event: int,
        now: float | None = None,
    ) -> dict[str, Any]:
        key = _wake_key(self._project(project_root), channel_id, agent, generation)
        if (
            isinstance(upto_event, bool)
            or not isinstance(upto_event, int)
            or upto_event <= 0
        ):
            raise ValueError("upto_event must be a positive integer")
        timestamp = _timestamp(now)
        key_text = _wake_key_text(key)
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            changed = False
            recipient_keys = [
                _wake_key_from_text(old_key_text)
                for old_key_text in state["wakes"]
                if _wake_key_from_text(old_key_text)[:3] == key[:3]
            ]
            if any(old_key[3] > generation for old_key in recipient_keys):
                raise StaleWakeGenerationError(
                    "A newer wake generation already exists for this recipient"
                )
            for old_key_text in list(state["wakes"]):
                old_key = _wake_key_from_text(old_key_text)
                if old_key[:3] == key[:3] and old_key[3] < generation:
                    del state["wakes"][old_key_text]
                    changed = True
            current = state["wakes"].get(key_text)
            covered_upto_event = (
                upto_event
                if current is None
                else max(upto_event, current["upto_event"])
            )
            if current is not None and current["state"] in {
                "pending",
                "dispatching",
                "ambiguous",
                "notified",
            }:
                if covered_upto_event > current["upto_event"]:
                    current["upto_event"] = covered_upto_event
                    changed = True
                if changed:
                    write_mapping_atomic(self.path, state)
                return {**copy.deepcopy(current), "created": False}
            if (
                current is not None
                and current["state"] == "dispatched"
                and covered_upto_event <= current["upto_event"]
            ):
                if changed:
                    write_mapping_atomic(self.path, state)
                return {**copy.deepcopy(current), "created": False}

            record = {
                "wake_id": str(uuid.uuid4()),
                "project_root": key[0],
                "channel_id": channel_id,
                "agent": agent,
                "generation": generation,
                "upto_event": covered_upto_event,
                "state": "pending",
                "created_at": timestamp,
                "attempts": 0,
                "last_error": None,
                "next_retry_at": None,
                "dispatched_at": None,
                "notified_at": None,
                "dispatch_id": None,
                "started_at": None,
            }
            state["wakes"][key_text] = record
            write_mapping_atomic(self.path, state)
            return {**copy.deepcopy(record), "created": True}

    def get_wake(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
    ) -> dict[str, Any] | None:
        key_text = _wake_key_text(
            _wake_key(self._project(project_root), channel_id, agent, generation)
        )
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            wake = state["wakes"].get(key_text)
            return None if wake is None else copy.deepcopy(wake)

    def get_wake_by_id(self, wake_id: str) -> dict[str, Any] | None:
        """Resolve one opaque wake id without consulting mutable app context."""

        _validate_uuid(wake_id, "wake_id")
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            matches = [
                copy.deepcopy(wake)
                for wake in state["wakes"].values()
                if wake["wake_id"] == wake_id
            ]
        if len(matches) > 1:
            raise InvalidStateError("Duplicate persisted wake id")
        return matches[0] if matches else None

    def pending_wake(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        timestamp = _timestamp(now)
        wake = self.get_wake(
            channel_id, agent, generation, project_root=project_root
        )
        if wake is None or wake["state"] not in {"pending", "notified"}:
            return None
        next_retry_at = wake.get("next_retry_at")
        if next_retry_at is not None and timestamp < next_retry_at:
            return None
        return wake

    def begin_dispatch(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        wake_id: str,
        now: float | None = None,
        stale_after: float = _DEFAULT_DISPATCH_STALE_SECONDS,
    ) -> dict[str, Any] | None:
        """Atomically own one dispatch attempt before any external side effect."""

        key_text = _wake_key_text(
            _wake_key(self._project(project_root), channel_id, agent, generation)
        )
        if not isinstance(wake_id, str) or not wake_id:
            raise ValueError("wake_id must be non-empty")
        timestamp = _timestamp(now)
        stale_seconds = _validate_ttl(stale_after, "stale_after")
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            wake = state["wakes"].get(key_text)
            if wake is None or wake["wake_id"] != wake_id:
                return None
            if wake["state"] == "dispatching":
                started_at = wake.get("started_at")
                if (
                    isinstance(started_at, (int, float))
                    and not isinstance(started_at, bool)
                    and timestamp - float(started_at) > stale_seconds
                ):
                    wake["state"] = "ambiguous"
                    wake["last_error"] = "dispatch owner ended without a durable result"
                    wake["next_retry_at"] = None
                    write_mapping_atomic(self.path, state)
                return None
            if wake["state"] != "pending":
                return None
            next_retry_at = wake.get("next_retry_at")
            if next_retry_at is not None and timestamp < next_retry_at:
                return None
            wake["state"] = "dispatching"
            wake["dispatch_id"] = str(uuid.uuid4())
            wake["started_at"] = timestamp
            wake["attempts"] += 1
            wake["last_error"] = None
            wake["next_retry_at"] = None
            wake["dispatched_at"] = None
            wake["notified_at"] = None
            write_mapping_atomic(self.path, state)
            return copy.deepcopy(wake)

    def mark_dispatched(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        wake_id: str,
        dispatch_id: str,
        now: float | None = None,
    ) -> bool:
        return self._finish_attempt(
            channel_id,
            agent,
            generation,
            project_root=project_root,
            wake_id=wake_id,
            dispatch_id=dispatch_id,
            state="dispatched",
            error=None,
            now=now,
        )

    def mark_notified(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        wake_id: str,
        now: float | None = None,
    ) -> bool:
        """Keep a signalled wake retryable until an exact join acknowledges it."""

        key_text = _wake_key_text(
            _wake_key(self._project(project_root), channel_id, agent, generation)
        )
        timestamp = _timestamp(now)
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            wake = state["wakes"].get(key_text)
            if (
                wake is None
                or wake["wake_id"] != wake_id
                or wake["state"] not in {"pending", "notified"}
            ):
                return False
            wake["state"] = "notified"
            wake["attempts"] += 1
            wake["notified_at"] = timestamp
            wake["last_error"] = None
            wake["dispatch_id"] = None
            wake["started_at"] = None
            delay = min(float(2 ** (wake["attempts"] - 1)), 30.0)
            wake["next_retry_at"] = timestamp + delay
            write_mapping_atomic(self.path, state)
            return True

    def mark_notification_failed(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        wake_id: str,
        error: str,
        now: float | None = None,
    ) -> bool:
        """Defer a certain pre-exit notification failure with bounded backoff."""

        if not isinstance(error, str) or not error:
            raise ValueError("error must be non-empty")
        key_text = _wake_key_text(
            _wake_key(self._project(project_root), channel_id, agent, generation)
        )
        timestamp = _timestamp(now)
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            wake = state["wakes"].get(key_text)
            if (
                wake is None
                or wake["wake_id"] != wake_id
                or wake["state"] not in {"pending", "notified"}
            ):
                return False
            wake["state"] = "pending"
            wake["attempts"] += 1
            wake["last_error"] = error
            wake["dispatch_id"] = None
            wake["started_at"] = None
            delay = min(float(2 ** (wake["attempts"] - 1)), 30.0)
            wake["next_retry_at"] = timestamp + delay
            write_mapping_atomic(self.path, state)
            return True

    def mark_failed(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        wake_id: str,
        dispatch_id: str,
        error: str,
        ambiguous: bool = False,
        now: float | None = None,
    ) -> bool:
        if not isinstance(error, str) or not error:
            raise ValueError("error must be non-empty")
        if not isinstance(ambiguous, bool):
            raise ValueError("ambiguous must be a boolean")
        return self._finish_attempt(
            channel_id,
            agent,
            generation,
            project_root=project_root,
            wake_id=wake_id,
            dispatch_id=dispatch_id,
            state="ambiguous" if ambiguous else "pending",
            error=error,
            now=now,
        )

    def _finish_attempt(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None,
        wake_id: str,
        dispatch_id: str,
        state: str,
        error: str | None,
        now: float | None,
    ) -> bool:
        key_text = _wake_key_text(
            _wake_key(self._project(project_root), channel_id, agent, generation)
        )
        if not isinstance(wake_id, str) or not wake_id:
            raise ValueError("wake_id must be non-empty")
        if not isinstance(dispatch_id, str) or not dispatch_id:
            raise ValueError("dispatch_id must be non-empty")
        timestamp = _timestamp(now)
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            persisted = _load_wake_state(self.path)
            wake = persisted["wakes"].get(key_text)
            if (
                wake is None
                or wake["wake_id"] != wake_id
                or wake["state"] != "dispatching"
                or wake.get("dispatch_id") != dispatch_id
            ):
                return False
            wake["state"] = state
            wake["last_error"] = error
            wake["dispatched_at"] = timestamp if state == "dispatched" else None
            if state == "pending":
                delay = min(float(2 ** (wake["attempts"] - 1)), 30.0)
                wake["next_retry_at"] = timestamp + delay
            else:
                wake["next_retry_at"] = None
            write_mapping_atomic(self.path, persisted)
            return True

    def acknowledge_covered(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        upto_event: int,
        wake_id: str | None = None,
    ) -> bool:
        key_text = _wake_key_text(
            _wake_key(self._project(project_root), channel_id, agent, generation)
        )
        if (
            isinstance(upto_event, bool)
            or not isinstance(upto_event, int)
            or upto_event < 0
        ):
            raise ValueError("upto_event must be a non-negative integer")
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            wake = state["wakes"].get(key_text)
            if (
                wake is None
                or (wake_id is not None and wake["wake_id"] != wake_id)
                or wake["upto_event"] > upto_event
            ):
                return False
            del state["wakes"][key_text]
            write_mapping_atomic(self.path, state)
            return True

    def clear_wake(
        self,
        channel_id: str,
        agent: str,
        generation: int,
        *,
        project_root: str | os.PathLike[str] | None = None,
        wake_id: str,
    ) -> bool:
        key = _wake_key(self._project(project_root), channel_id, agent, generation)
        if not isinstance(wake_id, str) or not wake_id:
            raise ValueError("wake_id must be non-empty")
        key_text = _wake_key_text(key)
        with _exclusive_file_lock(self.path, timeout=self.lock_timeout):
            state = _load_wake_state(self.path)
            current = state["wakes"].get(key_text)
            if current is None or current["wake_id"] != wake_id:
                return False
            del state["wakes"][key_text]
            write_mapping_atomic(self.path, state)
            return True


def wake_has_unread_opponent(
    paths: RuntimePaths,
    agent: str,
    wake: Mapping[str, Any],
) -> bool:
    """Check whether a wake covers unread non-self delivery without exposing text."""

    if agent not in {"claude", "codex"}:
        raise ValueError("agent must be 'claude' or 'codex'")
    if not isinstance(wake, Mapping):
        raise ValueError("wake must be a mapping")
    upto_event = wake.get("upto_event")
    project_root = wake.get("project_root")
    channel_id = wake.get("channel_id")
    if (
        isinstance(upto_event, bool)
        or not isinstance(upto_event, int)
        or upto_event <= 0
    ):
        raise ValueError("wake upto_event must be a positive integer")
    try:
        scope = (_canonical_project_root(project_root), channel_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("wake project/channel scope is invalid") from exc
    legacy = _load_legacy_context(paths)
    legacy_scope = (
        None if legacy is None else (legacy.project_root, legacy.channel_id)
    )
    threads_path = paths.bus_path / "threads"
    if not threads_path.is_dir():
        return False
    thread_paths = {
        thread_path.name[:-6]: thread_path
        for thread_path in sorted(threads_path.glob("*.jsonl"))
    }
    found = {"value": False}

    def render(snapshots):
        for snapshot in snapshots:
            for message in snapshot.unread:
                event_seq = message.get("event_seq")
                if (
                    isinstance(event_seq, int)
                    and not isinstance(event_seq, bool)
                    and event_seq <= upto_event
                ):
                    found["value"] = True
                    return ""
        return ""

    deliver_unread(
        delivery_cursor_path(paths, scope[0], scope[1], agent),
        agent,
        thread_paths,
        render=render,
        output=lambda _text: None,
        peek=True,
        sequence_path=paths.event_sequence_path,
        delivery_scope=scope,
        legacy_scope=legacy_scope,
    )
    return found["value"]

def _safe_wake_channel(channel_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.:-]+", "_", channel_id).strip("_")
    if not safe:
        safe = "channel"
    return safe[:80]


def _codex_receipt(
    binding: Mapping[str, Any],
    *,
    checked_at: float,
    healthy: bool,
    binary: str | None = None,
    error: str | None = None,
    version: str | None = None,
    verified: bool = True,
) -> dict[str, Any]:
    receipt = {
        "adapter": "codex_queue",
        "session_id": binding["session_id"],
        "generation": binding["generation"],
        "verified": verified,
        "healthy": healthy,
        "checked_at": checked_at,
    }
    if binary:
        receipt["binary"] = binary
    if version:
        receipt["version"] = version
    if error:
        receipt["error"] = error
    return receipt


def probe_codex_version(
    binary: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout: float = 5.0,
) -> str | None:
    """Verify one resolved Codex executable without invoking a shell."""

    if not isinstance(binary, str) or not binary:
        raise ValueError("binary must be non-empty")
    try:
        completed = runner(
            [binary, "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except Exception:
        return None
    if completed.returncode != 0 or not isinstance(completed.stdout, str):
        return None
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    return lines[0] if lines else None


def resolve_codex_binary(name: str = "codex") -> str | None:
    """Resolve Codex for terminals first, then the narrow desktop install root."""

    resolved = shutil.which(name)
    if resolved:
        return resolved
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return None
    install_root = Path(local_app_data) / "OpenAI" / "Codex" / "bin"
    candidates = sorted(
        (
            path.resolve(strict=False)
            for path in install_root.glob("*/codex.exe")
            if path.is_file()
        ),
        key=lambda path: str(path).casefold(),
        reverse=True,
    )
    return str(candidates[0]) if candidates else None


def _invoke_codex_queue_guarded(
    registry: BindingRegistry,
    paths: RuntimePaths,
    project_root: str | os.PathLike[str],
    channel_id: str,
    binding: Mapping[str, Any],
    argv: list[str],
    *,
    runner: Callable[..., Any],
    timeout: float,
    now: float,
    process_alive: Callable[[int], bool] | None,
) -> tuple[str, Any | None]:
    """Make the final owner check and external queue call one endpoint epoch."""

    with registry.endpoint_guard(project_root, channel_id, "codex"):
        current = registry.get(project_root, channel_id, "codex")
        if not AppLease.is_live(
            paths.app_lease_path, now=now, process_alive=process_alive
        ):
            return "lease_ended", None
        if (
            current is None
            or current["session_id"] != binding["session_id"]
            or current["generation"] != binding["generation"]
        ):
            return "binding_changed", None
        try:
            completed = runner(
                argv,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
            )
        except (subprocess.TimeoutExpired, TimeoutError):
            return "timeout", None
        except OSError:
            return "oserror", None
        except Exception:
            return "unknown", None
        return "completed", completed


def dispatch_codex_pending_once(
    paths: RuntimePaths,
    *,
    project_root: str | os.PathLike[str],
    channel_id: str,
    expected_session_id: str | None = None,
    expected_generation: int | None = None,
    resolve_binary: Callable[[str], str | None] = resolve_codex_binary,
    version_probe: Callable[[str], str | None] = probe_codex_version,
    runner: Callable[..., Any] = subprocess.run,
    now: float | None = None,
    timeout: float = 10.0,
    process_alive: Callable[[int], bool] | None = None,
) -> dict[str, Any] | None:
    """Attempt at most one eligible Codex queue wake without a shell."""

    timestamp = _timestamp(now)
    if not AppLease.is_live(
        paths.app_lease_path,
        now=timestamp,
        process_alive=process_alive,
    ):
        return None
    registry = BindingRegistry(paths.bindings_path)
    binding = registry.get(project_root, channel_id, "codex")
    if binding is None:
        return None
    if expected_session_id is not None and binding["session_id"] != expected_session_id:
        return None
    if expected_generation is not None and binding["generation"] != expected_generation:
        return None
    outbox = WakeOutbox(paths.wake_outbox_path, default_project_root=project_root)
    wake = outbox.get_wake(
        channel_id,
        "codex",
        binding["generation"],
        project_root=project_root,
    )
    if wake is None:
        return None

    # A takeover between wake selection and execution must not queue the old session.
    current = registry.get(project_root, channel_id, "codex")
    if (
        current is None
        or current["session_id"] != binding["session_id"]
        or current["generation"] != binding["generation"]
    ):
        return None
    dispatch = outbox.begin_dispatch(
        channel_id,
        "codex",
        binding["generation"],
        project_root=project_root,
        wake_id=wake["wake_id"],
        now=timestamp,
    )
    if dispatch is None:
        return None
    wake = dispatch
    current = registry.get(project_root, channel_id, "codex")
    if (
        current is None
        or current["session_id"] != binding["session_id"]
        or current["generation"] != binding["generation"]
    ):
        outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error="binding changed before codex queue dispatch",
            now=timestamp,
        )
        return None
    binary = resolve_binary("codex")
    if not binary:
        error = "codex executable was not found"
        registry.update_adapter_receipt(
            project_root,
            channel_id,
            "codex",
            expected_session_id=binding["session_id"],
            expected_generation=binding["generation"],
            adapter_receipt=_codex_receipt(
                binding, checked_at=timestamp, healthy=False, error=error
            ),
            now=timestamp,
        )
        marked = outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error=error,
            now=timestamp,
        )
        return {"state": "failed", "wake_id": wake["wake_id"]} if marked else None
    try:
        version = version_probe(binary)
    except Exception:
        version = None
    if not isinstance(version, str) or not version.strip():
        error = "codex version probe failed"
        registry.update_adapter_receipt(
            project_root,
            channel_id,
            "codex",
            expected_session_id=binding["session_id"],
            expected_generation=binding["generation"],
            adapter_receipt=_codex_receipt(
                binding,
                checked_at=timestamp,
                healthy=False,
                binary=binary,
                error=error,
                verified=False,
            ),
            now=timestamp,
        )
        marked = outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error=error,
            now=timestamp,
        )
        return {"state": "failed", "wake_id": wake["wake_id"]} if marked else None
    version = version.strip()
    timestamp = _timestamp(now)
    token = (
        f"[TRAODOI_WAKE] wake_id={wake['wake_id']}; "
        f"run standalone traodoi join --wake-id {wake['wake_id']}"
    )
    argv = [
        binary,
        "queue",
        "--thread",
        binding["session_id"],
        "--message",
        token,
    ]
    outcome, completed = _invoke_codex_queue_guarded(
        registry,
        paths,
        project_root,
        channel_id,
        binding,
        argv,
        runner=runner,
        timeout=timeout,
        now=timestamp,
        process_alive=process_alive,
    )
    if outcome in {"lease_ended", "binding_changed"}:
        error = (
            "app lease ended before codex queue dispatch"
            if outcome == "lease_ended"
            else "binding changed before codex queue dispatch"
        )
        outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error=error,
            now=timestamp,
        )
        return None
    if outcome == "timeout":
        error = "codex queue outcome is ambiguous after timeout"
        registry.update_adapter_receipt(
            project_root,
            channel_id,
            "codex",
            expected_session_id=binding["session_id"],
            expected_generation=binding["generation"],
            adapter_receipt=_codex_receipt(
                binding,
                checked_at=timestamp,
                healthy=False,
                binary=binary,
                error=error,
                version=version,
            ),
            now=timestamp,
        )
        marked = outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error=error,
            ambiguous=True,
            now=timestamp,
        )
        return {"state": "ambiguous", "wake_id": wake["wake_id"]} if marked else None
    if outcome == "unknown":
        error = "codex queue outcome is ambiguous after runner failure"
        registry.update_adapter_receipt(
            project_root,
            channel_id,
            "codex",
            expected_session_id=binding["session_id"],
            expected_generation=binding["generation"],
            adapter_receipt=_codex_receipt(
                binding,
                checked_at=timestamp,
                healthy=False,
                binary=binary,
                error=error,
                version=version,
            ),
            now=timestamp,
        )
        marked = outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error=error,
            ambiguous=True,
            now=timestamp,
        )
        return {"state": "ambiguous", "wake_id": wake["wake_id"]} if marked else None

    if outcome == "oserror" or completed.returncode != 0:
        error = (
            "codex queue could not be started"
            if outcome == "oserror"
            else f"codex queue exited {completed.returncode}"
        )
        registry.update_adapter_receipt(
            project_root,
            channel_id,
            "codex",
            expected_session_id=binding["session_id"],
            expected_generation=binding["generation"],
            adapter_receipt=_codex_receipt(
                binding,
                checked_at=timestamp,
                healthy=False,
                binary=binary,
                error=error,
                version=version,
            ),
            now=timestamp,
        )
        marked = outbox.mark_failed(
            channel_id,
            "codex",
            binding["generation"],
            project_root=project_root,
            wake_id=wake["wake_id"],
            dispatch_id=wake["dispatch_id"],
            error=error,
            now=timestamp,
        )
        return {"state": "failed", "wake_id": wake["wake_id"]} if marked else None

    marked = outbox.mark_dispatched(
        channel_id,
        "codex",
        binding["generation"],
        project_root=project_root,
        wake_id=wake["wake_id"],
        dispatch_id=wake["dispatch_id"],
        now=timestamp,
    )
    if not marked:
        return None
    registry.update_adapter_receipt(
        project_root,
        channel_id,
        "codex",
        expected_session_id=binding["session_id"],
        expected_generation=binding["generation"],
        adapter_receipt=_codex_receipt(
            binding,
            checked_at=timestamp,
            healthy=True,
            binary=binary,
            version=version,
        ),
        now=timestamp,
    )
    return {"state": "dispatched", "wake_id": wake["wake_id"]}


def queue_recipient_wakes(
    paths: RuntimePaths,
    *,
    project_root: str | os.PathLike[str],
    channel_id: str,
    sender: str,
    upto_event: int,
    expected_generations: Mapping[str, int] | None = None,
    now: float | None = None,
    process_alive: Callable[[int], bool] | None = None,
) -> list[dict[str, Any]]:
    """Claim one coalesced wake for each currently valid recipient."""

    if sender not in {"user", "claude", "codex"}:
        raise ValueError("sender must be 'user', 'claude' or 'codex'")
    if expected_generations is not None and not isinstance(expected_generations, Mapping):
        raise ValueError("expected_generations must be a mapping")
    if not AppLease.is_live(
        paths.app_lease_path,
        now=now,
        process_alive=process_alive,
    ):
        return []

    registry = BindingRegistry(paths.bindings_path)
    outbox = WakeOutbox(paths.wake_outbox_path, default_project_root=project_root)
    claims = []
    for agent in ("claude", "codex"):
        if agent == sender:
            continue
        binding = registry.get(project_root, channel_id, agent)
        if binding is None:
            continue
        if (
            expected_generations is not None
            and agent in expected_generations
            and expected_generations[agent] != binding["generation"]
        ):
            continue
        try:
            claim = outbox.claim_wake(
                channel_id,
                agent,
                binding["generation"],
                project_root=project_root,
                upto_event=upto_event,
                now=now,
            )
        except StaleWakeGenerationError:
            continue
        # A takeover can race the outbox claim. Remove the now-stale generation
        # instead of dispatching it to the previous endpoint.
        current = registry.get(project_root, channel_id, agent)
        if current is None or current["generation"] != binding["generation"]:
            outbox.clear_wake(
                channel_id,
                agent,
                binding["generation"],
                project_root=project_root,
                wake_id=claim["wake_id"],
            )
            continue
        claims.append(claim)
    return claims


def _unread_opponent_upto(
    paths: RuntimePaths,
    agent: str,
    project_root: str | os.PathLike[str],
    channel_id: str,
    *,
    on_degraded: Callable[[Exception], None] | None = None,
) -> int:
    """Snapshot the highest unread opponent event without advancing a cursor."""
    canonical_project = _canonical_project_root(project_root)
    scope = (canonical_project, channel_id)
    legacy = _load_legacy_context(paths)
    legacy_scope = (
        None if legacy is None else (legacy.project_root, legacy.channel_id)
    )
    threads_path = paths.bus_path / "threads"
    thread_paths = (
        {}
        if not threads_path.is_dir()
        else {
            path.name[:-6]: path for path in sorted(threads_path.glob("*.jsonl"))
        }
    )
    cursor_path = delivery_cursor_path(paths, project_root, channel_id, agent)
    with _exclusive_file_lock(cursor_path):
        cursor = _load_cursor_state(cursor_path)
        with _exclusive_file_lock(paths.event_sequence_path):
            upto = 0
            for thread_id, thread_path in sorted(thread_paths.items()):
                try:
                    events = tuple(read_jsonl_strict(thread_path))
                    if _event_delivery_scope(
                        events,
                        thread_id=thread_id,
                        legacy_scope=legacy_scope,
                    ) != scope:
                        continue
                    messages = _validated_delivery_messages(
                        events, thread_id=thread_id
                    )
                except (DegradedStateError, OSError) as exc:
                    if on_degraded is not None:
                        try:
                            on_degraded(exc)
                        except Exception:
                            pass
                    continue
                seen = cursor.get(thread_id, 0)
                for message_index, message in enumerate(messages, start=1):
                    event_seq = message.get("event_seq")
                    if (
                        message_index > seen
                        and message.get("from") != agent
                        and isinstance(event_seq, int)
                        and not isinstance(event_seq, bool)
                    ):
                        upto = max(upto, event_seq)
            return upto


def reconcile_recipient_wakes(
    paths: RuntimePaths,
    *,
    project_root: str | os.PathLike[str],
    channel_id: str,
    agents: tuple[str, ...] = ("claude", "codex"),
    now: float | None = None,
    process_alive: Callable[[int], bool] | None = None,
    on_degraded: Callable[[Exception], None] | None = None,
) -> list[dict[str, Any]]:
    """Rebuild coalesced wakes from durable unread events while the app is live."""

    if any(agent not in {"claude", "codex"} for agent in agents):
        raise ValueError("agents must contain only 'claude' or 'codex'")
    if not AppLease.is_live(
        paths.app_lease_path, now=now, process_alive=process_alive
    ):
        return []
    registry = BindingRegistry(paths.bindings_path)
    outbox = WakeOutbox(paths.wake_outbox_path, default_project_root=project_root)
    claims = []
    for agent in agents:
        binding = registry.get(project_root, channel_id, agent)
        if binding is None:
            continue
        upto = _unread_opponent_upto(
            paths,
            agent,
            project_root,
            channel_id,
            on_degraded=on_degraded,
        )
        if not upto:
            continue
        try:
            claim = outbox.claim_wake(
                channel_id,
                agent,
                binding["generation"],
                project_root=project_root,
                upto_event=upto,
                now=now,
            )
        except StaleWakeGenerationError:
            continue
        current = registry.get(project_root, channel_id, agent)
        if (
            current is None
            or current["session_id"] != binding["session_id"]
            or current["generation"] != binding["generation"]
        ):
            outbox.clear_wake(
                channel_id,
                agent,
                binding["generation"],
                project_root=project_root,
                wake_id=claim["wake_id"],
            )
            continue
        claims.append(claim)
    return claims


def reconcile_all_recipient_wakes(
    paths: RuntimePaths,
    *,
    now: float | None = None,
    process_alive: Callable[[int], bool] | None = None,
    on_degraded: Callable[[Exception], None] | None = None,
) -> list[dict[str, Any]]:
    """Reconcile each enabled project/channel exactly once while app is live."""

    if not AppLease.is_live(
        paths.app_lease_path, now=now, process_alive=process_alive
    ):
        return []
    try:
        saved = resolve_app_context(paths)
    except (InvalidStateError, OSError) as exc:
        # Fully scoped bindings/events remain recoverable even when the mutable
        # GUI selection is corrupt. Legacy evidence still requires its already
        # pinned marker or a later valid migration context.
        saved = None
        if on_degraded is not None:
            try:
                on_degraded(exc)
            except Exception:
                pass
    if saved is not None:
        ensure_legacy_context(paths, saved.project_root, saved.channel_id)
    grouped: dict[tuple[str, str], set[str]] = {}
    for binding in BindingRegistry(paths.bindings_path).enabled_bindings():
        grouped.setdefault(
            (binding["project_root"], binding["channel_id"]), set()
        ).add(binding["agent"])
    claims = []
    for (project_root, channel_id), agents in sorted(grouped.items()):
        try:
            claims.extend(reconcile_recipient_wakes(
                paths,
                project_root=project_root,
                channel_id=channel_id,
                agents=tuple(sorted(agents)),
                now=now,
                process_alive=process_alive,
                on_degraded=on_degraded,
            ))
        except (DegradedStateError, InvalidStateError, OSError) as exc:
            if on_degraded is not None:
                try:
                    on_degraded(exc)
                except Exception:
                    pass
    return claims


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
