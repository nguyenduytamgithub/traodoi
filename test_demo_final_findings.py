"""Regressions from the independent r2 review, without native trial IO."""
import argparse
import ast
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import traodoi_demo_windows as windows

with patch.object(windows.WindowsTrialIO, "__init__",
                  side_effect=AssertionError("Native trial IO forbidden")):
    import traodoi
    import traodoi_bridge as bridge
    import traodoi_exe
    from traodoi_demo_trial import TRIAL_LIMIT_MS, TrialAccessError, TrialRuntime
    from test_demo_trial import FakeIO, FakeStorageError


class Widget:
    def __init__(self, value=""): self.value = value
    def set(self, value): self.value = value
    def get(self): return self.value
    def configure(self, **kwargs): pass
    def pack(self, *args, **kwargs): pass
    def pack_forget(self): pass
    def curselection(self): return (0,)
    def after(self, *args): pass
    def update_trial_banner(self, status): pass


class DemoFinalFindingsTests(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        self.stack.enter_context(patch.object(windows.WindowsTrialIO, "__init__",
            side_effect=AssertionError("Native trial IO forbidden")))
        root = Path(__file__).parent / ".local-test" / "shared-final-fixes"
        root.mkdir(parents=True, exist_ok=True)
        self.temp = self.enterContext(tempfile.TemporaryDirectory(dir=root))
        self.home = Path(self.temp) / "home"
        self.project = Path(self.temp) / "project"
        self.project.mkdir()
        self.addCleanup(traodoi._set_bus, traodoi.BUS)
        self.addCleanup(traodoi._EVENTS_CACHE.clear)
        traodoi._set_bus(str(self.home))
        traodoi._EVENTS_CACHE.clear()
        self.backend = FakeIO()
        self.trial = TrialRuntime(self.backend, nonce="a" * 32)
        self.assertEqual("active", self.trial.open_gui().mode)
        self.stack.enter_context(patch.object(traodoi, "get_demo_trial", return_value=self.trial))
        self.paths = bridge.RuntimePaths(self.home)
        self.output = io.StringIO()
        self.stack.enter_context(redirect_stdout(self.output))
        traodoi.cmd_new(argparse.Namespace(title="Final review fixture", sender="user",
            id="pending", max_rounds=3, decider="user", debate=False,
            text="initial fixture message", file=None, project=str(self.project), from_gui=True))
        traodoi.cmd_post(argparse.Namespace(thread="pending", sender="user", agree=False,
            text="second fixture message", file=None))
        bridge.touch_app(self.paths, self.project, "pending")
        bridge.bind_session(self.paths, "codex", self.project, "codex-fixture")
        bridge.bind_session(self.paths, "claude", self.project, "claude-fixture")
        self.backend.now = TRIAL_LIMIT_MS - 1

    def deny(self, mode):
        if mode == "expired":
            self.backend.now = TRIAL_LIMIT_MS + 1
        else:
            self.stack.enter_context(patch.object(self.backend, "read_file",
                side_effect=FakeStorageError("file_read")))

    def refresh_callback(self, queue, nudge):
        # Extract the actual nested callback; no Tk root or product GUI starts.
        tree = ast.parse(Path(traodoi.__file__).read_text(encoding="utf-8-sig"))
        view = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "cmd_view")
        refresh = next(n for n in view.body if isinstance(n, ast.FunctionDef) and n.name == "refresh")
        self.view_state = dict(project=str(self.project), current="pending", ids=["pending"],
            queued={"pending": bridge.QueueResult(1, 1, "QUEUED")}, baselines={},
            window_instance="fixture-window", window_executable="fixture.exe",
            expiry_notice_shown=False, pending_new=False,
            sig=("pending", 2, 0, "open", False, False, ("idle", "idle")))
        nop = lambda *a, **k: None
        env = dict(traodoi.__dict__, state_ref=self.view_state, trial=self.trial,
            refresh_trial=self.trial.checkpoint, bridge_paths=self.paths,
            root=Widget(), version_header=Widget(), show_trial_expired=nop,
            write_project_window_owner=nop, cleanup_project_focus_acks=nop,
            consume_project_focus_requests=lambda *a, **k: [], semantic_nudge=nudge,
            nudge_var=Widget(), nudge=Widget(), top=Widget(), filter_mode=Widget("open"),
            listbox=Widget(), apply_item_controls=nop, apply_demo_controls=nop,
            queue_codex_once=queue, status_var=Widget(),
            listener_status=lambda *a, **k: "fixture", get_presence=lambda *a: {"state": "idle"},
            args=argparse.Namespace(interval=2), safe_refresh=nop)
        exec(compile(ast.Module(body=[refresh], type_ignores=[]), traodoi.__file__, "exec"), env)
        return env["refresh"]

    def assert_late_queue_denied(self, mode, stage, *, prior_marker=True):
        wake_path = self.paths.codex_wake_file(self.project)
        if prior_marker:
            bridge.write_mapping_atomic(wake_path,
                bridge._codex_wake_record(self.project, "pending", "codex-fixture", 1))
        before = wake_path.read_bytes() if wake_path.exists() else None
        submissions = []
        real_write = bridge.write_mapping_atomic

        def nudge(*args):
            if stage == "history": self.deny(mode)

        def resolve():
            if stage == "executable": self.deny(mode)
            return "fixture-codex.exe"

        def write(path, value, **kwargs):
            if stage == "marker" and Path(path) == wake_path and value.get("upto") == 2:
                gate = kwargs["before_replace"]
                def late_gate():
                    self.deny(mode)
                    gate()
                kwargs["before_replace"] = late_gate
            return real_write(path, value, **kwargs)

        def queue(paths, project, **kwargs):
            return bridge.queue_codex_once(paths, project, runner=lambda *a, **k: submissions.append(a),
                                           **kwargs)

        with patch.object(bridge, "resolve_codex_executable", side_effect=resolve), \
                patch.object(bridge, "write_mapping_atomic", side_effect=write):
            self.refresh_callback(queue, nudge)()
        self.assertEqual(0, len(submissions), "Denied trial submitted an external wake")
        self.assertEqual((1, 1, "IDLE"), tuple(self.view_state["queued"]["pending"]))
        self.assertEqual(before, wake_path.read_bytes() if wake_path.exists() else None,
                         "Denied wake consumed or erased persisted wake progress")

    def test_expiry_during_gui_history_prevents_wake(self):
        self.assert_late_queue_denied("expired", "history")

    def test_storage_failure_during_gui_history_prevents_wake(self):
        self.assert_late_queue_denied("unavailable", "history")

    def test_expiry_during_executable_resolution_prevents_wake(self):
        self.assert_late_queue_denied("expired", "executable")

    def test_storage_failure_during_executable_resolution_prevents_wake(self):
        self.assert_late_queue_denied("unavailable", "executable")

    def test_expiry_after_staged_marker_flush_prevents_wake_and_preserves_prior_marker(self):
        self.assert_late_queue_denied("expired", "marker")

    def test_storage_failure_after_marker_write_does_not_suppress_recovered_wake(self):
        original_read = self.backend.read_file
        self.assert_late_queue_denied("unavailable", "marker", prior_marker=False)
        with patch.object(self.backend, "read_file", side_effect=original_read):
            submissions = []
            result = bridge.queue_codex_once(self.paths, self.project, after=1, attempted=1,
                executable="fixture-codex.exe", runner=lambda *a, **k: submissions.append(a),
                should_continue=lambda: traodoi.demo_work_active(checkpoint=True))
        self.assertEqual((2, 2, "QUEUED"), tuple(result))
        self.assertEqual(1, len(submissions))

    def test_bridge_default_caller_keeps_queue_behavior_without_trial_predicate(self):
        self.deny("expired")
        submissions = []
        result = bridge.queue_codex_once(self.paths, self.project, executable="fixture-codex.exe",
                                        runner=lambda *a, **k: submissions.append(a))
        self.assertEqual((2, 2, "QUEUED"), tuple(result))
        self.assertEqual(1, len(submissions))

    def test_denial_cleanup_failure_cannot_poison_same_gui_or_restart_dedupe(self):
        for prior in (False, True):
            for restart in (False, True):
                with self.subTest(prior=prior, restart=restart):
                    path = self.paths.codex_wake_file(self.project)
                    path.unlink(missing_ok=True)
                    old = bridge._codex_wake_record(self.project, "pending", "codex-fixture", 1)
                    if prior: bridge.write_mapping_atomic(path, old)
                    before = path.read_bytes() if path.exists() else None
                    calls = []
                    real_unlink = Path.unlink
                    def blocked_cleanup(item, *args, **kwargs):
                        if item.parent == path.parent:
                            raise PermissionError("fixture wake cleanup blocked")
                        return real_unlink(item, *args, **kwargs)
                    with patch.object(Path, "unlink", blocked_cleanup):
                        denied = bridge.queue_codex_once(self.paths, self.project, after=1, attempted=1,
                            executable="fixture.exe", runner=lambda *a, **k: calls.append(a),
                            should_continue=lambda: False)
                    self.assertEqual((1, 1, "IDLE"), tuple(denied))
                    self.assertEqual([], calls)
                    self.assertEqual(before, path.read_bytes() if path.exists() else None)
                    after, attempted = (0, 0) if restart else (denied.queued, denied.attempted)
                    recovered = bridge.queue_codex_once(self.paths, self.project, after=after, attempted=attempted,
                        executable="fixture.exe", runner=lambda *a, **k: calls.append(a),
                        should_continue=lambda: True)
                    self.assertEqual((2, 2, "QUEUED"), tuple(recovered))
                    self.assertEqual(1, len(calls))

    def assert_late_binding_denied(self, mode, stage, *, command="hook"):
        bindings = self.paths.home / "bindings.json"
        app_path = self.paths.app_file(self.project)
        before = (bindings.read_bytes(), app_path.read_bytes())
        payload = dict(hook_event_name="UserPromptSubmit", cwd=str(self.project),
                       session_id="late-session", prompt="hello")
        original_read = bridge._read_app
        original_bindings = bridge._read_bindings
        original_load = json.load

        def delayed_input(stream):
            value = original_load(stream)
            if stream is sys.stdin:
                self.deny(mode)
            return value

        def delayed_read(*args, **kwargs):
            value = original_read(*args, **kwargs)
            self.deny(mode)
            return value

        def delayed_bindings(*args, **kwargs):
            value = original_bindings(*args, **kwargs)
            self.deny(mode)
            return value

        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, "stdin", io.StringIO(json.dumps(payload))))
            if stage == "input":
                stack.enter_context(patch.object(traodoi.json, "load", side_effect=delayed_input))
            elif stage == "bindings_read":
                stack.enter_context(patch.object(bridge, "_read_bindings", side_effect=delayed_bindings))
            else:
                stack.enter_context(patch.object(bridge, "_read_app", side_effect=delayed_read))
            if command == "hook":
                result = traodoi.cmd_hook(argparse.Namespace(listen=False, timeout=1, command_prefix=None))
            else:
                result = traodoi.cmd_join(argparse.Namespace(agent="codex", project=str(self.project),
                    bind=True, session="late-session", command_prefix=None, output_writer=lambda text: None))
        self.assertEqual(0, result)
        self.assertEqual(before, (bindings.read_bytes(), app_path.read_bytes()),
                         "Denied trial changed the live or remembered session binding")

    def test_hook_input_expiry_does_not_bind(self):
        self.assert_late_binding_denied("expired", "input")

    def test_hook_input_storage_failure_does_not_bind(self):
        self.assert_late_binding_denied("unavailable", "input")

    def test_hook_app_read_expiry_does_not_bind(self):
        self.assert_late_binding_denied("expired", "app_read")

    def test_join_app_read_storage_failure_does_not_bind(self):
        self.assert_late_binding_denied("unavailable", "app_read", command="join")

    def test_hook_remembered_bindings_read_expiry_does_not_bind(self):
        self.assert_late_binding_denied("expired", "bindings_read")

    def test_hook_rechecks_before_emitting_ready_wake(self):
        payload = json.dumps(dict(hook_event_name="Stop", cwd=str(self.project),
                                  session_id="claude-fixture"))
        def ready(*args, **kwargs):
            self.deny("expired")
            return True
        output = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(payload)), \
                patch.object(traodoi, "wait_for_unread", side_effect=ready), redirect_stderr(output):
            result = traodoi.cmd_hook(argparse.Namespace(listen=True, timeout=1, command_prefix=None))
        self.assertEqual(0, result)
        self.assertEqual("", output.getvalue())

    def test_inactive_join_delivers_preview_through_exe_stderr_without_cursor_or_grants(self):
        self.deny("expired")
        stdout, stderr = io.StringIO(), io.StringIO()
        history = (self.home / "threads" / "pending.jsonl").read_bytes()
        with patch.object(sys, "argv", [str(Path(self.temp) / "TraoDoi.exe")]), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            result = traodoi_exe._run_traodoi(["--home", str(self.home), "join", "--as", "codex",
                "--project", str(self.project), "--session", "codex-fixture"])
        self.assertEqual(0, result)
        self.assertIn("initial fixture message", stderr.getvalue())
        self.assertEqual("", stdout.getvalue())
        for metadata in ("TRAODOI_POST_COMMAND=", "TRAODOI_DECISION=", "TRAODOI_REPORT_COMMAND="):
            self.assertNotIn(metadata, stderr.getvalue())
        self.assertFalse((self.home / "cursors" / "codex.json").exists())
        self.assertEqual(history, (self.home / "threads" / "pending.jsonl").read_bytes())

    def test_cli_storage_error_with_other_gui_explains_failure_and_support_code(self):
        cli = TrialRuntime(self.backend, nonce="b" * 32)
        with patch.object(self.backend, "read_file", side_effect=FakeStorageError("file_read")):
            with self.assertRaises(TrialAccessError) as caught:
                cli.require_new_work()
        self.assertIn(self.trial.nonce, self.backend.live)
        self.assertEqual("unavailable", caught.exception.status.mode)
        self.assertEqual("file_read", caught.exception.status.error_code)
        message = str(caught.exception)
        self.assertIn("Không đọc hoặc lưu", message)
        self.assertIn("NDT", message)
        self.assertIn("file_read", message)
        self.assertNotIn("Cần mở một cửa sổ", message)

    def test_expired_closed_gui_explains_expiry_before_missing_gui(self):
        self.deny("expired")
        self.trial.close_gui()
        cli = TrialRuntime(self.backend, nonce="b" * 32)
        with self.assertRaises(TrialAccessError) as caught:
            cli.require_new_work()
        self.assertIn("hết 48 giờ", str(caught.exception))
        self.assertNotIn("Cần mở một cửa sổ", str(caught.exception))

    def test_active_trial_without_gui_still_explains_missing_gui(self):
        self.trial.close_gui()
        with self.assertRaises(TrialAccessError) as caught:
            TrialRuntime(self.backend, nonce="b" * 32).require_new_work()
        self.assertIn("Cần mở một cửa sổ", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
