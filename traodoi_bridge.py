from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl


_APPEND_LOCK_TIMEOUT_SECONDS = 5.0
_APPEND_LOCK_POLL_SECONDS = 0.01
_REPLACE_ATTEMPTS = 5
_REPLACE_BASE_DELAY_SECONDS = 0.01
_REPLACE_MAX_DELAY_SECONDS = 0.08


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
def _append_lock(log_path: Path):
    # Keep one stable anchor: unlinking it could split waiters across file identities.
    # The OS releases the advisory lock when this handle closes or a process exits.
    lock_path = log_path.with_name(f".{log_path.name}.lock")
    with lock_path.open("a+b", buffering=0) as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            os.fsync(handle.fileno())

        deadline = time.monotonic() + _APPEND_LOCK_TIMEOUT_SECONDS
        while True:
            try:
                _try_lock(handle)
                break
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"Timed out waiting for append lock {lock_path}"
                    ) from exc
                time.sleep(min(_APPEND_LOCK_POLL_SECONDS, remaining))

        try:
            yield
        finally:
            try:
                _unlock(handle)
            except OSError:
                # Closing the handle releases a stale OS lock after any failure.
                pass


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
