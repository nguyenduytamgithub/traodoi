"""Windows lifetime mutexes for the actual GUI/participant thread.

Factories and constructors perform no I/O. Production uses a fixed Global
namespace; tests must use fixture_factory with a fresh random fixture ID.
The meter must serialize ALL observations under its common ledger lock, because
an observer briefly owns an abandoned/unowned mutex before releasing it.

Local leases track the actual Thread object, not a reusable numeric thread ID.
Self-observation never waits recursively. No TTL, process query, CLI, file,
registry, privilege, power operation, or probe import is used here.

Native contracts already exercised by the independent acceptance probe:
https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-createmutexexw
https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject
https://learn.microsoft.com/en-us/windows/win32/termserv/kernel-object-namespaces
"""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
import re
import threading
import uuid


_PRODUCT_PREFIX = 'Global\\TraoDoi-Usage-'
_FIXTURE_PREFIX = 'Global\\TraoDoi-Acceptance-Usage-'
_NONCE = re.compile(r'[0-9a-f]{32}\Z')
ACCESS = 0x00100001  # SYNCHRONIZE | MUTEX_MODIFY_STATE.
# Restricted to this newly created kernel object: System and Builtin Users.
# The creator is the object owner and already has the required BU access.
SDDL = 'D:P(A;;GA;;;SY)(A;;0x00100001;;;BU)'
_guard = threading.RLock()
_leases = {}
_issued, _retired, _unsafe = set(), set(), set()


class LifetimeError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _valid_nonce(value):
    return type(value) is str and _NONCE.fullmatch(value) is not None


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [('length', wintypes.DWORD), ('descriptor', ctypes.c_void_p),
                ('inherit', wintypes.BOOL)]


class _Api:
    def __init__(self):
        if os.name != 'nt':
            raise OSError('Windows required')
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.security = ctypes.WinDLL('advapi32', use_last_error=True)
        k, a = self.kernel, self.security
        k.CreateMutexExW.argtypes = [ctypes.POINTER(_SecurityAttributes), wintypes.LPCWSTR,
                                    wintypes.DWORD, wintypes.DWORD]
        k.CreateMutexExW.restype = wintypes.HANDLE
        k.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k.OpenMutexW.restype = wintypes.HANDLE
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.WaitForSingleObject.restype = wintypes.DWORD
        k.ReleaseMutex.argtypes = [wintypes.HANDLE]
        k.ReleaseMutex.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.LocalFree.argtypes = [ctypes.c_void_p]
        k.LocalFree.restype = ctypes.c_void_p
        a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.DWORD)]
        a.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL


@lru_cache(maxsize=1)
def _api():
    return _Api()


class NativeMutexBackend:
    """Only the proven mutex APIs; all native binding is lazy."""
    def create(self, name):
        api = _api()
        descriptor, handle = ctypes.c_void_p(), None
        if not api.security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                SDDL, 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            ctypes.set_last_error(0)
            handle = api.kernel.CreateMutexExW(ctypes.byref(attributes), name, 1, ACCESS)
            error = ctypes.get_last_error()
            if not handle:
                raise ctypes.WinError(error)
            if error == 183:
                raise LifetimeError('nonce_collision')  # Initial ownership was NOT granted.
            result, handle = handle, None
            return result
        finally:
            if handle:
                api.kernel.CloseHandle(handle)
            api.kernel.LocalFree(descriptor)

    def open(self, name):
        handle = _api().kernel.OpenMutexW(ACCESS, False, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def wait_zero(self, handle):
        return _api().kernel.WaitForSingleObject(handle, 0)

    def release(self, handle):
        return bool(_api().kernel.ReleaseMutex(handle))

    def close(self, handle):
        return bool(_api().kernel.CloseHandle(handle))


class LifetimeLease:
    def __init__(self, nonce, name, handle, backend, owner_thread):
        self._nonce = nonce
        self._name, self._handle, self._backend = name, handle, backend
        self._thread = owner_thread
        self._owned, self._uncertain = True, False

    @property
    def nonce(self):
        return self._nonce

    def is_owned(self):
        with _guard:
            return (self._handle is not None and self._owned and not self._uncertain
                    and self._thread is threading.current_thread() and self._thread.is_alive())

    def _close_locked(self):
        if self._handle is None:
            return
        thread_alive = self._thread.is_alive()
        if thread_alive and self._thread is not threading.current_thread():
            raise LifetimeError('wrong_owner_thread')
        try:
            if thread_alive and self._owned:
                if not self._backend.release(self._handle):
                    raise LifetimeError('release_failed')
                self._owned = False
            if not thread_alive:
                self._owned = False  # A terminated participant cannot resume ownership.
            if not self._backend.close(self._handle):
                raise LifetimeError('close_failed')
        except (OSError, LifetimeError) as exc:
            self._uncertain = True
            if isinstance(exc, LifetimeError):
                raise
            raise LifetimeError('native_cleanup_failed') from exc
        self._handle, self._uncertain = None, False
        _leases.pop(self._name, None)
        _retired.add(self._name)

    def close(self):
        with _guard:
            self._close_locked()


class WindowsLifetimes:
    def __init__(self, prefix, *, backend=None):
        if prefix != _PRODUCT_PREFIX and not (
                type(prefix) is str and prefix.startswith(_FIXTURE_PREFIX)
                and prefix.endswith('-') and _valid_nonce(prefix[len(_FIXTURE_PREFIX):-1])):
            raise ValueError('Fixed product or explicit fixture namespace required')
        self._prefix = prefix
        self._backend = NativeMutexBackend() if backend is None else backend

    def _name(self, nonce):
        if not _valid_nonce(nonce):
            raise ValueError('Invalid lifetime nonce')
        return self._prefix + nonce

    def create(self):
        with _guard:
            owner = threading.current_thread()
            # DummyThread objects for alien C threads can outlive/reuse their
            # actual OS thread and cannot supply the identity this contract needs.
            if isinstance(owner, threading._DummyThread) or not owner.is_alive():
                raise LifetimeError('unsupported_owner_thread')
            nonce = uuid.uuid4().hex
            name = self._name(nonce)
            if name in _issued:
                raise LifetimeError('nonce_reuse')
            _issued.add(name)
            try:
                handle = self._backend.create(name)
            except OSError as exc:
                raise LifetimeError('create_failed') from exc
            if handle is None or handle == 0:
                raise LifetimeError('invalid_created_handle')
            lease = LifetimeLease(nonce, name, handle, self._backend, owner)
            _leases[name] = lease
            return lease

    def observe(self, nonce):
        if not _valid_nonce(nonce):
            return 'unknown'
        name = self._name(nonce)
        with _guard:
            if name in _unsafe:
                return 'unknown'
            if name in _retired:
                return 'dead'
            local = _leases.get(name)
            if local is not None:
                if not local._thread.is_alive():
                    try:
                        local._close_locked()  # Close retained handle only, never ReleaseMutex.
                    except LifetimeError:
                        return 'unknown'
                    return 'dead'
                return 'alive' if local._owned and not local._uncertain else 'unknown'
            try:
                handle = self._backend.open(name)
            except OSError as exc:
                return 'dead' if getattr(exc, 'winerror', None) == 2 else 'unknown'
            result = 'unknown'
            try:
                wait = self._backend.wait_zero(handle)
                if wait == 258:
                    result = 'alive'
                elif wait in (0, 128):
                    if self._backend.release(handle):
                        result = 'dead'
                    else:
                        _unsafe.add(name)
            except OSError:
                _unsafe.add(name)
            finally:
                try:
                    closed = self._backend.close(handle)
                except OSError:
                    closed = False
                if not closed:
                    _unsafe.add(name)
                    result = 'unknown'
            # A failed observer release may have left this thread owning the
            # mutex. Never reinterpret that observer ownership as app lifetime.
            return 'unknown' if name in _unsafe else result


def production_factory():
    return WindowsLifetimes(_PRODUCT_PREFIX)


def fixture_factory(fixture_id, *, backend=None):
    if not _valid_nonce(fixture_id):
        raise ValueError('Fresh fixture ID must be 32 lowercase hex characters')
    return WindowsLifetimes(_FIXTURE_PREFIX + fixture_id + '-', backend=backend)
