"""Windows byte I/O for an injected ledger service; no license or identity policy.

Import and construction perform no I/O. ``production_factory()`` explicitly
resolves CommonApplicationData; ``fixture_factory(root)`` accepts only an
isolated C:\\ProgramData\\TraoDoi-Acceptance-<32 lowercase hex> leaf and derives
its dedicated HKCU key. Neither factory creates storage.

Hold ``transaction_lock()`` around every shared/mirror read, write and flush.
Reads return bytes (including empty bytes) or None for missing only. Writes
return exact readback bytes. StorageWriteError means failure before commit;
CommitUncertainError(store, stage) requires caller reconciliation, never retry
or rollback here. A successful write/readback is not a cross-store transaction
or a guarantee against sudden power loss. Mirror flushing is explicit.

``protect/unprotect`` use machine DPAPI, ``awake_ms`` excludes suspend time,
and ``startup_identity`` caches independent raw identity observations/errors.
No identity fallback, schema, lifetime tracking, HOME or display-name inputs.
The injected backend implements the same I/O primitives as NativeWindowsBackend.
"""
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import errno
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid


SHARED_RELATIVE = r"NDT\TraoDoi\usage-state.bin"
MIRROR_KEY = r"Software\NDT\TraoDoi"
MIRROR_VALUE = "UsageState"
MAX_BLOB_BYTES = 1024 * 1024
_REG_BINARY = 3
_FIXTURE_PARENT = PureWindowsPath("C:/ProgramData")


class WindowsAdapterError(RuntimeError):
    """A Windows boundary failed; callers must not treat this as missing state."""


class PathRejectedError(WindowsAdapterError, ValueError):
    pass


class PayloadError(WindowsAdapterError, ValueError):
    pass


class TransactionError(WindowsAdapterError):
    pass


class LockTimeoutError(TransactionError):
    pass


class StorageReadError(WindowsAdapterError):
    pass


class RegistryTypeError(StorageReadError):
    pass


class StorageWriteError(WindowsAdapterError):
    """The backend knows the destination commit was not attempted."""


class CommitUncertainError(WindowsAdapterError):
    def __init__(self, store, stage):
        self.store, self.stage = store, stage
        super().__init__(f"{store} commit outcome uncertain during {stage}")


class CryptoError(WindowsAdapterError):
    pass


class ClockError(WindowsAdapterError):
    pass


class IdentityReadError(WindowsAdapterError):
    pass


def _canonical_path(value):
    if not isinstance(value, (str, PureWindowsPath, Path)):
        raise PathRejectedError("A canonical absolute Windows path is required")
    raw = str(value).replace("/", "\\")
    path = PureWindowsPath(raw)
    if (not path.is_absolute() or not re.fullmatch(r"[A-Za-z]:", path.drive)
            or str(path) != raw or len(raw) > 240
            or any(part in (".", "..") or part.endswith((".", " "))
                   or re.search(r'[<>:"|?*\x00-\x1f]', part)
                   for part in path.parts[1:])):
        raise PathRejectedError("Reject relative, redirected, noncanonical or alternate-stream path")
    return path


@dataclass(frozen=True)
class StoragePaths:
    """Validated technical paths; obtain through an explicit factory."""
    root: PureWindowsPath
    mirror_key: str
    fixture: bool

    def __post_init__(self):
        root = _canonical_path(self.root)
        if type(self.fixture) is not bool:
            raise PathRejectedError("Invalid path scope")
        if self.fixture:
            if (root.parent != _FIXTURE_PARENT
                    or not re.fullmatch(r"TraoDoi-Acceptance-[0-9a-f]{32}", root.name)
                    or self.mirror_key != "Software\\NDT\\" + root.name):
                raise PathRejectedError("Use the dedicated acceptance leaf and matching registry key")
        elif root.parts[-2:] != ("NDT", "TraoDoi") or self.mirror_key != MIRROR_KEY:
            raise PathRejectedError("Invalid fixed production paths")
        object.__setattr__(self, "root", root)

    @property
    def shared(self):
        return self.root / "usage-state.bin"

    @property
    def lock(self):
        return self.root / "usage-state.lock"


@dataclass(frozen=True)
class IdentityObservation:
    value: str | None
    error: IdentityReadError | None


@dataclass(frozen=True)
class StartupIdentity:
    smbios_uuid: IdentityObservation
    machine_guid: IdentityObservation


def _bytes(value, *, nonempty=False):
    if type(value) is not bytes or len(value) > MAX_BLOB_BYTES or (nonempty and not value):
        raise PayloadError("Expected bounded bytes" + (" with nonempty content" if nonempty else ""))
    return value


def fixture_factory(root, *, backend=None):
    """Pure path validation; this never resolves or opens the product stores."""
    root = _canonical_path(root)
    return WindowsIOAdapter(StoragePaths(root, "Software\\NDT\\" + root.name, True), backend=backend)


def production_factory():
    """Explicit OS path resolution only; do not invoke for fixture tests."""
    backend = NativeWindowsBackend()
    common = _canonical_path(backend.common_application_data())
    return WindowsIOAdapter(StoragePaths(common / "NDT" / "TraoDoi", MIRROR_KEY, False), backend=backend)


class WindowsIOAdapter:
    def __init__(self, paths, *, backend=None):
        if type(paths) is not StoragePaths:
            raise PathRejectedError("Validated StoragePaths required")
        self.paths = paths
        self._backend = NativeWindowsBackend() if backend is None else backend
        self._transaction = threading.local()
        self._identity_guard = threading.Lock()
        self._identity = None

    @contextmanager
    def transaction_lock(self, *, timeout=5.0):
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("Transaction timeout must be finite, positive and at most 30 seconds")
        if getattr(self._transaction, "active", False):
            raise TransactionError("Nested transactions are unsupported")
        with self._backend.transaction_lock(self.paths, timeout):
            self._transaction.active = True
            try:
                yield self
            finally:
                self._transaction.active = False

    def _require_transaction(self):
        if not getattr(self._transaction, "active", False):
            raise TransactionError("Storage I/O requires transaction_lock on the calling thread")

    def read_shared(self):
        self._require_transaction()
        try:
            data = self._backend.read_shared(self.paths, MAX_BLOB_BYTES)
        except OSError as exc:
            raise StorageReadError("Shared state read failed") from exc
        return None if data is None else _bytes(data)

    def read_mirror(self):
        self._require_transaction()
        try:
            result = self._backend.read_mirror(self.paths, MAX_BLOB_BYTES)
        except OSError as exc:
            raise StorageReadError("Mirror state read failed") from exc
        if result is None:
            return None
        if type(result) is not tuple or len(result) != 2 or type(result[1]) is not int or result[1] != _REG_BINARY:
            raise RegistryTypeError("UsageState must be REG_BINARY")
        return _bytes(result[0])

    def _write(self, store, data):
        self._require_transaction()
        _bytes(data)
        operation = self._backend.write_shared_atomic if store == "shared" else self._backend.write_mirror
        try:
            operation(self.paths, data)
        except (StorageWriteError, CommitUncertainError):
            raise
        except (OSError, WindowsAdapterError) as exc:
            raise CommitUncertainError(store, "write") from exc
        try:
            actual = self.read_shared() if store == "shared" else self.read_mirror()
            if actual != data:
                raise StorageReadError("Commit readback differs from the intended bytes")
        except WindowsAdapterError as exc:
            raise CommitUncertainError(store, "readback") from exc
        return actual

    def write_shared_atomic(self, data):
        return self._write("shared", data)

    def write_mirror(self, data, *, flush=False):
        if type(flush) is not bool:
            raise TypeError("flush must be a bool")
        actual = self._write("mirror", data)
        if flush:
            self.flush_mirror()
        return actual

    def flush_mirror(self):
        self._require_transaction()
        try:
            self._backend.flush_mirror(self.paths)
        except (OSError, WindowsAdapterError) as exc:
            raise CommitUncertainError("mirror", "flush") from exc

    def _crypto(self, operation, data):
        _bytes(data, nonempty=True)
        try:
            return _bytes(operation(data), nonempty=True)
        except OSError as exc:
            raise CryptoError("Machine DPAPI operation failed") from exc

    def protect(self, data):
        return self._crypto(self._backend.protect, data)

    def unprotect(self, data):
        return self._crypto(self._backend.unprotect, data)

    def awake_ms(self):
        try:
            value = self._backend.awake_ms()
        except OSError as exc:
            raise ClockError("Unbiased interrupt time unavailable") from exc
        if type(value) is not int or value < 0:
            raise ClockError("Unbiased interrupt time returned an invalid value")
        return value

    def startup_identity(self):
        """Cache raw sources once; missing and failed observations remain distinct."""
        with self._identity_guard:
            if self._identity is None:
                def observe(operation):
                    try:
                        value = operation()
                        if value is not None and (type(value) is not str or len(value) > 256 or "\x00" in value):
                            raise IdentityReadError("Invalid identity source value")
                        return IdentityObservation(value, None)
                    except (OSError, subprocess.SubprocessError, WindowsAdapterError) as exc:
                        error = IdentityReadError("Startup identity source read failed")
                        error.__cause__ = exc
                        return IdentityObservation(None, error)
                self._identity = StartupIdentity(observe(self._backend.smbios_uuid),
                                                 observe(self._backend.machine_guid_value))
            return self._identity


def _dll(name):
    if os.name != "nt":
        raise OSError("Windows APIs are required")
    return ctypes.WinDLL(name, use_last_error=True)


def _bind(dll, name, arguments, result):
    function = getattr(dll, name)
    function.argtypes, function.restype = arguments, result
    return function


def _winerror():
    return ctypes.WinError(ctypes.get_last_error())


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]


class NativeWindowsBackend:
    """Lazy OS bindings. Methods receive fixed validated paths, never HOME."""

    def common_application_data(self):
        shell, ole = _dll("shell32"), _dll("ole32")
        query = _bind(shell, "SHGetKnownFolderPath",
                      [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long)
        free = _bind(ole, "CoTaskMemFree", [ctypes.c_void_p], None)
        folder_id = ctypes.create_string_buffer(uuid.UUID("62ab5d82-fdc1-4dc3-a9dd-070d1d495d97").bytes_le)
        result = ctypes.c_void_p()
        try:
            status = query(folder_id, 0, None, ctypes.byref(result))
            if status != 0 or not result.value:
                raise OSError("CommonApplicationData resolution failed")
            return ctypes.wstring_at(result)
        finally:
            if result.value:
                free(result)

    @staticmethod
    def _check_handle_path(handle, expected):
        kernel = _dll("kernel32")
        query = _bind(kernel, "GetFinalPathNameByHandleW",
                      [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD], wintypes.DWORD)
        buffer = ctypes.create_unicode_buffer(32768)
        length = query(handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise _winerror()
        actual = buffer.value.removeprefix("\\\\?\\")
        if PureWindowsPath(actual) != PureWindowsPath(expected):
            raise PathRejectedError("Opened object does not match the fixed path")

    @contextmanager
    def _pin_directory(self, path):
        kernel = _dll("kernel32")
        create = _bind(kernel, "CreateFileW",
                       [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE], wintypes.HANDLE)
        close = _bind(kernel, "CloseHandle", [wintypes.HANDLE], wintypes.BOOL)
        # No DELETE sharing: the validated directory cannot be renamed during I/O.
        handle = create(str(path), 0x80, 3, None, 3, 0x02200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise _winerror()
        try:
            info = Path(path).lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & 0x400:
                raise PathRejectedError("Directory is a reparse point or not a directory")
            self._check_handle_path(handle, path)
            yield
        finally:
            if not close(handle):
                raise TransactionError("Directory handle close failed")

    @staticmethod
    def _create_leaf(path):
        kernel, advapi = _dll("kernel32"), _dll("advapi32")
        convert = _bind(advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                        [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p], wintypes.BOOL)
        create = _bind(kernel, "CreateDirectoryW", [wintypes.LPCWSTR, ctypes.POINTER(_SecurityAttributes)], wintypes.BOOL)
        free = _bind(kernel, "LocalFree", [ctypes.c_void_p], ctypes.c_void_p)
        descriptor = ctypes.c_void_p()
        # Only the new leaf receives this inheritable Users Modify ACE. Inherited
        # parent ACEs remain; no protected DACL, owner change or parent ACL update.
        if not convert("D:(A;OICI;0x1301bf;;;BU)", 1, ctypes.byref(descriptor), None):
            raise _winerror()
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            if not create(str(path), ctypes.byref(attributes)):
                error = ctypes.get_last_error()
                if error != 183:  # Existing leaf: inspect it, never repair its ACL.
                    raise ctypes.WinError(error)
        finally:
            free(descriptor)

    @staticmethod
    def _check_file(stream, path):
        import msvcrt
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_file_attributes & 0x400:
            raise PathRejectedError("State/lock must be an ordinary file with exactly one link")
        NativeWindowsBackend._check_handle_path(msvcrt.get_osfhandle(stream.fileno()), path)
        return info

    @contextmanager
    def transaction_lock(self, paths, timeout):
        import msvcrt
        entered = False
        try:
            with ExitStack() as stack:
                root = Path(paths.root)
                # Pin all ancestors before creating/opening descendants. Only a
                # missing technical NDT parent can be created with inherited ACLs.
                for directory in reversed(root.parents):
                    if not paths.fixture and directory == root.parent:
                        try:
                            directory.mkdir()
                        except FileExistsError:
                            pass
                    stack.enter_context(self._pin_directory(directory))
                self._create_leaf(root)
                stack.enter_context(self._pin_directory(root))
                # Reject an existing redirect before a create-capable open could
                # create its dangling target. Validate the opened handle again.
                try:
                    entry = Path(paths.lock).lstat()
                except FileNotFoundError:
                    entry = None
                if entry is not None and (not stat.S_ISREG(entry.st_mode)
                                           or entry.st_nlink != 1 or entry.st_file_attributes & 0x400):
                    raise PathRejectedError("Existing lock is redirected or has multiple links")
                stream = stack.enter_context(open(paths.lock, "a+b"))
                self._check_file(stream, paths.lock)
                deadline = time.monotonic() + timeout
                while True:
                    stream.seek(0)
                    try:
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise LockTimeoutError("Shared transaction lock is busy") from exc
                        time.sleep(min(0.025, remaining))
                entered = True
                try:
                    yield
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError as exc:
            if entered:
                raise  # Preserve caller failures; never reclassify as acquisition.
            raise TransactionError("Cannot open the fixed transaction store") from exc

    def read_shared(self, paths, limit):
        try:
            stream = open(paths.shared, "rb")
        except FileNotFoundError:
            # ENOENT can describe a dangling reparse target, not a missing state
            # entry. Only a second missing observation of the entry permits None.
            try:
                Path(paths.shared).lstat()
            except FileNotFoundError:
                return None
            raise PathRejectedError("Shared path exists but cannot be opened as the fixed state file")
        with stream:
            info = self._check_file(stream, paths.shared)
            if info.st_size > limit:
                raise PayloadError("Shared blob exceeds size limit")
            data = stream.read(limit + 1)
            if len(data) > limit:
                raise PayloadError("Shared blob exceeds size limit")
            return data

    def write_shared_atomic(self, paths, data):
        temporary = None
        attempting_replace = False
        try:
            # Validate an existing destination without following a hardlink or
            # reparse point. The transaction lock serializes cooperative writers.
            self.read_shared(paths, MAX_BLOB_BYTES)
            with tempfile.NamedTemporaryFile(dir=str(paths.root), prefix="usage-state-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                self._check_file(stream, temporary)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            attempting_replace = True
            os.replace(temporary, paths.shared)
        except (OSError, WindowsAdapterError) as exc:
            if attempting_replace:
                raise CommitUncertainError("shared", "write") from exc
            raise StorageWriteError("Shared write failed before replace") from exc
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as exc:
                    raise CommitUncertainError("shared", "write") from exc

    def read_mirror(self, paths, limit):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, paths.mirror_key, 0, winreg.KEY_QUERY_VALUE) as key:
                result = winreg.QueryValueEx(key, MIRROR_VALUE)
        except FileNotFoundError:
            return None
        if result[1] == winreg.REG_BINARY and len(result[0]) > limit:
            raise PayloadError("Registry blob exceeds size limit")
        return result

    def write_mirror(self, paths, data):
        import winreg
        try:
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, paths.mirror_key, 0, winreg.KEY_SET_VALUE)
        except OSError as exc:
            raise StorageWriteError("Cannot open the mirror for writing") from exc
        with key:
            winreg.SetValueEx(key, MIRROR_VALUE, 0, winreg.REG_BINARY, data)

    def flush_mirror(self, paths):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, paths.mirror_key, 0, winreg.KEY_QUERY_VALUE) as key:
            winreg.FlushKey(key)

    @staticmethod
    def _dpapi(data, encrypt):
        crypt, kernel = _dll("crypt32"), _dll("kernel32")
        operation = _bind(crypt, "CryptProtectData" if encrypt else "CryptUnprotectData",
                          [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)], wintypes.BOOL)
        free = _bind(kernel, "LocalFree", [ctypes.c_void_p], ctypes.c_void_p)
        buffer = ctypes.create_string_buffer(data)
        incoming = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
        outgoing = _Blob()
        try:
            # UI_FORBIDDEN always; LOCAL_MACHINE only on encryption.
            if not operation(ctypes.byref(incoming), None, None, None, None,
                             1 | (4 if encrypt else 0), ctypes.byref(outgoing)):
                raise _winerror()
            if outgoing.size > MAX_BLOB_BYTES:
                raise PayloadError("DPAPI output exceeds size limit")
            return ctypes.string_at(outgoing.data, outgoing.size)
        finally:
            if outgoing.data:
                free(outgoing.data)

    def protect(self, data):
        return self._dpapi(data, True)

    def unprotect(self, data):
        return self._dpapi(data, False)

    def awake_ms(self):
        query = _bind(_dll("kernel32"), "QueryUnbiasedInterruptTime",
                      [ctypes.POINTER(ctypes.c_ulonglong)], wintypes.BOOL)
        value = ctypes.c_ulonglong()
        if not query(ctypes.byref(value)):
            raise _winerror()
        return value.value // 10_000

    @staticmethod
    def _system_directory():
        query = _bind(_dll("kernel32"), "GetSystemDirectoryW", [wintypes.LPWSTR, wintypes.UINT], wintypes.UINT)
        buffer = ctypes.create_unicode_buffer(32768)
        length = query(buffer, len(buffer))
        if not length or length >= len(buffer):
            raise _winerror()
        return Path(_canonical_path(buffer.value))

    def smbios_uuid(self):
        powershell = self._system_directory() / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        script = ("$ErrorActionPreference='Stop'; "
                  "$v=@(Get-CimInstance -ClassName Win32_ComputerSystemProduct -Property UUID); "
                  "if($v.Count -ne 1){exit 3}; "
                  "[Console]::Write(([pscustomobject]@{value=$v[0].UUID}|ConvertTo-Json -Compress))")
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, timeout=5, check=True,
                                creationflags=0x08000000)  # CREATE_NO_WINDOW
        if len(result.stdout) > 1024:
            raise IdentityReadError("SMBIOS UUID output exceeds limit")
        try:
            pairs = json.loads(result.stdout.decode("ascii"), object_pairs_hook=lambda value: value)
        except (UnicodeError, ValueError) as exc:
            raise IdentityReadError("Invalid SMBIOS UUID response") from exc
        if (type(pairs) is not list or len(pairs) != 1 or type(pairs[0]) is not tuple
                or pairs[0][0] != "value" or
                (pairs[0][1] is not None and (type(pairs[0][1]) is not str or len(pairs[0][1]) > 256))):
            raise IdentityReadError("Invalid SMBIOS UUID response shape")
        return pairs[0][1]

    def machine_guid_value(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Cryptography", 0,
                                winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY) as key:
                value, kind = winreg.QueryValueEx(key, "MachineGuid")
        except FileNotFoundError:
            return None
        if kind != winreg.REG_SZ:
            raise IdentityReadError("MachineGuid must be REG_SZ")
        return value
