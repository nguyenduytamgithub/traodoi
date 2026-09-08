"""Isolated A1 liveness/awake-union preflight; never imports the TraoDoi app."""

import argparse
from contextlib import contextmanager, nullcontext
import copy
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

try:
    from tools import windows_state_probe as shared
except ModuleNotFoundError:
    import windows_state_probe as shared


PARENT = Path('C:/ProgramData')
MARKER = 'TraoDoi-A1-Liveness'
DIGEST = r'[0-9a-f]{64}'
INSTANCE = r'[0-9a-f]{32}'


def is_elevated():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def guard_runtime():
    if os.name != 'nt':
        raise ValueError('Windows is required')
    if is_elevated():
        raise ValueError('Use an unelevated Windows account')


def guarded_root(root):
    return shared.validate_root(root, PARENT)


def checked_file(root, name):
    path = root / name
    if (not path.is_file() or path.is_symlink() or path.is_junction()
            or path.stat().st_nlink != 1):
        raise ValueError('Missing or redirected acceptance file: ' + name)
    return path


def boot_digest():
    # Read only this documented OS property; never request machine/SID inventory.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    kernel.GetSystemDirectoryW.restype = wintypes.UINT
    system_directory = ctypes.create_unicode_buffer(32768)
    size = kernel.GetSystemDirectoryW(system_directory, len(system_directory))
    if not 0 < size < len(system_directory):
        raise ValueError('Cannot locate Windows PowerShell independently of PATH')
    powershell = Path(system_directory.value) / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    command = ("$ErrorActionPreference='Stop'; "
               "(Get-CimInstance -ClassName Win32_OperatingSystem -Property LastBootUpTime)"
               ".LastBootUpTime.ToUniversalTime().ToString('o')")
    result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', command],
                            capture_output=True, text=True, timeout=15, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    stamp = result.stdout.strip()
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{7}Z', stamp):
        raise ValueError('Cannot verify boot epoch')
    return hashlib.sha256(('A1-boot:' + stamp).encode('ascii')).hexdigest()


def _kernel():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _creation(kernel, handle):
    values = [wintypes.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime


def _process_observation(pid):
    if type(pid) is not int or not 0 < pid < 2**32:
        raise ValueError('Invalid PID')
    kernel = _kernel()
    result = {'status': 'UNKNOWN', 'pid': pid}
    query = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION only
    if not query:
        error = ctypes.get_last_error()
        return result | {'status': 'DEAD' if error == 87 else 'UNKNOWN',
                         'reason': 'QUERY_OPEN_FAILED', 'error': error}
    try:
        result['creation'] = _creation(kernel, query)
        result['query_limited'] = 'OK'
        # Creation time alone proves identity, but does not prove current life.
        # ExitTime is undefined for running processes, and exit code 259 is ambiguous.
        wait_handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)
        if not wait_handle:
            return result | {'reason': 'SYNCHRONIZE_OPEN_FAILED', 'error': ctypes.get_last_error()}
        try:
            if _creation(kernel, wait_handle) != result['creation']:
                return result | {'reason': 'IDENTITY_CHANGED_DURING_QUERY'}
            wait = kernel.WaitForSingleObject(wait_handle, 0)
            if wait in (0, 258):
                return result | {'status': 'DEAD' if wait == 0 else 'ALIVE',
                                 'reason': 'SIGNALED' if wait == 0 else 'NONSIGNALED',
                                 'synchronize': 'OK'}
            return result | {'reason': 'WAIT_FAILED', 'error': ctypes.get_last_error()}
        finally:
            kernel.CloseHandle(wait_handle)
    except OSError as exc:
        return result | {'reason': 'PROCESS_TIMES_FAILED', 'error': exc.winerror}
    finally:
        kernel.CloseHandle(query)


def process_status(member):
    result = _process_observation(member['pid'])
    if 'creation' in result and result['creation'] != member['creation']:
        return result | {'status': 'DEAD', 'reason': 'PID_REUSED'}
    return result


class _Overlapped(ctypes.Structure):
    _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD),
                ('hEvent', wintypes.HANDLE)]


@contextmanager
def lifetime_lock(path):
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped)]
    kernel.LockFileEx.restype = wintypes.BOOL
    with path.open('r+b') as stream:
        overlap = _Overlapped()
        handle = msvcrt.get_osfhandle(stream.fileno())
        if not kernel.LockFileEx(handle, 3, 0, 1, 0, ctypes.byref(overlap)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield  # Closing the file releases the OS lock, including process death.


def _try_lifetime_lock(path):
    try:
        with lifetime_lock(path):
            return 0
    except OSError as exc:
        return exc.winerror or -1


def lock_status(path):
    error = _try_lifetime_lock(path)
    return {'status': 'ALIVE' if error == 33 else ('DEAD' if error == 0 else 'UNKNOWN'),
            'reason': 'LOCK_CONFLICT' if error == 33 else ('LOCK_FREE' if error == 0 else 'LOCK_ERROR'),
            'error': error}


def fresh_state(boot, mode, now):
    return {'schema': 1, 'probe': MARKER, 'boot': boot, 'mode': mode,
            'last_ms': now, 'total_ms': 0, 'members': {}}


def _valid_member(member):
    return (isinstance(member, dict) and set(member) == {'instance', 'pid', 'creation', 'actor'}
            and isinstance(member['instance'], str) and re.fullmatch(INSTANCE, member['instance'])
            and isinstance(member['actor'], str) and re.fullmatch(DIGEST, member['actor'])
            and type(member['pid']) is int and 0 < member['pid'] < 2**32
            and type(member['creation']) is int and member['creation'] > 0)


def validate_state(state):
    if (not isinstance(state, dict) or set(state) != set(fresh_state('', '', 0))
            or type(state['schema']) is not int or state['schema'] != 1
            or state['probe'] != MARKER or state['mode'] not in ('process', 'lock')
            or not isinstance(state['boot'], str) or not re.fullmatch(DIGEST, state['boot'])
            or any(type(state[k]) is not int or state[k] < 0 for k in ('last_ms', 'total_ms'))
            or not isinstance(state['members'], dict) or len(state['members']) > 32
            or any(not _valid_member(m) or key != m['instance'] for key, m in state['members'].items())):
        raise ValueError('Invalid acceptance state; never reset corrupt evidence')


def transition(state, now, boot, observations, *, add=None, remove=None):
    validate_state(state)
    if type(now) is not int or now < 0 or not isinstance(boot, str) or not re.fullmatch(DIGEST, boot):
        raise ValueError('Invalid clock/boot observation')
    result = copy.deepcopy(state)
    if boot != state['boot']:
        # CIM boot time is not assumed immune to wall-clock corrections. A live
        # old OS-backed instance contradicts reboot; UNKNOWN proves neither.
        if (set(observations) != set(state['members'])
                or any(value != 'DEAD' for value in observations.values())):
            raise ValueError('Uncertain boot change: prior instances are not all proven dead')
        result.update(boot=boot, last_ms=now, members={})
    else:
        if now < state['last_ms']:
            raise ValueError('Awake clock regressed within the same boot')
        if (set(observations) != set(state['members'])
                or any(value not in ('ALIVE', 'DEAD') for value in observations.values())):
            raise ValueError('UNKNOWN liveness; leave the durable checkpoint unchanged')
        if any(value == 'ALIVE' for value in observations.values()):
            result['total_ms'] += now - state['last_ms']
        result['members'] = {key: value for key, value in result['members'].items()
                             if observations[key] == 'ALIVE'}
        result['last_ms'] = now
    if add is not None:
        if not _valid_member(add) or add['instance'] in result['members']:
            raise ValueError('Invalid or duplicate participant')
        result['members'][add['instance']] = copy.deepcopy(add)
    if remove is not None:
        if remove not in result['members']:
            raise ValueError('Cannot close an unverified participant')
        del result['members'][remove]
    validate_state(result)
    return result


def _read_state_locked(root):
    """Caller holds state_lock for the complete file-handle lifetime."""
    payload = checked_file(root, 'liveness.bin').read_bytes()
    if len(payload) > 1_048_576:
        raise ValueError('Oversize acceptance state')
    state = json.loads(shared.unprotect(payload))
    validate_state(state)
    return state


def read_state(root):
    # Python's Windows read handle does not share DELETE: even read-only
    # startup/mode checks must serialize with another process's os.replace.
    with state_lock(root):
        return _read_state_locked(root)


def observations_for(root, state, boot):
    observations = {}
    for key, member in state['members'].items():
        process = process_status(member)
        effective = process
        if state['mode'] == 'lock':
            effective = lock_status(checked_file(root, 'instance-' + key + '.lock'))
        observations[key] = {'member': member, 'process': process, 'effective': effective}
    return observations


@contextmanager
def state_lock(root):
    path = checked_file(root, 'liveness.lock')
    deadline = time.monotonic() + 5
    while True:
        manager = shared.file_lock(path)
        try:
            manager.__enter__()
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise ValueError('Shared acceptance lock timed out')
            time.sleep(0.025)
    try:
        yield
    finally:
        manager.__exit__(None, None, None)


def checkpoint(root, boot, *, add=None, remove=None, mutate=True):
    with state_lock(root):
        state = _read_state_locked(root)
        # Capture time BEFORE observations: a live observation proves coverage to this instant.
        now = shared.awake_ms()
        observations = observations_for(root, state, boot)
        if mutate:
            statuses = {key: value['effective']['status'] for key, value in observations.items()}
            state = transition(state, now, boot, statuses, add=add, remove=remove)
            shared.atomic_write(root / 'liveness.bin', shared.protect(json.dumps(state).encode(), machine=True))
        return {'state': state, 'observations': observations, 'awake_ms': now, 'boot': boot}


def emit(event, **fields):
    print(json.dumps({'status': event, **fields}, sort_keys=True), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=('init', 'participant', 'inspect', 'checkpoint'))
    parser.add_argument('--root', type=Path)
    parser.add_argument('--mode', choices=('process', 'lock'), default='process')
    parser.add_argument('--seconds', type=float, default=20)
    parser.add_argument('--heartbeat-ms', type=int, default=1000, help='0 means no intermediate checkpoint')
    parser.add_argument('--end', choices=('graceful', 'crash'), default='graceful')
    parser.add_argument('--pid', type=int)
    parser.add_argument('--creation', type=int)
    args = parser.parse_args(argv)
    try:
        guard_runtime()
        if not 1 <= args.seconds <= 600 or not 0 <= args.heartbeat_ms <= 600_000:
            raise ValueError('Duration must be 1..600 seconds; heartbeat 0..600000 ms')
        if (args.pid is None) != (args.creation is None) or (args.pid is not None and args.step != 'inspect'):
            raise ValueError('Use --pid and --creation together with inspect')
        root = guarded_root(args.root or (PARENT / ('TraoDoi-Acceptance-' + uuid.uuid4().hex)))
        if args.root is None and args.step != 'init':
            raise ValueError('Reuse the exact --root printed by init')
        actor, boot = shared._actor_digest(), boot_digest()
        if args.step == 'init':
            now = shared.awake_ms()
            root.mkdir(exist_ok=False)
            acl = subprocess.run(['icacls.exe', str(root), '/grant', '*S-1-5-32-545:(OI)(CI)M'],
                                 capture_output=True, timeout=15)
            if acl.returncode:
                raise ValueError('Acceptance leaf ACL setup failed')
            (root / 'liveness.lock').write_bytes(b'0')
            state = fresh_state(boot, args.mode, now)
            shared.atomic_write(root / 'liveness.bin', shared.protect(json.dumps(state).encode(), machine=True))
            emit('INITIALIZED', root=str(root), actor=actor, state=state)
            return 0
        read_state(root)  # Validate the isolated marker before any other action.
        if args.step in ('inspect', 'checkpoint'):
            result = checkpoint(root, boot, mutate=args.step == 'checkpoint')
            if args.pid is not None:
                result['requested_process'] = process_status({'pid': args.pid, 'creation': args.creation})
            emit('OBSERVED' if args.step == 'inspect' else 'CHECKPOINT', root=str(root), actor=actor, **result)
            return 0
        own = _process_observation(os.getpid())
        if own['status'] != 'ALIVE':
            raise ValueError('Cannot verify own process identity/liveness')
        member = {'instance': uuid.uuid4().hex, 'pid': os.getpid(), 'creation': own['creation'], 'actor': actor}
        state = read_state(root)
        lifetime = nullcontext()
        if state['mode'] == 'lock':
            path = root / ('instance-' + member['instance'] + '.lock')
            with path.open('xb') as stream:
                stream.write(b'0')
            lifetime = lifetime_lock(path)
        with lifetime:
            result = checkpoint(root, boot, add=member)
            emit('READY', root=str(root), member=member, **result)
            deadline = time.monotonic() + args.seconds
            next_beat = time.monotonic() + args.heartbeat_ms / 1000 if args.heartbeat_ms else float('inf')
            while time.monotonic() < deadline:
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
                if time.monotonic() >= next_beat and time.monotonic() < deadline:
                    emit('CHECKPOINT', member=member, **checkpoint(root, boot))
                    next_beat = time.monotonic() + args.heartbeat_ms / 1000
            if args.end == 'crash':
                emit('CRASHING', member=member, reason='Deliberate abrupt probe exit without final checkpoint')
                os._exit(23)
            emit('CLOSED', member=member, **checkpoint(root, boot, remove=member['instance']))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # Avoid leaking raw account names/host inventory from subprocess errors.
        emit('BLOCKED', reason=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
