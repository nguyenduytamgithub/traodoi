"""macOS process identity and ordinary Tk shutdown for the bundle installer.

Only system process metadata is read. No signal/termination or accessibility API
is used to close an app. The target consumes a short-lived, identity-bound request
on its own Tk event loop while the same user's GUI installer holds its lock.
"""
from contextlib import contextmanager
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import sys
import time

from traodoi_bridge import (RuntimePaths, read_project_window_owner, session_lock,
                            write_mapping_atomic)
from traodoi_install_session import InstallSession, SessionError, _owner_key, _path_key


def parse_procargs(data):
    if len(data) < 5:
        raise ValueError('Thiếu KERN_PROCARGS2')
    argc = struct.unpack_from('=i', data)[0]
    if not 1 <= argc <= 4096:
        raise ValueError('argc không hợp lệ')
    offset = data.index(b'\0', 4) + 1
    while offset < len(data) and data[offset] == 0:
        offset += 1
    words = []
    for _ in range(argc):
        end = data.index(b'\0', offset)
        words.append(os.fsdecode(data[offset:end]))
        offset = end + 1
    return words  # Never decode or return the following environment block.


def parse_domain(text):
    match = re.search(r'^\tsecurity context = \{\n(.*?)^\t\}', text, re.M | re.S)
    if not match:
        raise ValueError('Thiếu audit session của tiến trình')
    values = {}
    for key, target in [('uid', 'user'), ('asid', 'session')]:
        found = re.findall(r'^\t\t' + key + r' = (\d+)\s*$', match[1], re.M)
        if len(found) != 1:
            raise ValueError('Audit session không rõ')
        values[target] = int(found[0])
    for key, target in [('type', 'type'), ('session', 'desktop')]:
        field = re.search(r'^\t' + key + r' = ([^\n]+)$', text, re.M)
        if field:
            values[target] = field[1].strip()
    return values


class _BSDInfo(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in
                ('flags', 'status', 'xstatus', 'pid', 'ppid', 'uid', 'gid', 'ruid',
                 'rgid', 'svuid', 'svgid', 'rfu_1')] + [
        ('comm', ctypes.c_char * 16), ('name', ctypes.c_char * 32),
        ('nfiles', ctypes.c_uint32), ('pgid', ctypes.c_uint32),
        ('pjobc', ctypes.c_uint32), ('e_tdev', ctypes.c_uint32),
        ('e_tpgid', ctypes.c_uint32), ('nice', ctypes.c_int32),
        ('start_tvsec', ctypes.c_uint64), ('start_tvusec', ctypes.c_uint64)]


def _domain(target):
    result = subprocess.run(['/bin/launchctl', 'print', target], stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise SessionError('Không đọc được audit session: ' + target)
    # launchctl also contains environments: never log its full output.
    return parse_domain(result.stdout)


class MacBackend:
    def __init__(self, home, *, legacy=None):
        if sys.platform != 'darwin':
            raise SessionError('Backend này chỉ dùng trên macOS')
        self.home, self.legacy = Path(home).resolve(), legacy
        self.proc = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
        self.libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        self.proc.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                          ctypes.c_void_p, ctypes.c_int]
        self.proc.proc_pidinfo.restype = ctypes.c_int
        self.proc.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        self.proc.proc_pidpath.restype = ctypes.c_int
        self.libc.sysctl.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_uint,
                                    ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                                    ctypes.c_void_p, ctypes.c_size_t]
        self.libc.sysctl.restype = ctypes.c_int

    def current_identity(self):
        own, gui = _domain('pid/' + str(os.getpid())), _domain('gui/' + str(os.getuid()))
        if (gui.get('type') != 'login' or gui.get('desktop') != 'Aqua'
                or own['user'] != os.getuid() or own['session'] != gui['session']):
            raise SessionError('Mở bộ cài trong phiên desktop đang đăng nhập, không qua SSH')
        return {key: own[key] for key in ('user', 'session')}

    def snapshot(self, pid):
        info = _BSDInfo()
        ctypes.set_errno(0)
        size = self.proc.proc_pidinfo(int(pid), 3, 0, ctypes.byref(info), ctypes.sizeof(info))
        if size == 0 and ctypes.get_errno() in (0, errno.ESRCH, errno.ENOENT):
            return None
        if size != ctypes.sizeof(info):
            raise SessionError('Không xác minh được thời điểm sinh PID ' + str(pid))
        buf = ctypes.create_string_buffer(4096)
        ctypes.set_errno(0)
        if self.proc.proc_pidpath(int(pid), buf, len(buf)) <= 0:
            if ctypes.get_errno() in (errno.ESRCH, errno.ENOENT):
                return None
            raise SessionError('Không xác minh được image PID ' + str(pid))
        try:
            domain = _domain('pid/' + str(pid))
        except (SessionError, ValueError):
            probe = _BSDInfo()
            if self.proc.proc_pidinfo(int(pid), 3, 0, ctypes.byref(probe), ctypes.sizeof(probe)) == 0:
                return None
            raise
        if domain['user'] != info.uid:
            raise SessionError('UID và audit session không khớp')
        return dict(pid=int(pid), executable=os.fsdecode(buf.value), user=info.uid,
                    session=domain['session'], started_at=info.start_tvsec + info.start_tvusec / 1e6,
                    birth=f'{info.start_tvsec}.{info.start_tvusec:06d}')

    def raw_command(self, pid):
        mib = (ctypes.c_int * 3)(1, 49, int(pid))  # CTL_KERN, KERN_PROCARGS2
        size = ctypes.c_size_t()
        if self.libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0:
            raise SessionError('Không đọc được kích thước argv PID ' + str(pid))
        if not 4 < size.value <= 1024 * 1024:
            raise SessionError('Kích thước argv không hợp lệ')
        data = ctypes.create_string_buffer(size.value)
        if self.libc.sysctl(mib, 3, data, ctypes.byref(size), None, 0) != 0:
            raise SessionError('Không đọc được argv PID ' + str(pid))
        return parse_procargs(data.raw[:size.value])

    def _legacy_tail(self, words):
        if not self.legacy or not words or _path_key(words[0]) not in {
                _path_key(self.legacy['python']), _path_key(self.legacy['image'])}:
            return None
        tail = words[1:]
        if tail[:1] == ['-B']:
            tail = tail[1:]
        if not tail or _path_key(tail[0]) != _path_key(self.legacy['script']):
            return None
        return tail[1:]

    def command(self, pid):
        words = self.raw_command(pid)
        tail = self._legacy_tail(words)
        return [str(self.legacy['image']), *tail] if tail is not None else words

    def candidates(self, executable):
        result = subprocess.run(['/bin/ps', '-U', str(os.getuid()), '-o', 'pid='],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
        if result.returncode:
            raise SessionError('Không liệt kê được tiến trình của người dùng')
        legacy = self.legacy and _path_key(executable) == _path_key(self.legacy['image'])
        for word in result.stdout.split():
            pid = int(word)
            buf = ctypes.create_string_buffer(4096)
            if self.proc.proc_pidpath(pid, buf, len(buf)) <= 0:
                continue
            if _path_key(os.fsdecode(buf.value)) != _path_key(executable):
                continue
            if legacy and self._legacy_tail(self.raw_command(pid)) is None:
                continue  # Other programs sharing the source Python interpreter.
            process = self.snapshot(pid)
            if process:
                yield process

    def _owner(self, process):
        paths = RuntimePaths(self.home)
        matches = []
        for path in (self.home / 'apps').glob('*.json'):
            state = json.loads(path.read_text('utf-8'))
            if state.get('pid') == process['pid']:
                owner = read_project_window_owner(paths, state['project'])
                if owner and owner['pid'] == process['pid'] and owner['updated_at'] >= process['started_at']:
                    matches.append(owner)
        if len(matches) > 1:
            raise SessionError('PID có nhiều owner; không đóng')
        return matches[0] if matches else None

    def request_close(self, process, guard):
        own = self.snapshot(os.getpid())
        identity = self.current_identity()
        command = self.command(process['pid'])
        if (own is None or self.snapshot(process['pid']) != process or not guard()
                or any(process[key] != identity[key] for key in ('user', 'session'))
                or len(command) < 4 or command[1] != '--home' or command[3] != 'view'
                or _path_key(command[0]) != _path_key(process['executable'])
                or _path_key(command[2]) != _path_key(self.home)):
            raise SessionError('Danh tính cửa sổ vừa đổi; không yêu cầu đóng')
        owner = self._owner(process)
        if owner is None and len(command) != 4:
            raise SessionError('Cửa sổ dự án thiếu owner; không đóng')
        request = dict(schema=1, request_id=secrets.token_hex(16), created_at=time.time(),
                       process=process, installer=own, owner=owner)
        if not guard() or self.snapshot(process['pid']) != process:
            raise SessionError('Danh tính thay đổi trước khi ghi yêu cầu đóng')
        write_mapping_atomic(close_request_path(self.home, process['pid']), request)

    @staticmethod
    def has_window(pid):
        cg = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        ptr, number = ctypes.c_void_p, ctypes.c_long
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cg.CGWindowListCopyWindowInfo.restype = ptr
        cf.CFArrayGetCount.argtypes, cf.CFArrayGetCount.restype = [ptr], number
        cf.CFArrayGetValueAtIndex.argtypes, cf.CFArrayGetValueAtIndex.restype = [ptr, number], ptr
        cf.CFDictionaryGetValue.argtypes, cf.CFDictionaryGetValue.restype = [ptr, ptr], ptr
        cf.CFNumberGetValue.argtypes = [ptr, number, ptr]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ptr]
        key = ptr.in_dll(cg, 'kCGWindowOwnerPID')
        windows = cg.CGWindowListCopyWindowInfo(1, 0)
        if not windows:
            return False
        try:
            for index in range(cf.CFArrayGetCount(windows)):
                item = cf.CFArrayGetValueAtIndex(windows, index)
                value = cf.CFDictionaryGetValue(item, key)
                owner = ctypes.c_int64()
                if value and cf.CFNumberGetValue(value, 4, ctypes.byref(owner)) and owner.value == pid:
                    return True
            return False
        finally:
            cf.CFRelease(windows)

    def launch(self, command):
        if self.legacy and _path_key(command[0]) == _path_key(self.legacy['image']):
            command = [str(self.legacy['python']), '-B', str(self.legacy['script']), *command[1:]]
        env = {key: value for key, value in os.environ.items()
               if not (key.startswith(('CLAUDE', 'CODEX', 'TRAODOI_SESSION', 'TRAODOI_MAC_'))
                       or key in ('PYTHONPATH', 'PYTHONHOME'))}
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True).pid


def close_request_path(home, pid):
    return Path(home) / 'install-close' / (str(int(pid)) + '.json')


def consume_close_request(home, process, owner, close, *, backend,
                          verify_installer, installer_locked, now=None):
    path = close_request_path(home, process['pid'])
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
            return False
        raw = path.read_bytes()
        request = json.loads(raw)
        stamp = time.time() if now is None else now
        sender = request['installer']
        current = backend.current_identity()
        expected_owner = request.get('owner')
        owner_provider = owner if callable(owner) else lambda: owner
        actual_owner = owner_provider()
        if (request.get('schema') != 1 or not re.fullmatch('[0-9a-f]{32}', request.get('request_id', ''))
                or not 0 <= stamp - request['created_at'] <= 75
                or request['process'] != process
                or (actual_owner is None) != (expected_owner is None)
                or (actual_owner is not None and _owner_key(actual_owner) != _owner_key(expected_owner))
                or any(sender[key] != process[key] or sender[key] != current[key]
                       for key in ('user', 'session'))
                or backend.snapshot(process['pid']) != process
                or backend.snapshot(sender['pid']) != sender or not installer_locked()):
            return False
        verify_installer(sender['executable'])
        latest_owner = owner_provider()
        if (backend.snapshot(sender['pid']) != sender or backend.snapshot(process['pid']) != process
                or (latest_owner is None) != (actual_owner is None)
                or (latest_owner is not None and _owner_key(latest_owner) != _owner_key(actual_owner))
                or not installer_locked() or path.read_bytes() != raw):
            return False
        path.unlink()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return False
    close()
    return True


def attach_close_handler(root, home, owner_provider):
    """Install before the project chooser; the close protocol is looked up at use."""
    from traodoi_mac_bundle import current_bundle, BUILD_INFO, verify_signature
    backend = MacBackend(home)
    process = backend.snapshot(os.getpid())
    bundle = current_bundle(process['executable']) if process else None
    if bundle is None:
        raise SessionError('Không xác minh được bundle của view')
    certificate = json.loads((bundle / BUILD_INFO).read_text('utf-8'))['signing_certificate_sha1']

    def verify_installer(executable):
        source = current_bundle(executable)
        if source is None:
            raise ValueError('Bộ cài không phải app bundle')
        verify_signature(source, certificate)

    def locked():
        holder = session_lock(RuntimePaths(Path(home)), 'installer')
        if holder is None:
            return True
        holder.close()
        return False

    def close():
        root.tk.call(root.protocol('WM_DELETE_WINDOW'))

    def tick():
        if not consume_close_request(home, process, owner_provider, close, backend=backend,
                                     verify_installer=verify_installer, installer_locked=locked):
            root.after(250, tick)

    root.after(250, tick)


class MacInstallSession(InstallSession):
    def close_and_drain(self):
        legacy = self.backend.legacy
        if not legacy or _path_key(self.executable) != _path_key(legacy['image']):
            return super().close_and_drain()
        # The old source view has no installer close handler. The existing Mac
        # operator closes it normally once; never backport or send a signal.
        deadline = self.clock() + self.timeout
        for view in self.views:
            if not self._matches(view) or self.backend.command(view['process']['pid']) != view['command']:
                raise SessionError('Cửa sổ nguồn đã đổi; không tiếp tục migration')
        self.requested = list(self.views)
        self._event('legacy_waiting_normal_close', pids=[v['process']['pid'] for v in self.views])
        self._wait(lambda: all(self._gone(v) for v in self.views), deadline,
                   'Cửa sổ bản nguồn cũ chưa được đóng bình thường; chưa thay bản cài')
        from traodoi_bridge import project_window_lock
        for view in self.views:
            holder = project_window_lock(self.paths, view['owner']['project'])
            if holder is None:
                raise SessionError('Dự án vừa được mở lại; chưa thay bản cài')
            self.holds.append(holder)
        self._drain(deadline)
        self.assert_quiet()


@contextmanager
def installer_session(paths, executable, *, backend=None):
    backend = backend or MacBackend(paths['home'])
    session = MacInstallSession(paths, executable, backend=backend)
    holder = session_lock(session.paths, 'installer')
    if holder is None:
        raise SessionError('Một bộ cài TraoDoi khác đang chạy')
    try:
        yield session
    finally:
        session.release()
        holder.close()
