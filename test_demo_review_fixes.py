"""Regressions for the independently reproduced DEMO boundary failures."""
import argparse
import ast
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import traodoi
from traodoi_demo_trial import TrialRuntime, TrialAccessError
from traodoi_review import review_pending
from test_demo_helpers import FakeTrial
from test_demo_trial import FakeIO


class Widget:
    def __init__(self, text="", state="normal"):
        self.text, self.state = text, state

    def get(self, *args): return self.text
    def set(self, value): self.text = value
    def cget(self, key): return self.state
    def configure(self, **kwargs): self.state = kwargs.get("state", self.state)
    def update_idletasks(self): pass
    def delete(self, *args):
        if self.state != "disabled": self.text = ""
    def insert(self, position, text):
        if self.state != "disabled": self.text += text


class DemoReviewFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "history"
        self.project = Path(self.temp.name) / "project"
        self.project.mkdir()
        traodoi._set_bus(str(self.home))
        traodoi._EVENTS_CACHE.clear()
        self.trial = FakeTrial()
        self.patch = patch.object(traodoi, "get_demo_trial", return_value=self.trial)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.guard = patch("traodoi_demo_windows.WindowsTrialIO",
                           side_effect=AssertionError("production IO forbidden"))
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.output = redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)

    def callbacks(self, names, **values):
        tree = ast.parse(Path(traodoi.__file__).read_text(encoding="utf-8-sig"))
        view = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == "cmd_view")
        selected = [n for n in view.body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.assertEqual(set(names), {n.name for n in selected})
        env = dict(traodoi.__dict__, **values)
        exec(compile(ast.Module(body=selected, type_ignores=[]), traodoi.__file__, "exec"), env)
        return env

    def create(self, name):
        traodoi.cmd_new(argparse.Namespace(title=name, sender="user", id=name,
            max_rounds=3, decider="user", debate=False, text="fixture", file=None,
            project=str(self.project), from_gui=True))
        return self.home / "threads" / (name + ".jsonl")

    def pending_review(self, name):
        traodoi.cmd_decide(argparse.Namespace(thread=name, by="user", assignee="codex",
            text="fixture decision", file=None))
        traodoi.cmd_report(argparse.Namespace(thread=name, sender="codex", status="done",
            decision_index=2, review=False, text="fixture completion", file=None))
        self.assertIsNotNone(review_pending(traodoi._read_events(name), "claude"))

    def replacement_scene(self, action, confirm):
        if action == "reopen":
            self.create("target")
            traodoi.cmd_close(argparse.Namespace(thread="target", by="user"))
        old = self.create("old")
        self.pending_review("old")
        state = dict(project=str(self.project), current="old" if action == "new" else "target",
                     pending_new=action == "new", ids=[], sig=None)
        draft = Widget("replacement draft")
        names = ["restore_say_draft", "send_say"] if action == "new" else ["reopen_item"]
        env = self.callbacks(names, state_ref=state, say=draft, chat_msg=Widget(),
            chat_msg_var=Widget(), msg_var=Widget(), filter_mode=Widget(), root=object(),
            messagebox=SimpleNamespace(askyesno=lambda *a, **kw: confirm(draft)))
        return old, draft, env["send_say" if action == "new" else "reopen_item"]

    def check_rejected_replacement(self, action, mode):
        def confirm(draft):
            self.trial.status_value = FakeTrial(mode).status_value
            draft.configure(state="disabled")
            return True
        old, draft, run = self.replacement_scene(action, confirm)
        before = old.read_bytes()
        run()
        self.assertEqual(before, old.read_bytes(), "Rejected replacement changed old history")
        self.assertIsNotNone(review_pending(traodoi._read_events("old"), "claude"))
        self.assertEqual(0, traodoi.cmd_report(argparse.Namespace(thread="old", sender="claude",
            status="done", decision_index=2, review=True, text="old authorized review", file=None)))
        if action == "new":
            self.assertEqual("replacement draft", draft.text)
            self.assertEqual("disabled", draft.state)

    def test_new_expiry_in_confirmation_preserves_old_review(self):
        self.check_rejected_replacement("new", "expired")

    def test_reopen_expiry_in_confirmation_preserves_old_review(self):
        self.check_rejected_replacement("reopen", "expired")

    def test_new_storage_failure_in_confirmation_preserves_old_review(self):
        self.check_rejected_replacement("new", "unavailable")

    def test_reopen_storage_failure_in_confirmation_preserves_old_review(self):
        self.check_rejected_replacement("reopen", "unavailable")

    def test_new_expiry_during_preparation_does_not_close_old_work(self):
        old, draft, run = self.replacement_scene("new", lambda draft: True)
        before = old.read_bytes()
        real_context = traodoi._repo_context
        def slow_context(project):
            self.trial.status_value = FakeTrial("expired").status_value
            return real_context(project)
        with patch.object(traodoi, "_repo_context", side_effect=slow_context):
            run()
        self.assertEqual(before, old.read_bytes())
        self.assertEqual("replacement draft", draft.text)

    def test_successful_new_replacement_closes_only_confirmed_old_work(self):
        old, draft, run = self.replacement_scene("new", lambda draft: True)
        run()
        self.assertEqual("closed", traodoi.fold(traodoi._read_events("old"))["status"])
        self.assertEqual(1, len(traodoi.active_thread_ids(self.project)))
        self.assertEqual("", draft.text)

    def test_successful_reopen_replacement_keeps_one_active_work(self):
        old, draft, run = self.replacement_scene("reopen", lambda draft: True)
        run()
        self.assertEqual("closed", traodoi.fold(traodoi._read_events("old"))["status"])
        self.assertEqual(["target"], traodoi.active_thread_ids(self.project))

    def test_close_output_failure_preserves_existing_status_rollback(self):
        old, draft, run = self.replacement_scene("new", lambda draft: True)
        original_print = print
        def fail_after_close(*args, **kwargs):
            if args and str(args[0]).startswith("Đã đóng việc old;"):
                raise OSError("output unavailable after append")
            return original_print(*args, **kwargs)
        with patch("builtins.print", side_effect=fail_after_close):
            run()
        self.assertEqual("open", traodoi.fold(traodoi._read_events("old"))["status"])
        self.assertEqual(["old"], traodoi.active_thread_ids(self.project))
        self.assertEqual("replacement draft", draft.text)

    def test_first_open_failure_recovers_on_existing_gui_refresh(self):
        backend = FakeIO()
        backend.fail_registry_once = True
        trial = TrialRuntime(backend, nonce="d" * 32)
        self.assertEqual("unavailable", trial.open_gui().mode)
        state = dict(trial_opened=False, trial_closed=False)
        env = self.callbacks(["refresh_trial", "close_trial_once"], trial=trial, state_ref=state)
        recovered = env["refresh_trial"]()
        self.assertEqual("active", recovered.mode)
        self.assertTrue(recovered.has_gui)
        backend.now = 10000
        self.assertEqual(10000, env["refresh_trial"]().used_ms)
        trial.require_new_work()
        env["close_trial_once"]()
        self.assertFalse(backend.live)

    def test_retrying_corrupt_initial_state_keeps_bytes_and_denies_work(self):
        backend = FakeIO()
        backend.file = b"corrupt"
        trial = TrialRuntime(backend, nonce="e" * 32)
        state = dict(trial_opened=False, trial_closed=False)
        env = self.callbacks(["refresh_trial"], trial=trial, state_ref=state)
        for unused in range(3):
            self.assertEqual("unavailable", env["refresh_trial"]().mode)
            self.assertEqual(b"corrupt", backend.file)
            self.assertIsNone(backend.registry)
            self.assertFalse(state["trial_opened"])
            self.assertFalse(backend.live)

    def check_expiry_at_delivery(self, command, mode, stage):
        self.create("read-late")
        traodoi.cmd_decide(argparse.Namespace(thread="read-late", by="user", assignee="codex",
            text="unconsumed", file=None))
        output = io.StringIO()
        args = argparse.Namespace(agent="codex", project=str(self.project), session="fixture",
            thread=None, peek=False, full=False, quiet=True, bind=False, timeout=1, interval=1,
            manage_presence=False, output_writer=output.write, command_prefix=["fixture.exe"])
        original_render = traodoi._render_read
        def channel(*a, **kw):
            if stage == "channel": self.trial.status_value = FakeTrial(mode).status_value
            return "read-late"
        def render(read_args):
            result = original_render(read_args)
            if stage == "render": self.trial.status_value = FakeTrial(mode).status_value
            return result
        with patch.object(traodoi, "active_channel", side_effect=channel), \
             patch.object(traodoi, "_render_read", side_effect=render):
            self.assertEqual(0, getattr(traodoi, "cmd_" + command)(args))
        self.assertNotIn("read-late", traodoi._load_cursor("codex"))
        for name in ("DECISION", "REPORT_COMMAND", "POST_COMMAND", "CONSENSUS_COMMAND", "ACK_COMMAND"):
            self.assertNotIn("\nTRAODOI_" + name + "=", output.getvalue())
        if command == "next": self.assertEqual("", output.getvalue())

    def test_read_expiry_during_channel_resolution_does_not_grant(self):
        self.check_expiry_at_delivery("read", "expired", "channel")

    def test_read_storage_failure_after_render_does_not_consume(self):
        self.check_expiry_at_delivery("read", "unavailable", "render")

    def test_join_expiry_after_render_does_not_grant(self):
        self.check_expiry_at_delivery("join", "expired", "render")

    def test_next_expiry_after_render_returns_silently(self):
        self.check_expiry_at_delivery("next", "expired", "render")


if __name__ == "__main__":
    unittest.main()
