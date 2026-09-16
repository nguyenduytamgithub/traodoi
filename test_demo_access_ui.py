import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import traodoi
from traodoi_demo_trial import TrialAccessError
from test_demo_helpers import FakeTrial


class DemoAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "bus"
        self.project = Path(self.temp.name) / "project"
        self.project.mkdir()
        traodoi._set_bus(str(self.home))
        traodoi._EVENTS_CACHE.clear()
        self.active = FakeTrial()
        self.real_get_demo_trial = traodoi.get_demo_trial
        self.patch = patch.object(traodoi, "get_demo_trial", return_value=self.active)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def create_thread(self, thread_id="trial-thread"):
        traodoi.cmd_new(argparse.Namespace(
            title="Trial work", sender="user", id=thread_id,
            max_rounds=3, decider="user", debate=False,
            text="initial", file=None, project=str(self.project), from_gui=True,
        ))
        return self.home / "threads" / f"{thread_id}.jsonl"

    def test_expired_user_post_keeps_history_bytes_unchanged(self):
        path = self.create_thread()
        before = path.read_bytes()
        expired = FakeTrial("expired")

        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            with self.assertRaises(TrialAccessError):
                traodoi.cmd_post(argparse.Namespace(
                    thread="trial-thread", sender="user", agree=False,
                    text="must remain draft", file=None,
                ))

        self.assertEqual(before, path.read_bytes())

    def test_expired_new_work_commands_do_not_mutate_history(self):
        path = self.create_thread()
        traodoi.cmd_close(argparse.Namespace(thread="trial-thread", by="user"))
        before = path.read_bytes()
        expired = FakeTrial("expired")
        calls = (
            lambda: traodoi.cmd_decide(argparse.Namespace(
                thread="trial-thread", by="user", assignee="none",
                text="decision", file=None,
            )),
            lambda: traodoi.cmd_reopen(argparse.Namespace(
                thread="trial-thread", by="user",
            )),
            lambda: traodoi.cmd_extend(argparse.Namespace(
                thread="trial-thread", by="user", rounds=1,
            )),
            lambda: traodoi.cmd_allow(argparse.Namespace(
                thread="trial-thread", by="user", on=True,
            )),
        )

        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            for call in calls:
                with self.subTest(call=call), self.assertRaises(TrialAccessError):
                    call()
                self.assertEqual(before, path.read_bytes())

    def test_allow_off_remains_available_after_expiry(self):
        path = self.create_thread()
        traodoi.cmd_allow(argparse.Namespace(
            thread="trial-thread", by="user", on=True,
        ))
        expired = FakeTrial("expired")

        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            self.assertEqual(0, traodoi.cmd_allow(argparse.Namespace(
                thread="trial-thread", by="user", on=False,
            )))

        self.assertFalse(traodoi.fold(traodoi._read_events("trial-thread"))["debate_allowed"])

    def test_expired_agents_can_each_pay_existing_user_debt_once(self):
        self.create_thread()
        expired = FakeTrial("expired")

        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            for agent in ("claude", "codex"):
                self.assertEqual(0, traodoi.cmd_post(argparse.Namespace(
                    thread="trial-thread", sender=agent, agree=False,
                    text=f"reply from {agent}", file=None, reply_through=1,
                )))
            for agent in ("claude", "codex"):
                with self.assertRaises(TrialAccessError):
                    traodoi.cmd_post(argparse.Namespace(
                        thread="trial-thread", sender=agent, agree=False,
                        text="second reply", file=None, reply_through=3,
                    ))

        state = traodoi.fold(traodoi._read_events("trial-thread"))
        self.assertEqual([False, False], [
            message["counts_round"] for message in state["messages"][1:]
        ])

    def test_lazy_factory_surfaces_storage_construction_failure_as_unavailable(self):
        previous = traodoi._DEMO_TRIAL
        self.addCleanup(setattr, traodoi, "_DEMO_TRIAL", previous)
        traodoi._DEMO_TRIAL = None

        with patch("traodoi_demo_windows.WindowsTrialIO",
                   side_effect=OSError("adapter unavailable")):
            trial = self.real_get_demo_trial()

        self.assertEqual("unavailable", trial.status().mode)
        self.assertIn("OSError", trial.status().error_code)
        with self.assertRaises(TrialAccessError):
            trial.require_new_work()

    def test_expired_read_and_join_are_preview_only_without_command_metadata(self):
        self.create_thread()
        expired = FakeTrial("expired")
        cursor = self.home / "cursors" / "claude.json"
        common = dict(agent="claude", project=str(self.project), session="claude-1",
                      thread=None, full=False, quiet=True, command_prefix=None)

        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            for command, args in (
                (traodoi.cmd_read, argparse.Namespace(**common, peek=False,
                                                      manage_presence=False)),
                (traodoi.cmd_join, argparse.Namespace(**common, bind=False)),
            ):
                output = io.StringIO()
                with self.subTest(command=command.__name__), redirect_stdout(output):
                    self.assertEqual(0, command(args))
                self.assertFalse(cursor.exists())
                self.assertNotIn("\nTRAODOI_POST_COMMAND=", output.getvalue())
                self.assertNotIn("\nTRAODOI_DECISION=", output.getvalue())

    def test_expired_next_watch_and_hook_finish_silently(self):
        self.create_thread()
        expired = FakeTrial("expired")
        payload = json.dumps({
            "hook_event_name": "Stop", "cwd": str(self.project),
            "session_id": "claude-1",
        })
        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            for command, args in (
                (traodoi.cmd_next, argparse.Namespace(
                    agent="claude", project=str(self.project), timeout=10)),
                (traodoi.cmd_watch, argparse.Namespace(
                    agent="claude", project=str(self.project), once=False, interval=2)),
            ):
                output = io.StringIO()
                with self.subTest(command=command.__name__), redirect_stdout(output):
                    self.assertEqual(0, command(args))
                self.assertEqual("", output.getvalue())
            output = io.StringIO()
            with patch.object(sys, "stdin", io.StringIO(payload)), redirect_stdout(output), \
                    redirect_stderr(output):
                self.assertEqual(0, traodoi.cmd_hook(argparse.Namespace(
                    listen=True, timeout=10, command_prefix=None)))
            self.assertEqual("", output.getvalue())

    def test_empty_app_binding_still_checks_trial_after_storage_preparation(self):
        import traodoi_bridge as bridge
        paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(paths, self.project, "", pid=41)
        before = (paths.bindings_file.read_bytes(), paths.app_file(self.project).read_bytes())
        read_bindings = bridge._read_bindings
        for denied in (FakeTrial("expired"), FakeTrial("unavailable"), FakeTrial(has_gui=False)):
            self.active.status_value = FakeTrial().status_value
            def read_then_deny(current_paths):
                value = read_bindings(current_paths)
                self.active.status_value = denied.status_value
                return value
            with self.subTest(mode=denied.status_value.mode, gui=denied.status_value.has_gui), \
                    patch.object(bridge, "_read_bindings", side_effect=read_then_deny), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(0, traodoi.cmd_join(argparse.Namespace(
                    agent="codex", project=str(self.project), session="new", bind=True)))
            self.assertEqual(before, (paths.bindings_file.read_bytes(), paths.app_file(self.project).read_bytes()))

    def test_empty_claude_listener_stops_when_trial_expires_or_gui_lease_ends(self):
        import traodoi_bridge as bridge
        paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(paths, self.project, "", pid=41)
        bridge.bind_session(paths, "claude", self.project, "claude-empty")
        payload = json.dumps({"hook_event_name": "Stop", "cwd": str(self.project),
                              "session_id": "claude-empty"})
        for denied in (FakeTrial("expired"), FakeTrial("unavailable"), FakeTrial(has_gui=False)):
            self.active.status_value = FakeTrial().status_value
            def deny(_):
                self.active.status_value = denied.status_value
            output = io.StringIO()
            with self.subTest(mode=denied.status_value.mode, gui=denied.status_value.has_gui), \
                    patch.object(bridge.time, "sleep", side_effect=deny), \
                    patch.object(sys, "stdin", io.StringIO(payload)), \
                    redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(0, traodoi.cmd_hook(argparse.Namespace(listen=False, timeout=0.15)))
            self.assertEqual("", output.getvalue())
            holder = bridge.session_lock(paths, "claude-empty")
            self.assertIsNotNone(holder)
            holder.close()

    def test_expired_trial_does_not_block_authorized_report(self):
        self.create_thread()
        traodoi.cmd_decide(argparse.Namespace(
            thread="trial-thread", by="user", assignee="codex",
            text="implement", file=None,
        ))
        expired = FakeTrial("expired")

        with patch.object(traodoi, "get_demo_trial", return_value=expired):
            self.assertEqual(0, traodoi.cmd_report(argparse.Namespace(
                thread="trial-thread", sender="codex", status="done",
                decision_index=2, review=False, text="finished", file=None,
            )))

        reports = traodoi.fold(traodoi._read_events("trial-thread"))["reports"]
        self.assertEqual("finished", reports[-1]["text"])


if __name__ == "__main__":
    unittest.main()
