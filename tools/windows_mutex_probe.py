"""Isolated Windows lifetime-mutex experiment; never a product-state adapter.

Creates only Global\\TraoDoi-Acceptance-Mutex-<random UUID hex> objects, with
one DACL ACE: Builtin Users, SYNCHRONIZE | MUTEX_MODIFY_STATE. No file, registry,
process-DACL, user-right, service, account, SSH or power action is performed.
Run owner on the actual participant/GUI thread. Never reuse a published name.
Observers must be serialized by the future ledger transaction lock: an observer
briefly acquires an unowned/abandoned mutex and could otherwise look like an owner
to another simultaneous observer. An owner-thread self-wait is recursive, so it
is rejected; the future product should use its retained own lease for self.

Examples (two separate consoles/processes):
  python tools/windows_mutex_probe.py owner --seconds 20 --end crash
  python tools/windows_mutex_probe.py watch --name <READY name> --seconds 30
Watch retains an open handle so an owner exit can yield WAIT_ABANDONED; once all
handles close, observing the recorded unique name yields OBJECT_MISSING instead.
READY reports standard_user, which a cross-account runner must independently
require. Same-account local tests are not cross-account acceptance.
The thread-exit CLI mode deliberately ends the owning participant thread while
the supervisor keeps the process and original handle alive for a bounded linger.

Primary references checked 2026-09-08:
https://learn.microsoft.com/en-us/windows/win32/termserv/kernel-object-namespaces
  The global creation privilege check is for file mappings/symbolic links,
  not mutexes. Global named mutexes work across client sessions.
https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject
  WAIT_ABANDONED grants ownership after the previous owner THREAD terminates.
https://learn.microsoft.com/en-us/windows/win32/sync/mutex-objects
  Mutex ownership is recursive and belongs to a thread, not an entire process.
https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-createmutexexw
https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-openmutexw
https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-releasemutex
https://learn.microsoft.com/en-us/windows/win32/sync/synchronization-object-security-and-access-rights

Inference limit: TIMEOUT witnesses continued ownership of the GUI/participant
thread's lifetime resource, not responsiveness. Repeated observations do not
introduce TTL. A worker thread must not own this mutex on behalf of a GUI that
may exit independently. Namespace sabotage/name reuse is outside this local
acceptance; unknown/error results never grant a new trial or mutate a ledger.
"""
import argparse
import ctypes
from ctypes import wintypes
from functools import lru_cache
import json
import os
import queue
import re
import sys
import threading
import time
import uuid


PREFIX = 'Global\\TraoDoi-Acceptance-Mutex-'
ACCESS = 0x00100001
SDDL = 'D:P(A;;0x00100001;;;BU)'
_owners = {}
_issued = set()


def new_name():
    return PREFIX + uuid.uuid4().hex


def validate_name(name):
    if not isinstance(name, str) or not re.fullmatch(re.escape(PREFIX) + r'[0-9a-f]{32}', name):
        raise ValueError('ACCEPTANCE_MUTEX_NAME_REQUIRED')
    return name


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [('nLength', wintypes.DWORD), ('lpSecurityDescriptor', ctypes.c_void_p),
                ('bInheritHandle', wintypes.BOOL)]


class _Acl(ctypes.Structure):
    _fields_ = [('revision', ctypes.c_ubyte), ('reserved', ctypes.c_ubyte),
                ('size', wintypes.WORD), ('count', wintypes.WORD), ('reserved2', wintypes.WORD)]


class _Api:
    def __init__(self):
        if os.name != 'nt':
            raise OSError('WINDOWS_REQUIRED')
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.security = ctypes.WinDLL('advapi32', use_last_error=True)
        self.shell = ctypes.WinDLL('shell32', use_last_error=True)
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
        a.GetSecurityInfo.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                     ctypes.POINTER(ctypes.c_void_p)]
        a.GetSecurityInfo.restype = wintypes.DWORD
        a.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        a.GetAce.restype = wintypes.BOOL
        a.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        a.ConvertSidToStringSidW.restype = wintypes.BOOL
        self.shell.IsUserAnAdmin.argtypes = []
        self.shell.IsUserAnAdmin.restype = wintypes.BOOL


@lru_cache(maxsize=1)
def _api():
    return _Api()


class NativeProbeError(OSError):
    def __init__(self, api, error):
        super().__init__(api + ':win32=' + str(error))
        self.api, self.winerror = api, error


def _fail(api, error=None):
    raise NativeProbeError(api, ctypes.get_last_error() if error is None else error)


def _result(status, reason, *, error=0, wait=None, released=False):
    return {'status': status, 'reason': reason, 'error': error, 'wait': wait, 'released': released}


def _self_owned(name):
    owner = _owners.get(name)
    return owner is not None and owner.active and owner.thread == threading.get_native_id()


class Owner:
    """An initially owned mutex; create/close must be on the same participant thread."""
    def __init__(self, name, handle):
        self.name, self.handle = name, handle
        self.thread, self.active = threading.get_native_id(), True

    @classmethod
    def create(cls):
        return cls._create_new(new_name())

    @classmethod
    def _create_new(cls, name):
        # Explicit-name entry is for the collision regression only. CLI owners
        # always generate a fresh nonce, and local names cannot be issued twice.
        validate_name(name)
        if name in _issued:
            raise ValueError('NAME_COLLISION_OR_REUSE')
        _issued.add(name)
        api = _api()
        descriptor = ctypes.c_void_p()
        if not api.security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                SDDL, 1, ctypes.byref(descriptor), None):
            _fail('ConvertStringSecurityDescriptor')
        handle = None
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            ctypes.set_last_error(0)
            handle = api.kernel.CreateMutexExW(ctypes.byref(attributes), name, 1, ACCESS)
            error = ctypes.get_last_error()
            if not handle:
                _fail('CreateMutexExW', error)
            if error == 183:
                # INITIAL_OWNER is ignored for an existing object. Never adopt it.
                raise ValueError('NAME_COLLISION')
            owner = cls(name, handle)
            _owners[name] = owner
            handle = None
            return owner
        finally:
            if handle:
                api.kernel.CloseHandle(handle)
            api.kernel.LocalFree(descriptor)

    def close(self):
        if self.thread != threading.get_native_id():
            raise ValueError('OWNER_THREAD_MISMATCH')
        if not self.active:
            return
        api = _api()
        errors = []
        try:
            if not api.kernel.ReleaseMutex(self.handle):
                errors.append(('ReleaseMutex', ctypes.get_last_error()))
        finally:
            if not api.kernel.CloseHandle(self.handle):
                errors.append(('CloseHandle', ctypes.get_last_error()))
            self.active = False
            _owners.pop(self.name, None)
        if errors:
            _fail(*errors[0])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class Observer:
    """Retaining a handle permits observing abandoned ownership after a crash."""
    def __init__(self, name, handle):
        self.name, self.handle = name, handle

    @classmethod
    def open(cls, name):
        validate_name(name)
        handle = _api().kernel.OpenMutexW(ACCESS, False, name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        return cls(name, handle)

    def inspect(self):
        if self.handle is None:
            return _result('UNKNOWN', 'OBSERVER_CLOSED')
        if _self_owned(self.name):
            return _result('UNKNOWN', 'SELF_WAIT_REJECTED')
        api = _api()
        wait = api.kernel.WaitForSingleObject(self.handle, 0)
        error = ctypes.get_last_error()
        if wait == 258:
            return _result('ALIVE', 'WAIT_TIMEOUT', wait=wait)
        if wait in (0, 128):
            # Both successful and abandoned acquisition make this thread owner.
            # Always release, and do not report DEAD when release failed.
            released = bool(api.kernel.ReleaseMutex(self.handle))
            if not released:
                return _result('UNKNOWN', 'RELEASE_FAILED', error=ctypes.get_last_error(), wait=wait)
            return _result('DEAD', 'WAIT_ABANDONED' if wait == 128 else 'UNOWNED',
                           wait=wait, released=True)
        return _result('UNKNOWN', 'WAIT_FAILED' if wait == 0xffffffff else 'UNEXPECTED_WAIT',
                       error=error if wait == 0xffffffff else 0, wait=wait)

    def close(self):
        if self.handle is not None:
            handle, self.handle = self.handle, None
            if not _api().kernel.CloseHandle(handle):
                _fail('CloseObserver')

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def observe(name):
    validate_name(name)  # Before native binding or any object access.
    if _self_owned(name):
        return _result('UNKNOWN', 'SELF_WAIT_REJECTED')
    try:
        observer = Observer.open(name)
    except OSError as exc:
        error = getattr(exc, 'winerror', None)
        return _result('DEAD' if error == 2 else 'UNKNOWN',
                       'OBJECT_MISSING' if error == 2 else 'OPEN_FAILED', error=error or -1)
    try:
        result = observer.inspect()
    except OSError as exc:
        result = _result('UNKNOWN', 'OBSERVATION_FAILED', error=getattr(exc, 'winerror', None) or -1)
    finally:
        try:
            observer.close()
        except OSError as exc:
            result = _result('UNKNOWN', 'CLOSE_FAILED', error=getattr(exc, 'winerror', None) or -1)
    return result


def dacl_evidence(name):
    """Read only this new object's DACL; output never includes an account SID."""
    validate_name(name)
    api = _api()
    handle = api.kernel.OpenMutexW(0x20000, False, name)  # READ_CONTROL only.
    if not handle:
        _fail('OpenMutexReadControl')
    descriptor, acl = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        code = api.security.GetSecurityInfo(handle, 6, 4, None, None, ctypes.byref(acl),
                                            None, ctypes.byref(descriptor))
        if code:
            _fail('GetSecurityInfo', code)
        if not acl:
            raise ValueError('NULL_DACL_REJECTED')
        header = ctypes.cast(acl, ctypes.POINTER(_Acl)).contents
        if header.count != 1:
            raise ValueError('UNEXPECTED_ACE_COUNT')
        ace = ctypes.c_void_p()
        if not api.security.GetAce(acl, 0, ctypes.byref(ace)):
            _fail('GetAce')
        kind = ctypes.c_ubyte.from_address(ace.value).value
        mask = wintypes.DWORD.from_address(ace.value + 4).value
        if kind != 0:
            raise ValueError('UNEXPECTED_ACE_TYPE')
        trustee = wintypes.LPWSTR()
        if not api.security.ConvertSidToStringSidW(ace.value + 8, ctypes.byref(trustee)):
            _fail('ConvertSidToStringSid')
        try:
            return [{'type': 'allow', 'trustee': 'BU' if trustee.value == 'S-1-5-32-545' else 'UNEXPECTED',
                     'mask': mask}]
        finally:
            api.kernel.LocalFree(ctypes.cast(trustee, ctypes.c_void_p))
    finally:
        if descriptor:
            api.kernel.LocalFree(descriptor)
        api.kernel.CloseHandle(handle)


def emit(event, **fields):
    print(json.dumps({'probe': 'TraoDoi-A1-Mutex', 'event': event, **fields}, sort_keys=True), flush=True)


def _owner_ready(owner):
    emit('READY', name=owner.name, standard_user=not bool(_api().shell.IsUserAnAdmin()),
         owner_thread='current_participant_thread', dacl=dacl_evidence(owner.name),
         self_observation=observe(owner.name))


def _await_finish(args):
    if not args.control_stdin:
        time.sleep(args.seconds)
        return
    incoming = queue.Queue()
    threading.Thread(target=lambda: incoming.put(sys.stdin.readline()), daemon=True).start()
    try:
        command = incoming.get(timeout=args.seconds)
    except queue.Empty:
        raise ValueError('CONTROL_TIMEOUT') from None
    if command.strip() != 'finish':
        raise ValueError('EXACT_FINISH_CONTROL_REQUIRED')


def _thread_exit_owner(args):
    retained, errors = [], []

    def participant():
        owner = None
        try:
            owner = Owner.create()
            _owner_ready(owner)
            _await_finish(args)
            retained.append(owner)
            # Intentional abandonment, retaining the original handle. This is
            # the experiment's participant thread, not a proxy for a live GUI.
        except (OSError, ValueError) as exc:
            errors.append(exc)
            if owner is not None:
                try:
                    owner.close()
                except (OSError, ValueError) as cleanup_error:
                    errors.append(cleanup_error)

    thread = threading.Thread(target=participant)
    thread.start()
    thread.join()  # The participant's control/time wait is bounded by --seconds.
    if errors:
        raise errors[0]
    if len(retained) != 1 or thread.is_alive():
        raise ValueError('PARTICIPANT_EXIT_NOT_CONFIRMED')
    owner = retained[0]
    owner.active = False
    _owners.pop(owner.name, None)
    try:
        emit('THREAD_EXITED', name=owner.name, process_retained=True,
             original_handle_retained=True, linger_seconds=args.linger_seconds)
        time.sleep(args.linger_seconds)
    finally:
        # Only close the retained handle. The supervisor never owned this
        # mutex, and must not call ReleaseMutex or Owner.close here.
        if not _api().kernel.CloseHandle(owner.handle):
            _fail('CloseTerminatedOwnerHandle')
    emit('CLOSED', name=owner.name)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('owner', 'observe', 'watch'))
    parser.add_argument('--name')
    parser.add_argument('--seconds', type=float, default=20)
    parser.add_argument('--interval-ms', type=int, default=250)
    parser.add_argument('--end', choices=('graceful', 'crash', 'thread-exit'), default='graceful')
    parser.add_argument('--linger-seconds', type=float, default=5)
    parser.add_argument('--control-stdin', action='store_true')
    args = parser.parse_args(argv)
    try:
        if (not 0 < args.seconds <= 600 or not 10 <= args.interval_ms <= 5000
                or not 0 < args.linger_seconds <= 60):
            raise ValueError('INVALID_BOUNDED_DURATION')
        if args.step == 'owner':
            if args.name is not None:
                raise ValueError('OWNER_ALWAYS_GENERATES_FRESH_NONCE')
            if args.end == 'thread-exit':
                return _thread_exit_owner(args)
            with Owner.create() as owner:
                _owner_ready(owner)
                _await_finish(args)
                if args.end == 'crash':
                    emit('CRASHING', name=owner.name, exit_code=23)
                    os._exit(23)
            emit('CLOSED', name=owner.name)
            return 0
        validate_name(args.name)
        if args.step == 'observe':
            result = observe(args.name)
            emit('OBSERVATION', name=args.name, **result)
            return 2 if result['status'] == 'UNKNOWN' else 0
        with Observer.open(args.name) as observer:
            emit('OBSERVER_READY', name=args.name, standard_user=not bool(_api().shell.IsUserAnAdmin()))
            deadline = time.monotonic() + args.seconds
            while True:
                result = observer.inspect()
                emit('OBSERVATION', name=args.name, **result)
                if result['status'] == 'UNKNOWN':
                    return 2
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(args.interval_ms / 1000, remaining))
        emit('OBSERVER_CLOSED', name=args.name)
        return 0
    except (OSError, ValueError) as exc:
        # Known harness errors/API numbers only; no raw account/path inventory.
        reason = str(exc) if isinstance(exc, ValueError) else 'NATIVE_ERROR'
        emit('BLOCKED', reason=reason, error=getattr(exc, 'winerror', None),
             api=getattr(exc, 'api', None))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
