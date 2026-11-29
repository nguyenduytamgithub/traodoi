"""Scope normal GUI shutdown/reopen to one installation and TraoDoi home."""
from contextlib import contextmanager
import base64
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time
import unicodedata

from traodoi_bridge import (RuntimePaths, project_window_lock, read_project_window_owner,
                           session_lock, _channel_events, canonical_project)


class SessionError(RuntimeError):
    pass


@contextmanager
def installer_session(paths, executable):
    session = InstallSession(paths, executable)
    holder = session_lock(session.paths, "installer")
    if holder is None:
        raise SessionError("Một bộ cài TraoDoi khác đang chạy; bản đang dùng được giữ nguyên")
    try:
        yield session
    finally:
        session.release()
        holder.close()


def _path_key(path):
    # Keep the lexical installed path; resolving it can enter Windows VFS aliases.
    # macOS exposes /var as /private/var through RuntimePaths and proc_pidpath.
    if sys.platform == 'darwin':
        # LaunchServices may decompose argv while proc_pidpath returns NFC.
        resolved = str(Path(path).resolve())
        normalized = unicodedata.normalize('NFC', resolved)
        try:
            if normalized != resolved and Path(resolved).samefile(normalized):
                return normalized
        except OSError:
            pass  # A missing or distinct alias is not identity evidence.
        return resolved
    return os.path.normcase(os.path.abspath(path))


def _owner_key(owner):
    return tuple(owner.get(key) for key in ("project", "instance_id", "pid", "executable"))


class WindowsBackend:
    """Limited-query process handles and WM_CLOSE, with no terminate capability."""

    def __init__(self):
        if os.name != "nt":
            raise SessionError("Bộ điều khiển cửa sổ này chỉ dành cho Windows")
        import ctypes as c
        from ctypes import wintypes as w
        self.c, self.w = c, w
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.advapi = c.WinDLL("advapi32", use_last_error=True)
        self.user = c.WinDLL("user32", use_last_error=True)

        def bind(lib, name, args, result):
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = args, result
            return fn
        self.open_process = bind(self.kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
        self.close_handle = bind(self.kernel, "CloseHandle", [w.HANDLE], w.BOOL)
        self.wait = bind(self.kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        self.image = bind(self.kernel, "QueryFullProcessImageNameW",
                          [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)], w.BOOL)
        self.times = bind(self.kernel, "GetProcessTimes",
                          [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4, w.BOOL)
        self.session_id = bind(self.kernel, "ProcessIdToSessionId",
                               [w.DWORD, c.POINTER(w.DWORD)], w.BOOL)
        self.open_token = bind(self.advapi, "OpenProcessToken",
                               [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)], w.BOOL)
        self.token_info = bind(self.advapi, "GetTokenInformation",
                               [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)], w.BOOL)
        self.sid_string = bind(self.advapi, "ConvertSidToStringSidW",
                               [c.c_void_p, c.POINTER(w.LPWSTR)], w.BOOL)
        self.local_free = bind(self.kernel, "LocalFree", [c.c_void_p], c.c_void_p)
        self.enum_callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        self.enum_windows = bind(self.user, "EnumWindows",
                                 [self.enum_callback, w.LPARAM], w.BOOL)
        self.window_pid = bind(self.user, "GetWindowThreadProcessId",
                               [w.HWND, c.POINTER(w.DWORD)], w.DWORD)
        self.visible = bind(self.user, "IsWindowVisible", [w.HWND], w.BOOL)
        self.get_window = bind(self.user, "GetWindow", [w.HWND, w.UINT], w.HWND)
        self.post = bind(self.user, "PostMessageW",
                         [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL)

    def _error(self):
        return self.c.WinError(self.c.get_last_error())

    @contextmanager
    def _process(self, pid):
        # SYNCHRONIZE + PROCESS_QUERY_LIMITED_INFORMATION, never PROCESS_TERMINATE.
        handle = self.open_process(0x00101000, False, int(pid))
        if not handle:
            if self.c.get_last_error() == 87:  # PID no longer exists
                yield None
                return
            raise self._error()
        try:
            status = self.wait(handle, 0)
            if status == 0:
                yield None
            elif status == 258:
                yield handle
            else:
                raise self._error()
        finally:
            self.close_handle(handle)

    def _record(self, pid, handle):
        c, w = self.c, self.w
        size = w.DWORD(32768)
        image = c.create_unicode_buffer(size.value)
        born, ended, kernel_time, user_time = (w.FILETIME() for _ in range(4))
        session = w.DWORD()
        if (not self.image(handle, 0, image, c.byref(size))
                or not self.times(handle, c.byref(born), c.byref(ended),
                                  c.byref(kernel_time), c.byref(user_time))
                or not self.session_id(pid, c.byref(session))):
            raise self._error()
        token = w.HANDLE()
        if not self.open_token(handle, 0x0008, c.byref(token)):  # TOKEN_QUERY
            raise self._error()
        try:
            needed = w.DWORD()
            self.token_info(token, 1, None, 0, c.byref(needed))  # TokenUser
            if not needed.value:
                raise self._error()
            c.set_last_error(0)
            buffer = c.create_string_buffer(needed.value)
            if not self.token_info(token, 1, buffer, needed.value, c.byref(needed)):
                raise self._error()
            sid = c.cast(buffer, c.POINTER(c.c_void_p))[0]
            text = w.LPWSTR()
            if not self.sid_string(sid, c.byref(text)):
                raise self._error()
            try:
                user = text.value
            finally:
                self.local_free(c.cast(text, c.c_void_p))
        finally:
            self.close_handle(token)
        birth = (born.dwHighDateTime << 32) | born.dwLowDateTime
        return {"pid": int(pid), "executable": image.value, "birth": str(birth),
                "started_at": birth / 10000000 - 11644473600,
                "user": user, "session": session.value}

    def snapshot(self, pid):
        with self._process(pid) as handle:
            return self._record(pid, handle) if handle else None

    def current_identity(self):
        own = self.snapshot(os.getpid())
        return {key: own[key] for key in ("user", "session")}

    def command(self, pid):
        # Win32_Process exposes the real command line, not the executable name.
        # Only a validated integer enters this fixed PowerShell program.
        program = ("$ErrorActionPreference='Stop';"
                   "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
                   f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}';"
                   "if($null -eq $p){throw 'Process no longer exists'};"
                   "ConvertTo-Json -InputObject ([string]$p.CommandLine) -Compress")
        encoded = base64.b64encode(program.encode("utf-16-le")).decode("ascii")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
                                 "-EncodedCommand", encoded],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise SessionError(f"Không đọc được dòng lệnh tiến trình {pid}")
        raw = json.loads(result.stdout)
        if not isinstance(raw, str) or not raw:
            raise SessionError(f"Dòng lệnh tiến trình {pid} trống")
        shell = self.c.WinDLL("shell32", use_last_error=True)
        split = shell.CommandLineToArgvW
        split.argtypes = [self.w.LPCWSTR, self.c.POINTER(self.c.c_int)]
        split.restype = self.c.POINTER(self.w.LPWSTR)
        count = self.c.c_int()
        words = split(raw, self.c.byref(count))
        if not words:
            raise self._error()
        try:
            return [words[index] for index in range(count.value)]
        finally:
            self.local_free(self.c.cast(words, self.c.c_void_p))

    def candidates(self, executable):
        c, w = self.c, self.w

        class ProcessEntry(c.Structure):
            _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD),
                        ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", c.c_size_t),
                        ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                        ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", w.LONG),
                        ("dwFlags", w.DWORD), ("szExeFile", w.WCHAR * 260)]
        snapshot = self.kernel.CreateToolhelp32Snapshot
        snapshot.argtypes, snapshot.restype = [w.DWORD, w.DWORD], w.HANDLE
        first, following = self.kernel.Process32FirstW, self.kernel.Process32NextW
        for fn in (first, following):
            fn.argtypes, fn.restype = [w.HANDLE, c.POINTER(ProcessEntry)], w.BOOL
        handle = snapshot(2, 0)
        if handle == c.c_void_p(-1).value:
            raise self._error()
        found = []
        try:
            entry = ProcessEntry()
            entry.dwSize = c.sizeof(entry)
            more = first(handle, c.byref(entry))
            while more:
                if entry.szExeFile.casefold() == Path(executable).name.casefold():
                    record = self.snapshot(entry.th32ProcessID)
                    if record and _path_key(record["executable"]) == _path_key(executable):
                        found.append(record)
                more = following(handle, c.byref(entry))
        finally:
            self.close_handle(handle)
        return found

    def _windows(self, pid):
        windows = []

        @self.enum_callback
        def collect(hwnd, _parameter):
            owner = self.w.DWORD()
            self.window_pid(hwnd, self.c.byref(owner))
            if owner.value == pid and self.visible(hwnd) and not self.get_window(hwnd, 4):
                windows.append(hwnd)
            return True
        self.c.set_last_error(0)
        if not self.enum_windows(collect, 0):
            err = self.c.get_last_error()
            if err:
                raise self.c.WinError(err)
            raise SessionError(
                "Không liệt kê được cửa sổ trên desktop hiện tại (desktop rỗng hoặc bị cách ly)"
            )
        return windows

    def has_window(self, pid):
        return bool(self._windows(pid))

    def request_close(self, expected, guard):
        pid = expected["pid"]
        with self._process(pid) as handle:
            if not handle or self._record(pid, handle) != expected or not guard():
                raise SessionError("Danh tính cửa sổ đã thay đổi; không gửi yêu cầu đóng")
            windows = self._windows(pid)
            if len(windows) != 1:
                raise SessionError("Không xác minh được đúng một cửa sổ chính để đóng bình thường")
            # Retain the process handle and recheck HWND ownership at dispatch.
            owner = self.w.DWORD()
            self.window_pid(windows[0], self.c.byref(owner))
            if owner.value != pid or not guard():
                raise SessionError("Chủ cửa sổ đã thay đổi trước khi đóng")
            if not self.post(windows[0], 0x0010, 0, 0):  # WM_CLOSE
                raise self._error()

    def launch(self, command):
        env = os.environ.copy()
        for key in ("CLAUDE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_PROJECT_DIR",
                    "CLAUDE_CODE_ENTRYPOINT"):
            env.pop(key, None)
        process = subprocess.Popen(command, env=env, cwd=str(Path(command[0]).parent),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP)
        return process.pid


class InstallSession:
    def __init__(self, paths, gui_executable, *, backend=None, timeout=75.,
                 clock=time.monotonic, sleep=time.sleep):
        self.paths = RuntimePaths(Path(paths["home"]))
        self.executable = str(gui_executable)
        self.backend = backend if backend is not None else WindowsBackend()
        self.timeout, self.clock, self.sleep = timeout, clock, sleep
        self.views, self.requested, self.events = [], [], []
        self.holds, self.attempts = [], []
        self.reopen_complete = False
        self.promoted_at = None
        self.legacy_owner = None
        self.view_commands = {}

    def accept_current_manifest(self, manifest):
        """Called only with the complete current runtime verified by install preflight."""
        from traodoi_version import version_tuple
        if (manifest and version_tuple(manifest["version"]) <= (4, 0, 9)
                and re.fullmatch(r"[0-9a-f]{64}",
                                 manifest.get("files", {}).get("TraoDoi-GUI.exe", ""))):
            self.legacy_owner = _path_key(Path(self.executable).with_name("python.exe"))

    def _view_candidates(self):
        candidates, commands = {}, {}
        for process in self.backend.candidates(self.executable):
            try:
                words = self.backend.command(process["pid"])
            except (OSError, SessionError):
                if self.backend.snapshot(process["pid"]) is None:
                    continue
                raise
            if self.backend.snapshot(process["pid"]) != process:
                raise SessionError("Tiến trình đổi trong lúc đọc dòng lệnh; giữ nguyên")
            if not words or _path_key(words[0]) != _path_key(self.executable):
                raise SessionError("Dòng lệnh không khớp executable đã kiểm")
            if len(words) >= 4 and words[1] == "--home":
                if words[3] != "view":
                    continue  # GUI.exe is also the worker/hook/bridge executable.
                if _path_key(words[2]) != _path_key(self.paths.home):
                    raise SessionError("Có view cùng bản cài dùng home khác; không đóng ngoài phạm vi")
                tail = words[4:]
                if tail and (len(tail) != 2 or tail[0] != "--project"):
                    raise SessionError("Chưa xác minh được tham số view; giữ nguyên")
                candidates[process["pid"]] = process
                commands[process["pid"]] = list(words)
            elif "view" in words[1:] or len(words) == 1:
                raise SessionError("View không có home rõ ràng; không đóng ngoài phạm vi")
        self.view_commands = commands
        return candidates

    def _event(self, name, **fields):
        self.events.append({"event": name, "at": time.time(), **fields})

    def _app(self, project):
        return json.loads(self.paths.app_file(project).read_text("utf-8"))

    def _identity_allowed(self, process):
        own = self.backend.current_identity()
        return (process["user"] == own["user"] and process["session"] == own["session"]
                and process["session"] != 0
                and _path_key(process["executable"]) == _path_key(self.executable))

    def capture(self):
        if self.backend.current_identity()["session"] == 0:
            raise SessionError("Mở Setup trong phiên desktop của người dùng, không phải phiên dịch vụ")
        candidates = self._view_candidates()
        states = []
        for path in sorted((self.paths.home / "apps").glob("*.json")):
            state = json.loads(path.read_text("utf-8"))
            if state.get("pid") in candidates and state.get("heartbeat_at", 0) > 0:
                states.append(state)
        views, seen = [], set()
        for state in states:
            process = candidates[state["pid"]]
            owner = read_project_window_owner(self.paths, state["project"])
            if (not owner or owner["pid"] != state["pid"]
                    or owner["updated_at"] < process["started_at"]
                    or state["heartbeat_at"] < process["started_at"]):
                # Historical records never populate the reopen list. A live GUI
                # still needs exactly one independently verified current owner below.
                continue
            command = self.view_commands[state["pid"]]
            recorded_executable = _path_key(owner["executable"]) if owner else None
            if (state["pid"] in seen
                    or recorded_executable not in {_path_key(self.executable), self.legacy_owner}
                    or (len(command) == 6 and _path_key(command[5]) != _path_key(state["project"]))
                    or not self._identity_allowed(process)):
                raise SessionError("Không xác minh được owner/PID/người dùng/phiên desktop của cửa sổ")
            seen.add(state["pid"])
            views.append({"owner": owner, "process": process, "channel": state["channel"],
                          "command": command})
        if seen != set(candidates):
            raise SessionError("Có cửa sổ của bản cài này chưa xác minh được project/home; giữ nguyên")
        self.views = views
        self._event("captured", views=views)
        return views

    def _matches(self, view):
        owner = read_project_window_owner(self.paths, view["owner"]["project"])
        return (owner is not None and _owner_key(owner) == _owner_key(view["owner"])
                and self.backend.snapshot(owner["pid"]) == view["process"]
                and self._app(owner["project"])["channel"] == view["channel"])

    def _wait(self, predicate, deadline, reason):
        while not predicate():
            if self.clock() >= deadline:
                raise SessionError(reason)
            self.sleep(min(.05, max(0., deadline - self.clock())))

    def _gone(self, view):
        try:
            return self.backend.snapshot(view["process"]["pid"]) != view["process"]
        except OSError as exc:
            # QueryFullProcessImageName can fail during exit even after WM_CLOSE.
            # Keep waiting for positive exit evidence under the existing deadline.
            if getattr(exc, "winerror", None) in (5, 31):
                return False
            raise

    def _drain(self, deadline):
        while True:
            holder = session_lock(self.paths, "telegram-worker")
            if holder:
                self.holds.append(holder)
                self._event("worker_drained")
                return
            if self.clock() >= deadline:
                raise SessionError("Hết thời hạn chờ Telegram nhả khóa; chưa thay runtime")
            self.sleep(min(.05, max(0., deadline - self.clock())))

    def close_and_drain(self):
        deadline = self.clock() + self.timeout
        for view in self.views:
            if (not self._matches(view)
                    or self.backend.command(view["process"]["pid"]) != view["command"]):
                raise SessionError("Owner hoặc thời điểm sinh tiến trình vừa thay đổi; không đóng")
            self.backend.request_close(view["process"], lambda v=view: self._matches(v))
            self.requested.append(view)
            self._event("close_requested", pid=view["process"]["pid"])
        self._wait(lambda: all(self._gone(v) for v in self.requested), deadline,
                   "Hết thời hạn chờ cửa sổ đóng bình thường; chưa thay runtime")
        for view in self.requested:
            holder = project_window_lock(self.paths, view["owner"]["project"])
            if holder is None:
                raise SessionError("Có cửa sổ khác vừa nhận dự án; chưa thay runtime")
            self.holds.append(holder)
        self._drain(deadline)
        self.assert_quiet()

    def assert_quiet(self):
        if self._view_candidates():
            raise SessionError("Có cửa sổ mới hoặc thay đổi tiến trình; chưa thay runtime")

    def release(self):
        while self.holds:
            self.holds.pop().close()

    def _channel_allowed(self, project, previous, observed):
        if observed == previous:
            return True
        # A newly opened view uses the existing Open filter, even if the old
        # window was reading closed work. Match its actual default selection;
        # never rewrite a binding, cursor, work item, or the view's selection.
        from traodoi import fold
        expected = ""
        for path in sorted((self.paths.home / "threads").glob("*.jsonl"), reverse=True):
            state = fold(_channel_events(self.paths, path.stem))
            if state.get("project") == canonical_project(project) and state.get("status") != "closed":
                expected = path.stem
                break
        if observed != expected:
            return False
        if not any(e.get("event") == "default_channel_selected" and e.get("project") == project
                   and e.get("previous") == previous and e.get("channel") == observed
                   for e in self.events):
            self._event("default_channel_selected", project=project, previous=previous, channel=observed)
        return True

    def _ready(self, attempt):
        process = self.backend.snapshot(attempt["pid"])
        if not process:
            return False
        if not self._identity_allowed(process):
            raise SessionError("Cửa sổ mới chạy sai executable/người dùng/phiên desktop")
        if self.promoted_at is not None and process["started_at"] < self.promoted_at:
            raise SessionError("Cửa sổ đã khởi chạy trước khi thay runtime; chưa xác minh bản mới")
        if attempt["process"] is None:
            attempt["process"] = process
        elif process != attempt["process"]:
            raise SessionError("PID cửa sổ mới đã bị thay thế")
        if not attempt["project"]:
            return self.backend.has_window(attempt["pid"])
        owner = read_project_window_owner(self.paths, attempt["project"])
        state = self._app(attempt["project"])
        return (owner is not None and owner["pid"] == attempt["pid"]
                and state["pid"] == attempt["pid"]
                and _path_key(owner["executable"]) == _path_key(self.executable)
                and state["heartbeat_at"] >= attempt["at"] - 1
                and self._channel_allowed(attempt["project"], attempt["channel"], state["channel"]))

    def reopen(self, executable, fresh=False, *, _targets=None):
        self.release()
        self.executable = str(executable)
        if self.reopen_complete:
            return
        if self.attempts:
            raise SessionError("Đã thử mở cửa sổ; không tự khởi chạy lặp khi chưa xác minh")
        targets = self.views if _targets is None else _targets
        launches = [(v["owner"]["project"], v["channel"]) for v in targets]
        if not launches and fresh:
            launches = [(None, None)]
        for project, channel in launches:
            if project:
                existing = read_project_window_owner(self.paths, project)
                live = self.backend.snapshot(existing["pid"]) if existing else None
                if live:
                    state = self._app(project)
                    if (not self._identity_allowed(live) or state["pid"] != live["pid"]
                            or _path_key(existing["executable"]) != _path_key(self.executable)
                            or (self.promoted_at is not None and live["started_at"] < self.promoted_at)
                            or not 0 <= time.time() - state["heartbeat_at"] <= 30
                            or not self._channel_allowed(project, channel, state["channel"])):
                        raise SessionError("Cửa sổ thay thế chưa khớp dự án/runtime/heartbeat; giữ nguyên")
                    # Never steal a project back from a user-opened replacement.
                    self._event("existing_view_preserved", project=project)
                    continue
            command = [self.executable, "--home", str(self.paths.home), "view"]
            if project:
                command += ["--project", project]
            attempt = {"pid": None, "project": project, "channel": channel,
                       "process": None, "at": time.time()}
            self.attempts.append(attempt)
            attempt["pid"] = self.backend.launch(command)
            attempt["process"] = self.backend.snapshot(attempt["pid"])
            self._event("launched", project=project, pid=attempt["pid"])
        deadline = self.clock() + min(20., self.timeout)
        self._wait(lambda: all(self._ready(a) for a in self.attempts), deadline,
                   "Không xác minh được cửa sổ mới và heartbeat trong thời hạn")
        self.reopen_complete = True
        self._event("reopened", chooser=bool(fresh and not targets), processes=self.attempts)

    def restore_closed(self, executable):
        self.promoted_at = None
        targets = [view for view in self.requested if self._gone(view)]
        self.reopen(executable, _targets=targets)

    def close_reopened(self):
        self.release()
        deadline = self.clock() + self.timeout
        for attempt in self.attempts:
            if attempt["pid"] is None:
                continue
            process = self.backend.snapshot(attempt["pid"])
            if not process:
                continue
            if attempt["process"] is None:
                # A startup with no recorded identity cannot later authorize closing a PID.
                raise SessionError("Chưa xác minh danh tính cửa sổ mới; giữ runtime để kiểm tra")
            if process != attempt["process"]:
                raise SessionError("Tiến trình mới đã đổi; không đóng để rollback")
            self.backend.request_close(process, lambda p=process: self.backend.snapshot(p["pid"]) == p)
        self._wait(lambda: all(a["pid"] is None or not (live := self.backend.snapshot(a["pid"]))
                              or live != a["process"]
                              for a in self.attempts), deadline,
                   "Cửa sổ mới chưa đóng; không đổi runtime để rollback")
        self._drain(deadline)
        self.attempts = []
        self.reopen_complete = False

    def save_evidence(self, path):
        Path(path).write_text(json.dumps({"events": self.events}, ensure_ascii=False,
                                        indent=2) + "\n", encoding="utf-8")
