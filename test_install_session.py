"""Installer lifecycle tests: real bridge records/locks, fake OS process boundary."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from traodoi_bridge import (RuntimePaths, clear_project_window_owner, session_lock,
                           touch_app, write_project_window_owner)
from traodoi_install_session import InstallSession, SessionError, WindowsBackend


class FakeDesktop:
    def __init__(self, paths, executable):
        self.paths, self.executable = paths, str(executable)
        self.processes = {}
        self.commands = {}
        self.closed = []
        self.launched = []
        self.next_pid = 500
        self.close_works = True

    def current_identity(self):
        return {"user": "test-user", "session": 3}

    def snapshot(self, pid):
        return copy.deepcopy(self.processes.get(pid))

    def candidates(self, executable):
        return [copy.deepcopy(p) for p in self.processes.values()
                if p["executable"] == str(executable)]

    def command(self, pid):
        return self.commands[pid]

    def add_view(self, project, pid=400, instance="view-before", channel="test-channel"):
        process = {"pid": pid, "executable": self.executable,
                   "birth": str(pid) + "-birth", "started_at": 10.,
                   "user": "test-user", "session": 3}
        self.processes[pid] = process
        self.commands[pid] = [self.executable, "--home", str(self.paths.home),
                              "view", "--project", str(project)]
        touch_app(self.paths, project, channel, pid=pid, now=time.time())
        write_project_window_owner(self.paths, project, instance_id=instance,
                                   pid=pid, executable=self.executable)
        return process

    def request_close(self, expected, guard):
        if self.snapshot(expected["pid"]) != expected or not guard():
            raise SessionError("identity changed")
        self.closed.append(expected["pid"])
        if self.close_works:
            del self.processes[expected["pid"]]
            for file in (self.paths.home / "apps").glob("*.json"):
                state = json.loads(file.read_text("utf-8"))
                if state["pid"] == expected["pid"]:
                    owner_path = self.paths.window_owner_file(state["project"])
                    owner = json.loads(owner_path.read_text("utf-8"))
                    clear_project_window_owner(self.paths, state["project"],
                                               instance_id=owner["instance_id"])
                    touch_app(self.paths, state["project"], state["channel"],
                              pid=expected["pid"], now=0)

    def launch(self, command):
        self.launched.append(list(command))
        self.next_pid += 1
        project = command[command.index("--project") + 1] if "--project" in command else None
        self.executable = command[0]
        if project:
            process = self.add_view(project, self.next_pid, "new-" + str(self.next_pid))
            process["started_at"] = time.time()
        else:
            self.processes[self.next_pid] = {
                "pid": self.next_pid, "executable": self.executable,
                "birth": "chooser", "started_at": time.time(),
                "user": "test-user", "session": 3}
        return self.next_pid

    def has_window(self, pid):
        return pid in self.processes


class InstallSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.paths = RuntimePaths(root / "home")
        self.project = root / "Dự án có dấu"
        self.project.mkdir()
        self.executable = root / "app" / "TraoDoi-GUI.exe"
        self.backend = FakeDesktop(self.paths, self.executable)
        self.backend.add_view(self.project)
        self.tick = 0.

        def sleep(seconds):
            self.tick += seconds
        self.session = InstallSession({"home": self.paths.home}, self.executable,
                                      backend=self.backend, timeout=.2,
                                      clock=lambda: self.tick, sleep=sleep)
        self.addCleanup(self.session.release)

    def test_owner_changed_after_capture_is_not_closed(self):
        self.session.capture()
        write_project_window_owner(self.paths, self.project, instance_id="replacement",
                                   pid=400, executable=str(self.executable))
        with self.assertRaises(SessionError):
            self.session.close_and_drain()
        self.assertEqual([], self.backend.closed)
        self.assertEqual([], self.backend.launched)

    def test_reused_pid_with_new_birth_is_not_closed(self):
        self.session.capture()
        self.backend.processes[400]["birth"] = "different-birth"
        with self.assertRaises(SessionError):
            self.session.close_and_drain()
        self.assertEqual([], self.backend.closed)

    def test_owner_timestamp_before_process_birth_is_not_accepted_with_grace(self):
        write_project_window_owner(self.paths, self.project, instance_id="too-old",
                                   pid=400, executable=str(self.executable), now=9.9)
        with self.assertRaises(SessionError):
            self.session.capture()
        self.assertEqual([], self.backend.closed)

    def test_foreign_session_is_refused_before_close(self):
        self.backend.processes[400]["session"] = 9
        with self.assertRaises(SessionError):
            self.session.capture()
        self.assertEqual([], self.backend.closed)

    def test_gui_without_matching_owner_record_is_refused(self):
        self.paths.window_owner_file(self.project).unlink()
        with self.assertRaises(SessionError):
            self.session.capture()
        self.assertEqual([], self.backend.closed)

    def test_telegram_worker_using_gui_executable_is_never_closed_as_a_view(self):
        worker = dict(self.backend.processes[400], pid=401, birth="worker-birth")
        self.backend.processes[401] = worker
        self.backend.commands[401] = [str(self.executable), "--home", str(self.paths.home),
                                      "telegram-worker"]
        self.session.capture()
        self.session.close_and_drain()
        self.assertEqual([400], self.backend.closed)
        self.assertEqual(worker, self.backend.processes[401])

    def test_verified_legacy_owner_alias_requires_exact_actual_view_command(self):
        alias = str(self.executable.with_name("python.exe"))
        write_project_window_owner(self.paths, self.project, instance_id="legacy",
                                   pid=400, executable=alias)
        with self.assertRaises(SessionError):
            self.session.capture()
        self.session.accept_current_manifest({"version": "4.0.9", "files": {
            "TraoDoi-GUI.exe": "a" * 64}})
        self.session.capture()
        self.backend.commands[400][-1] = str(self.project.parent)
        with self.assertRaises(SessionError):
            self.session.close_and_drain()
        self.assertEqual([], self.backend.closed)

    def test_different_home_view_is_not_closed(self):
        self.backend.commands[400][2] = str(self.project / "different-home")
        with self.assertRaises(SessionError):
            self.session.capture()
        self.assertEqual([], self.backend.closed)

    def test_stale_records_do_not_reopen_absent_views(self):
        self.backend.processes.clear()
        self.assertEqual([], self.session.capture())
        self.session.close_and_drain()
        self.session.restore_closed(self.executable)
        self.assertEqual([], self.backend.closed)
        self.assertEqual([], self.backend.launched)

    def test_stale_record_for_reused_pid_does_not_hide_the_actual_view(self):
        old_project = self.project.parent / "Old project"
        old_project.mkdir()
        touch_app(self.paths, old_project, "old-channel", pid=400, now=5.)
        write_project_window_owner(self.paths, old_project, instance_id="old-owner",
                                   pid=400, executable=str(self.executable), now=5.)
        (self.paths.home / "window_owners" / ".ignored.json.abc.tmp").write_bytes(b"")
        views = self.session.capture()
        self.assertEqual(1, len(views))
        self.assertEqual(os.path.normcase(str(self.project)), views[0]["owner"]["project"])

    def test_compiled_view_records_actual_image_not_nuitka_python_alias(self):
        import traodoi
        actual = str(self.executable)
        with patch.dict(traodoi.__dict__, {"__compiled__": object()}), patch.object(
                traodoi, "process_image_path", return_value=actual), patch.object(
                sys, "executable", str(self.executable.with_name("python.exe"))):
            self.assertEqual(actual, traodoi.view_process_image())

    def test_live_worker_lock_blocks_promotion_without_deleting_it(self):
        holder = session_lock(self.paths, "telegram-worker")
        self.addCleanup(holder.close)
        before_locks = set((self.paths.home / "locks").iterdir())
        self.session.capture()
        with self.assertRaisesRegex(SessionError, "(?i)telegram|thời hạn"):
            self.session.close_and_drain()
        self.assertEqual([400], self.backend.closed)
        self.assertTrue(before_locks.issubset(set((self.paths.home / "locks").iterdir())))
        self.assertIsNone(session_lock(self.paths, "telegram-worker"))
        self.session.restore_closed(self.executable)
        self.assertEqual(1, len(self.backend.launched))

    def test_unresponsive_view_is_not_killed_or_duplicated(self):
        self.backend.close_works = False
        self.session.capture()
        with self.assertRaises(SessionError):
            self.session.close_and_drain()
        self.session.restore_closed(self.executable)
        self.assertIsNotNone(self.backend.snapshot(400))
        self.assertEqual([], self.backend.launched)

    def test_wm_close_waits_through_transient_image_query_failures(self):
        original = self.backend.snapshot
        ending_errors = iter((5, 31))
        seen = []

        def transient(pid):
            if pid in self.backend.closed:
                code = next(ending_errors, None)
                if code is not None:
                    error = OSError("fixture exiting process no longer has an image")
                    error.winerror = code
                    seen.append(code)
                    raise error
            return original(pid)

        self.session.capture()
        with patch.object(self.backend, "snapshot", side_effect=transient):
            self.session.close_and_drain()
        self.assertEqual([5, 31], seen)
        self.assertEqual([400], self.backend.closed)
        self.assertTrue(any(event["event"] == "worker_drained" for event in self.session.events))

    def test_persistent_image_access_denial_still_prevents_promotion(self):
        original = self.backend.snapshot

        def denied(pid):
            if pid in self.backend.closed:
                error = PermissionError("fixture process still cannot be verified")
                error.winerror = 5
                raise error
            return original(pid)

        self.session.capture()
        with patch.object(self.backend, "snapshot", side_effect=denied):
            with self.assertRaisesRegex(SessionError, "Hết thời hạn chờ cửa sổ"):
                self.session.close_and_drain()
        self.assertFalse(any(event["event"] == "worker_drained" for event in self.session.events))

    def test_drained_upgrade_reopens_same_project_once_and_preserves_binding(self):
        before = (self.paths.home / "bindings.json").read_bytes()
        self.session.capture()
        self.session.close_and_drain()
        self.session.assert_quiet()
        self.session.reopen(self.executable)
        self.session.reopen(self.executable)
        self.assertEqual(1, len(self.backend.launched))
        self.assertEqual([str(self.executable), "--home", str(self.paths.home),
                          "view", "--project", os.path.normcase(str(self.project))],
                         self.backend.launched[0])
        self.assertEqual(before, (self.paths.home / "bindings.json").read_bytes())

    def test_new_view_appearing_during_drain_prevents_promotion(self):
        self.session.capture()
        self.session.close_and_drain()
        other = self.project.parent / "another"
        other.mkdir()
        self.backend.add_view(other, 401, "unplanned")
        with self.assertRaises(SessionError):
            self.session.assert_quiet()

    def _write_channel(self, name, project, *, closed=False):
        directory = self.paths.home / "threads"
        directory.mkdir(exist_ok=True)
        records = [{"kind": "meta", "id": name,
                    "project": os.path.normcase(str(project))}]
        if closed:
            records.append({"kind": "meta_update", "status": "closed"})
        (directory / (name + ".jsonl")).write_text(
            "\n".join(json.dumps(item) for item in records) + "\n", encoding="utf-8")

    def _reopen_on_channel(self, old_channel, new_channel):
        touch_app(self.paths, self.project, old_channel, pid=400, now=time.time())
        self.session.capture()
        self.session.close_and_drain()
        launch = self.backend.launch

        def choose_default(command):
            pid = launch(command)
            touch_app(self.paths, self.project, new_channel, pid=pid, now=time.time())
            return pid
        self.backend.launch = choose_default
        self.session.reopen(self.executable)

    def test_closed_selection_reopens_on_actual_default_open_channel(self):
        self._write_channel("closed-item", self.project, closed=True)
        self._write_channel("open-item", self.project)
        before = self.paths.bindings_file.read_bytes()
        self._reopen_on_channel("closed-item", "open-item")
        self.assertTrue(self.session.reopen_complete)
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        self.assertTrue(all(self.session._ready(a) for a in self.session.attempts))
        events = [e for e in self.session.events if e["event"] == "default_channel_selected"]
        self.assertEqual(1, len(events))
        self.assertEqual("closed-item", events[0]["previous"])
        self.assertEqual("open-item", events[0]["channel"])

    def test_closed_selection_with_no_open_work_reopens_on_empty_channel(self):
        self._write_channel("closed-item", self.project, closed=True)
        self._reopen_on_channel("closed-item", "")
        self.assertTrue(self.session.reopen_complete)
        self.assertEqual(1, len(self.backend.launched))

    def test_reopen_rejects_a_channel_belonging_to_another_project(self):
        self._write_channel("foreign-item", self.project.parent / "Foreign")
        with self.assertRaises(SessionError):
            self._reopen_on_channel("closed-item", "foreign-item")

    def test_reopen_rejects_empty_channel_while_project_has_open_work(self):
        self._write_channel("open-item", self.project)
        with self.assertRaises(SessionError):
            self._reopen_on_channel("closed-item", "")

    def test_reopen_rejects_an_unrelated_closed_selection_in_same_project(self):
        self._write_channel("other-closed", self.project, closed=True)
        with self.assertRaises(SessionError):
            self._reopen_on_channel("closed-item", "other-closed")

    def test_failed_reopen_does_not_launch_a_second_process(self):
        self.session.capture()
        self.session.close_and_drain()

        def launch_without_heartbeat(command):
            self.backend.launched.append(list(command))
            return 700
        self.backend.launch = launch_without_heartbeat
        with self.assertRaises(SessionError):
            self.session.reopen(self.executable)
        with self.assertRaises(SessionError):
            self.session.reopen(self.executable)
        self.assertEqual(1, len(self.backend.launched))

    @unittest.skipUnless(os.name == "nt", "Windows native adapter")
    def test_native_snapshot_reads_actual_process_identity(self):
        backend = WindowsBackend()
        observed = backend.snapshot(os.getpid())
        self.assertEqual(os.getpid(), observed["pid"])
        self.assertTrue(Path(observed["executable"]).is_file())
        self.assertGreater(observed["started_at"], 0)
        self.assertLessEqual(observed["started_at"], time.time())
        self.assertEqual(backend.current_identity()["user"], observed["user"])
        self.assertEqual(backend.current_identity()["session"], observed["session"])

    @unittest.skipUnless(os.name == "nt", "Windows native adapter")
    def test_windows_enum_clears_stale_lasterror_and_distinguishes_real_winerror(self):
        backend = WindowsBackend()
        backend.c.set_last_error(122)
        with patch.object(backend, "enum_windows", return_value=0):
            with self.assertRaises(SessionError):
                backend._windows(os.getpid())

        def fake_enum_denied(_callback, _param):
            backend.c.set_last_error(5)
            return 0

        with patch.object(backend, "enum_windows", side_effect=fake_enum_denied):
            with self.assertRaises(OSError) as ctx:
                backend._windows(os.getpid())
        self.assertEqual(5, ctx.exception.winerror)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("TRAODOI_NATIVE_INSTALL_TESTS") == "1",
                         "explicit isolated native Tk close test")
    def test_native_wm_close_runs_tk_cleanup_instead_of_terminating_process(self):
        ready = Path(self.temp.name) / "native-ready"
        closed = Path(self.temp.name) / "native-closed"
        script = r'''
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import os
import json
import tkinter as tk
root = tk.Tk()
root.withdraw()
root.geometry("120x40+30000+30000")
root.title("TraoDoi isolated installer close fixture")
root.update_idletasks()
user = ctypes.WinDLL("user32", use_last_error=True)
user.GetParent.argtypes, user.GetParent.restype = [wintypes.HWND], wintypes.HWND
user.GetWindowLongW.argtypes, user.GetWindowLongW.restype = [wintypes.HWND, ctypes.c_int], wintypes.LONG
user.SetWindowLongW.argtypes, user.SetWindowLongW.restype = [wintypes.HWND, ctypes.c_int, wintypes.LONG], wintypes.LONG
hwnd = user.GetParent(root.winfo_id())
user.SetWindowLongW(hwnd, -20, user.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80)
def close():
    Path(sys.argv[2]).write_text("Tk normal close completed", encoding="utf-8")
    root.destroy()
root.protocol("WM_DELETE_WINDOW", close)
root.deiconify()
root.after(50, lambda: Path(sys.argv[1]).write_text(json.dumps({"pid": os.getpid(),
    "mapped": root.winfo_ismapped(), "viewable": root.winfo_viewable()}), encoding="utf-8"))
root.mainloop()
'''
        # The Windows venv launcher has a different PID from its Tk child.
        # Use the base interpreter so the fixture has the same one-image contract as Nuitka.
        child = subprocess.Popen([getattr(sys, "_base_executable", sys.executable),
                                  "-B", "-c", script, str(ready), str(closed)],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(ready.exists(), "isolated Tk fixture did not become ready")
            self.assertEqual(child.pid, json.loads(ready.read_text("utf-8"))["pid"],
                             "test interpreter launcher spawned a separate Tk process")
            backend = WindowsBackend()
            expected = backend.snapshot(child.pid)
            observed_windows = []

            @backend.enum_callback
            def describe(hwnd, _parameter):
                pid = backend.w.DWORD()
                backend.window_pid(hwnd, backend.c.byref(pid))
                if pid.value == child.pid:
                    owner = backend.get_window(hwnd, 4)
                    observed_windows.append({"hwnd": hwnd, "visible": bool(backend.visible(hwnd)),
                                             "owner": owner,
                                             "owner_visible": bool(owner and backend.visible(owner))})
                return True
            backend.enum_windows(describe, 0)
            self.assertTrue(backend.has_window(child.pid), json.dumps(observed_windows))
            backend.request_close(expected, lambda: backend.snapshot(child.pid) == expected)
            _out, error = child.communicate(timeout=10)
            self.assertEqual(0, child.returncode, error.decode("utf-8", "replace"))
            self.assertEqual("Tk normal close completed", closed.read_text("utf-8"))
        finally:
            if child.poll() is None:
                child.terminate()  # Cleanup only this test-created child, never a product process.
                child.wait(timeout=10)
            if child.stderr:
                child.stderr.close()


if __name__ == "__main__":
    unittest.main()
