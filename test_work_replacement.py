"""Failed GUI replacements preserve exact history and already granted reviews."""
import argparse
import ast
import traodoi_view_ui
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import traodoi
from traodoi_review import review_pending


class Widget:
    def __init__(self, text="", state="normal"):
        self.text, self.state = text, state
    def get(self, *args): return self.text
    def set(self, value): self.text = value
    def cget(self, key): return self.state
    def configure(self, **kw): self.state = kw.get("state", self.state)
    def update_idletasks(self): pass
    def delete(self, *args): self.text = ""
    def insert(self, position, text): self.text += text


class WorkReplacementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "history"
        self.project = Path(self.temp.name) / "project"
        self.project.mkdir()
        self.previous_bus = traodoi.BUS
        self.addCleanup(traodoi._set_bus, self.previous_bus)
        traodoi._set_bus(str(self.home))
        traodoi._EVENTS_CACHE.clear()
        if hasattr(traodoi, "get_demo_trial"):
            from test_demo_helpers import FakeTrial
            self.enterContext(patch("traodoi_demo_windows.WindowsTrialIO",
                side_effect=AssertionError("production trial IO forbidden")))
            self.enterContext(patch.object(traodoi, "get_demo_trial", return_value=FakeTrial()))
        self.enterContext(redirect_stdout(io.StringIO()))

    def create(self, name):
        traodoi.cmd_new(self.new_args(name))
        return Path(traodoi._thread_path(name))

    def new_args(self, name):
        return argparse.Namespace(title=name, sender="user", id=name, max_rounds=3,
            decider="user", debate=False, text="fixture", file=None,
            project=str(self.project), from_gui=True)

    def review_args(self):
        return argparse.Namespace(thread="old", sender="claude", status="done",
            decision_index=2, review=True, text="concurrent authorized review", file=None)

    def scene(self, action):
        if action == "reopen":
            self.create("target")
            traodoi.cmd_close(argparse.Namespace(thread="target", by="user"))
        old = self.create("old")
        traodoi.cmd_decide(argparse.Namespace(thread="old", by="user", assignee="codex",
            text="fixture decision", file=None))
        traodoi.cmd_report(argparse.Namespace(thread="old", sender="codex", status="done",
            decision_index=2, review=False, text="fixture completion", file=None))
        self.assertIsNotNone(review_pending(traodoi._read_events("old"), "claude"))
        state = dict(project=str(self.project), current="old" if action == "new" else "target",
                     pending_new=action == "new", ids=[], sig=None, agy_auto_enable_busy=False)
        draft, message = Widget("replacement draft"), Widget()
        tree = ast.parse(Path(traodoi.__file__).read_text(encoding="utf-8-sig"))
        view = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "cmd_view")
        name = "send_say" if action == "new" else "reopen_item"
        selected = [n for n in view.body if isinstance(n, ast.FunctionDef)
                    and n.name in (name, "restore_say_draft", "_prepare_and_start_desktop_new", "begin_desktop_new", "desktop_answer")]
        from traodoi_launch_dispatch import DesktopLaunchWorkflow,DESKTOP_LAUNCH_MODES
        env = dict(traodoi.__dict__, colors=traodoi_view_ui.palette("light"),
            BUS=str(self.home),
            discussion_audit=SimpleNamespace(level=lambda:1,reset=lambda:None,auto_start=lambda:None,force_start=lambda:None),
            desktop_launch=DesktopLaunchWorkflow(traodoi),DESKTOP_LAUNCH_MODES=DESKTOP_LAUNCH_MODES,
            desktop_mode=Widget('Phiên hiện tại'),desktop_controls=lambda *_:None,
            agy_auto_stop_btn=Widget(),
            launch_auto=SimpleNamespace(value=lambda:None,reset=lambda:None,set=lambda on:None),
            listbox=SimpleNamespace(selection_clear=lambda *_:None),
            state_ref=state, say=draft, chat_msg=Widget(),
            chat_attachments=SimpleNamespace(
                records=lambda: [], clear=lambda: None, set_enabled=lambda enabled: None),
            chat_msg_var=message, msg_var=message, filter_mode=Widget(), root=object(),
            messagebox=SimpleNamespace(askyesno=lambda *a, **kw: True))
        exec(compile(ast.Module(body=selected, type_ignores=[]), traodoi.__file__, "exec"), env)
        before = {p.name: p.read_bytes() for p in (self.home / "threads").glob("*.jsonl")}
        return before, draft, message, env[name]

    def assert_restored(self, before):
        self.assertEqual(before, {p.name: p.read_bytes()
                         for p in (self.home / "threads").glob("*.jsonl")})
        self.assertIsNotNone(review_pending(traodoi._read_events("old"), "claude"))
        self.assertEqual(["old"], traodoi.active_thread_ids(self.project))
        self.assertEqual(0, traodoi.cmd_report(self.review_args()))

    def close_output_failure(self, action):
        before, draft, message, run = self.scene(action)
        real_print = print
        def broken_print(*args, **kw):
            if args and str(args[0]).startswith("Đã đóng việc old;"):
                raise OSError("fixture close output failure")
            return real_print(*args, **kw)
        with patch("builtins.print", side_effect=broken_print):
            run()
        self.assertIn("fixture close output failure", message.text)
        if action == "new": self.assertEqual("replacement draft", draft.text)
        self.assert_restored(before)

    def test_new_close_output_failure_preserves_review_and_exact_bytes(self):
        self.close_output_failure("new")

    def test_reopen_close_output_failure_preserves_both_histories(self):
        self.close_output_failure("reopen")

    def test_encoding_output_failure_restores_gui_draft_and_review(self):
        before, draft, message, run = self.scene("new")
        real_print = print
        def broken_print(*args, **kw):
            if args and str(args[0]).startswith("Đã đóng việc old;"):
                raise UnicodeEncodeError("ascii", "Đ", 0, 1, "fixture output encoding")
            return real_print(*args, **kw)
        with patch("builtins.print", side_effect=broken_print): run()
        self.assertIn("fixture output encoding", message.text)
        self.assertEqual("replacement draft", draft.text)
        self.assert_restored(before)

    def test_closed_output_stream_is_presented_and_both_histories_restored(self):
        before, unused, message, run = self.scene("reopen")
        real_print = print
        def broken_print(*args, **kw):
            if args and str(args[0]).startswith("Đã mở lại việc target."):
                raise ValueError("I/O operation on closed file")
            return real_print(*args, **kw)
        with patch("builtins.print", side_effect=broken_print): run()
        self.assertIn("I/O operation on closed file", message.text)
        self.assert_restored(before)

    def target_failure(self, action):
        before, draft, message, run = self.scene(action)
        real_append = traodoi._append
        def broken_append(path, event):
            real_append(path, event)
            if Path(path).name != "old.jsonl" and event.get("kind") in ("message", "meta_update"):
                raise OSError("fixture target write failure")
        with patch.object(traodoi, "_append", side_effect=broken_append):
            run()
        self.assertIn("fixture target write failure", message.text)
        self.assert_restored(before)

    def test_partial_new_target_is_removed_and_old_review_survives(self):
        self.target_failure("new")

    def test_partial_reopen_target_is_restored_and_old_review_survives(self):
        self.target_failure("reopen")

    def test_successful_replacement_cancels_old_review(self):
        self.scene("new")[3]()
        self.assertEqual("closed", traodoi.fold(traodoi._read_events("old"))["status"])
        self.assertIsNone(review_pending(traodoi._read_events("old"), "claude"))
        self.assertEqual(1, len(traodoi.active_thread_ids(self.project)))

    def test_explicit_close_then_reopen_still_cancels_old_review(self):
        self.scene("new")
        traodoi.cmd_close(argparse.Namespace(thread="old", by="user"))
        traodoi.cmd_reopen(argparse.Namespace(thread="old", by="user"))
        self.assertIsNone(review_pending(traodoi._read_events("old"), "claude"))

    def test_target_collision_does_not_change_old_history(self):
        before, unused, message, run = self.scene("new")
        with self.assertRaises(SystemExit):
            traodoi.cmd_new(self.new_args("old"), replacing=("old",))
        self.assert_restored(before)

    def test_exclusive_creation_never_removes_an_unowned_target(self):
        before, unused, message, run = self.scene("new")
        target = Path(traodoi._thread_path("raced"))
        real_open = Path.open
        def raced_open(path, mode="r", *args, **kw):
            if path == target and mode == "xb":
                with real_open(path, "wb") as handle: handle.write(b"unrelated bytes")
            return real_open(path, mode, *args, **kw)
        with patch.object(Path, "open", raced_open), self.assertRaises(FileExistsError):
            traodoi.cmd_new(self.new_args("raced"), replacing=("old",))
        self.assertEqual(b"unrelated bytes", target.read_bytes())
        self.assertEqual(before["old.jsonl"], Path(traodoi._thread_path("old")).read_bytes())
        self.assertIsNotNone(review_pending(traodoi._read_events("old"), "claude"))

    def test_rollback_failure_attempts_other_restores_and_keeps_recovery_offsets(self):
        before, unused, message, run = self.scene("reopen")
        real_open, real_append = Path.open, traodoi._append
        class BrokenRollback:
            def __init__(self, handle): self.handle = handle
            def __enter__(self): return self
            def __exit__(self, *args): self.handle.close()
            def fileno(self): return self.handle.fileno()
            def truncate(self, size): raise OSError("fixture rollback failure")
        def opened(path, mode="r", *args, **kw):
            handle = real_open(path, mode, *args, **kw)
            return BrokenRollback(handle) if path.name == "old.jsonl" and mode == "r+b" else handle
        def append(path, event):
            real_append(path, event)
            if Path(path).name == "target.jsonl" and event.get("status") == "open":
                raise OSError("fixture original failure")
        with patch.object(Path, "open", opened), patch.object(traodoi, "_append", side_effect=append):
            run()
        self.assertIn("fixture original failure", message.text)
        self.assertIn("fixture rollback failure", message.text)
        self.assertEqual(before["target.jsonl"], Path(traodoi._thread_path("target")).read_bytes())
        records = list(self.home.glob("replacement-recovery-*.json"))
        self.assertEqual(1, len(records))
        recovery = json.loads(records[0].read_text(encoding="utf-8"))
        self.assertEqual(len(before["old.jsonl"]),
                         recovery["original_sizes"][str(Path(traodoi._thread_path("old")))])

    def test_project_lock_prevents_two_simultaneous_new_works(self):
        traodoi._ensure_dirs()
        gate = Path(self.temp.name) / "start"
        code = ("import argparse, pathlib, sys, time, traodoi\n"
                "traodoi._set_bus(sys.argv[1])\n"
                "if hasattr(traodoi, 'get_demo_trial'):\n"
                " from test_demo_helpers import FakeTrial\n"
                " traodoi.get_demo_trial = lambda: FakeTrial()\n"
                "gate=pathlib.Path(sys.argv[4]); pathlib.Path(sys.argv[5]).touch()\n"
                "while not gate.exists(): time.sleep(.01)\n"
                "traodoi.cmd_new(argparse.Namespace(title='fixture',sender='user',id=sys.argv[3],"
                "max_rounds=3,decider='user',debate=False,text='fixture',file=None,"
                "project=sys.argv[2],from_gui=True))\n")
        children = []
        try:
            for name in ("first", "second"):
                ready = Path(self.temp.name) / name
                children.append(subprocess.Popen([sys.executable, "-c", code, str(self.home),
                    str(self.project), name, str(gate), str(ready)], cwd=Path(traodoi.__file__).parent,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE))
            import time
            deadline = time.monotonic() + 3
            while not all((Path(self.temp.name) / n).exists() for n in ("first", "second")):
                if time.monotonic() >= deadline: self.fail("new-work children failed to start")
                time.sleep(.01)
            gate.touch()
            results = [(p.communicate(timeout=10), p.returncode) for p in children]
            self.assertEqual([0, 1], sorted(code for _, code in results), results)
            self.assertEqual(1, len(traodoi.active_thread_ids(self.project)))
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.communicate()

    def test_concurrent_review_waits_and_is_saved_after_rollback(self):
        before, unused, message, run = self.scene("new")
        ready = Path(self.temp.name) / "review-started"
        child = None
        real_append = traodoi._append
        code = ("import argparse, pathlib, sys, traodoi, traodoi_bridge\n"
                "traodoi._set_bus(sys.argv[1])\n"
                "real_lock=traodoi.session_lock\n"
                "def observed_lock(paths, key):\n"
                " holder=real_lock(paths, key)\n"
                " if holder is None and ('thread-write:' in key or 'app-state:' in key): pathlib.Path(sys.argv[2]).touch()\n"
                " return holder\n"
                "traodoi.session_lock=traodoi_bridge.session_lock=observed_lock\n"
                "traodoi.cmd_report(argparse.Namespace(thread='old',sender='claude',"
                "status='done',decision_index=2,review=True,text='concurrent',file=None))")
        def interrupted_append(path, event):
            nonlocal child
            real_append(path, event)
            if Path(path).name == "old.jsonl" and event.get("status") == "closed":
                child = subprocess.Popen([sys.executable, "-c", code, str(self.home), str(ready)],
                    cwd=Path(traodoi.__file__).parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                import time
                deadline = time.monotonic() + 3
                while not ready.exists() and time.monotonic() < deadline: time.sleep(.01)
                self.assertTrue(ready.exists(), "review child did not wait on the actual shared project/history lock")
                self.assertIsNone(child.poll(), "review must wait for old history lock")
                raise OSError("fixture interrupted replacement")
        try:
            with patch.object(traodoi, "_append", side_effect=interrupted_append): run()
            self.assertIsNotNone(child)
            out, err = child.communicate(timeout=10)
            self.assertEqual(0, child.returncode, (out + err).decode("utf-8", "replace"))
            saved = Path(traodoi._thread_path("old")).read_bytes()
            self.assertTrue(saved.startswith(before["old.jsonl"]))
            added = saved[len(before["old.jsonl"]):].decode("utf-8").splitlines()
            self.assertEqual(1, len(added))
            self.assertEqual("review", json.loads(added[0])["report_type"])
        finally:
            if child and child.poll() is None:
                child.kill()
                child.communicate()


if __name__ == "__main__":
    unittest.main()
