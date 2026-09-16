"""Windows persistence primitives for the TraoDoi DEMO trial.

This module owns all trial-specific Windows API access.  Importing it does not
create state.  ``WindowsTrialIO()`` resolves fixed production locations;
tests may pass both ``root`` and ``registry_key`` to use isolated fixtures.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import os
import re
import tempfile
import time
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path


MAX_BLOB_BYTES = 1024 * 1024
PRODUCTION_REGISTRY_KEY = r"Software\NDT\TraoDoiDemo"
REGISTRY_VALUE = "TrialState"
STATE_FILE = "trial-state.bin"
TRANSACTION_FILE = "trial-transaction.lock"
_NONCE = re.compile(r"[0-9a-f]{32}\Z")
_PRODUCT_DIGEST_PREFIX = b"TraoDoiDemo\0"

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 1
_FILE_SHARE_WRITE = 2
_OPEN_ALWAYS = 4
_FILE_ATTRIBUTE_NORMAL = 0x80
_LOCKFILE_FAIL_IMMEDIATELY = 1
_LOCKFILE_EXCLUSIVE_LOCK = 2
_ERROR_FILE_NOT_FOUND = 2
_ERROR_PATH_NOT_FOUND = 3
_ERROR_LOCK_VIOLATION = 33
_ERROR_SHARING_VIOLATION = 32
_ERROR_IO_PENDING = 997
_CRYPTPROTECT_UI_FORBIDDEN = 1
_KF_FLAG_DEFAULT = 0


class TrialStorageError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _crypt32():
    return ctypes.WinDLL("crypt32", use_last_error=True)


def _ole32():
    return ctypes.WinDLL("ole32", use_last_error=True)


def _shell32():
    return ctypes.WinDLL("shell32", use_last_error=True)


def _known_local_app_data() -> Path:
    # FOLDERID_LocalAppData = f1b32785-6fba-4fcf-9d55-7b8e7f157091
    folder_id = (ctypes.c_byte * 16).from_buffer_copy(
        uuid.UUID("f1b32785-6fba-4fcf-9d55-7b8e7f157091").bytes_le
    )
    result = ctypes.c_wchar_p()
    shell = _shell32()
    shell.SHGetKnownFolderPath.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)
    ]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    status = shell.SHGetKnownFolderPath(
        ctypes.byref(folder_id), _KF_FLAG_DEFAULT, None, ctypes.byref(result)
    )
    if status != 0:
        raise TrialStorageError("known_folder")
    try:
        return Path(result.value)
    finally:
        ole = _ole32()
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole.CoTaskMemFree(result)


def _is_reparse_point(path: Path) -> bool:
    kernel = _kernel32()
    kernel.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    kernel.GetFileAttributesW.restype = wintypes.DWORD
    attributes = kernel.GetFileAttributesW(str(path))
    if attributes == _INVALID_FILE_ATTRIBUTES:
        error = ctypes.get_last_error()
        if error in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
            return False
        raise ctypes.WinError(error)
    return bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _input_blob(data: bytes):
    buffer = (ctypes.c_byte * len(data)).from_buffer_copy(data)
    return buffer, _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))


def _crypt(data: bytes, *, protect: bool) -> bytes:
    _buffer, source = _input_blob(data)
    destination = _DATA_BLOB()
    crypt = _crypt32()
    function = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    function.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
    ]
    function.restype = wintypes.BOOL
    if not function(
        ctypes.byref(source), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(destination),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(destination.pbData, destination.cbData)
    finally:
        kernel = _kernel32()
        kernel.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel.LocalFree.restype = wintypes.HLOCAL
        kernel.LocalFree(destination.pbData)


def _crypt_protect(data: bytes) -> bytes:
    return _crypt(data, protect=True)


def _crypt_unprotect(data: bytes) -> bytes:
    return _crypt(data, protect=False)


def _query_unbiased_interrupt_time() -> int:
    value = ctypes.c_ulonglong()
    kernel = _kernel32()
    kernel.QueryUnbiasedInterruptTime.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
    kernel.QueryUnbiasedInterruptTime.restype = wintypes.BOOL
    if not kernel.QueryUnbiasedInterruptTime(ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return value.value


class _LockHandle:
    def __init__(self, raw_handle, path: Path):
        self._raw_handle = raw_handle
        self.path = path
        self._closed = False

    def close(self):
        if self._closed:
            return
        kernel = _kernel32()
        overlapped = _OVERLAPPED()
        kernel.UnlockFileEx.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(_OVERLAPPED),
        ]
        kernel.UnlockFileEx(self._raw_handle, 0, 1, 0, ctypes.byref(overlapped))
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(self._raw_handle)
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


class WindowsTrialIO:
    def __init__(self, *, root: Path | str | None = None, registry_key: str | None = None):
        if (root is None) != (registry_key is None):
            raise ValueError("root and registry_key must be supplied together")
        if root is None:
            root = _known_local_app_data() / "NDT" / "TraoDoiDemo"
            registry_key = PRODUCTION_REGISTRY_KEY
        self.root = Path(root).absolute()
        self.registry_key = registry_key
        self.state_path = self.root / STATE_FILE

    def _prepare_root(self):
        self._validate_owned_paths()
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self._validate_owned_paths()
        except TrialStorageError:
            raise
        except OSError as error:
            raise TrialStorageError("unsafe_path") from error

    def _validate_owned_paths(self):
        try:
            if _is_reparse_point(self.root.parent) or _is_reparse_point(self.root):
                raise TrialStorageError("unsafe_path")
        except TrialStorageError:
            raise
        except OSError as error:
            raise TrialStorageError("unsafe_path") from error

    def read_file(self) -> bytes | None:
        try:
            self._validate_owned_paths()
            if _is_reparse_point(self.state_path):
                raise TrialStorageError("unsafe_path")
            with self.state_path.open("rb") as stream:
                data = stream.read(MAX_BLOB_BYTES + 1)
        except TrialStorageError:
            raise
        except FileNotFoundError:
            return None
        except OSError as error:
            raise TrialStorageError("file_read") from error
        if len(data) > MAX_BLOB_BYTES:
            raise TrialStorageError("file_size")
        return data

    def write_file(self, blob: bytes) -> None:
        if not isinstance(blob, bytes) or len(blob) > MAX_BLOB_BYTES:
            raise TrialStorageError("file_size")
        self._prepare_root()
        temporary_path = None
        try:
            descriptor, name = tempfile.mkstemp(prefix="trial-state-", suffix=".tmp", dir=self.root)
            temporary_path = Path(name)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(blob)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_path, self.state_path)
            temporary_path = None
        except OSError as error:
            raise TrialStorageError("file_write") from error
        finally:
            if temporary_path is not None and temporary_path.parent == self.root:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def read_registry(self) -> bytes | None:
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.registry_key, 0, access) as key:
                value, value_type = winreg.QueryValueEx(key, REGISTRY_VALUE)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise TrialStorageError("registry_read") from error
        if value_type != winreg.REG_BINARY or not isinstance(value, bytes):
            raise TrialStorageError("registry_type")
        if len(value) > MAX_BLOB_BYTES:
            raise TrialStorageError("registry_size")
        return value

    def write_registry(self, blob: bytes) -> None:
        if not isinstance(blob, bytes) or len(blob) > MAX_BLOB_BYTES:
            raise TrialStorageError("registry_size")
        access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.registry_key, 0, access) as key:
                winreg.SetValueEx(key, REGISTRY_VALUE, 0, winreg.REG_BINARY, blob)
        except OSError as error:
            raise TrialStorageError("registry_write") from error

    def protect(self, data: bytes) -> bytes:
        try:
            return _crypt_protect(data)
        except OSError as error:
            raise TrialStorageError("dpapi_protect") from error

    def unprotect(self, data: bytes) -> bytes:
        try:
            return _crypt_unprotect(data)
        except OSError as error:
            raise TrialStorageError("dpapi_unprotect") from error

    def device_digest(self) -> str:
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                access,
            ) as key:
                machine_guid, value_type = winreg.QueryValueEx(key, "MachineGuid")
        except OSError as error:
            raise TrialStorageError("device_id") from error
        if value_type not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(machine_guid, str):
            raise TrialStorageError("device_id")
        normalized = machine_guid.strip().lower()
        if not normalized or len(normalized) > 256:
            raise TrialStorageError("device_id")
        return hashlib.sha256(_PRODUCT_DIGEST_PREFIX + normalized.encode("utf-8")).hexdigest()

    def awake_ms(self) -> int:
        try:
            return _query_unbiased_interrupt_time() // 10_000
        except OSError as error:
            raise TrialStorageError("clock") from error

    def _lock_path(self, name: str) -> Path:
        if name == TRANSACTION_FILE:
            return self.root / name
        if not _NONCE.fullmatch(name):
            raise TrialStorageError("invalid_nonce")
        return self.root / f"lease-{name}.lock"

    def _try_lock(self, path: Path):
        self._prepare_root()
        try:
            if _is_reparse_point(path):
                raise TrialStorageError("unsafe_path")
        except TrialStorageError:
            raise
        except OSError as error:
            raise TrialStorageError("unsafe_path") from error
        kernel = _kernel32()
        kernel.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel.CreateFileW.restype = wintypes.HANDLE
        handle = kernel.CreateFileW(
            str(path), _GENERIC_READ | _GENERIC_WRITE,
            _FILE_SHARE_READ | _FILE_SHARE_WRITE, None, _OPEN_ALWAYS,
            _FILE_ATTRIBUTE_NORMAL, None,
        )
        invalid_handle = ctypes.c_void_p(-1).value
        if handle == invalid_handle:
            return None, "unknown"
        overlapped = _OVERLAPPED()
        kernel.LockFileEx.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, ctypes.POINTER(_OVERLAPPED),
        ]
        kernel.LockFileEx.restype = wintypes.BOOL
        lock_flags = _LOCKFILE_EXCLUSIVE_LOCK | _LOCKFILE_FAIL_IMMEDIATELY
        if kernel.LockFileEx(handle, lock_flags, 0, 1, 0, ctypes.byref(overlapped)):
            return _LockHandle(handle, path), None
        error = ctypes.get_last_error()
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        kernel.CloseHandle(handle)
        if error in (_ERROR_LOCK_VIOLATION, _ERROR_SHARING_VIOLATION, _ERROR_IO_PENDING):
            return None, "contended"
        return None, "unknown"

    @contextlib.contextmanager
    def transaction(self, timeout_ms: int = 250):
        if timeout_ms < 0:
            raise ValueError("timeout_ms must be non-negative")
        deadline = time.monotonic() + timeout_ms / 1000
        path = self._lock_path(TRANSACTION_FILE)
        while True:
            handle, state = self._try_lock(path)
            if handle is not None:
                try:
                    yield handle
                finally:
                    handle.close()
                return
            if state != "contended":
                raise TrialStorageError("transaction_lock")
            if time.monotonic() >= deadline:
                raise TrialStorageError("transaction_busy")
            time.sleep(0.025)

    def acquire_lease(self, nonce: str):
        handle, state = self._try_lock(self._lock_path(nonce))
        if handle is not None:
            return handle
        if state == "contended":
            raise TrialStorageError("lease_busy")
        raise TrialStorageError("lease_lock")

    def observe_lease(self, nonce: str) -> str:
        handle, state = self._try_lock(self._lock_path(nonce))
        if handle is not None:
            handle.close()
            return "dead"
        if state == "contended":
            return "alive"
        return "unknown"
