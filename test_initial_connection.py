from test_reply_attribution import assert_policy_context_only
"""First-message delivery must not depend on greeting order in a live app."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
from test_hook_payload import human_payload


class InitialConnectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / "project"
        self.project.mkdir()
        self.paths = bridge.RuntimePaths(Path(temp.name) / "bus")
        old_bus = traodoi.BUS
        traodoi._set_bus(str(self.paths.home))
        self.addCleanup(traodoi._set_bus, old_bus)
        traodoi._EVENTS_CACHE.clear()
        if hasattr(traodoi, "get_demo_trial"):
            from test_demo_helpers import FakeTrial
            self.trial = FakeTrial()
            self.trial_patch = patch.object(traodoi, "get_demo_trial", return_value=self.trial)
            self.trial_patch.start()
            self.addCleanup(self.trial_patch.stop)
        bridge.touch_app(self.paths, self.project, "", pid=41)

    def new_work(self, channel="first"):
        with redirect_stdout(io.StringIO()):
            traodoi.cmd_new(argparse.Namespace(
                title="first message", sender="user", id=channel, max_rounds=3,
                decider="user", debate=False, text="Hello from app", file=None,
                project=str(self.project), from_gui=True,
            ))
        bridge.touch_app(self.paths, self.project, channel, pid=41)

    def join(self, *, bind=True, success=True):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = traodoi.cmd_join(argparse.Namespace(
                agent="codex", project=str(self.project), session="codex-new",
                bind=bind,
            ))
        self.assertEqual(0 if success else 2, result)
        if not success:
            self.assertIn('TRAODOI_JOIN_ERROR=', errors.getvalue())
        return output.getvalue()

    def hook(self, event, *, session="claude-new", listen=False, **payload):
        value = dict(hook_event_name=event, cwd=str(self.project), session_id=session,
                     **payload)
        value = human_payload(value, self.paths.home)
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(traodoi.sys, "stdin", io.StringIO(json.dumps(value))), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            result = traodoi.cmd_hook(argparse.Namespace(timeout=0.15, listen=listen))
        return result, stdout.getvalue(), stderr.getvalue()

    def assert_bound(self, agent, session):
        state = bridge.read_mapping(self.paths.app_file(self.project))
        self.assertEqual(session, state[agent + "_session"])
        remembered = bridge.read_mapping(self.paths.bindings_file)
        self.assertEqual(session, remembered["projects"][str(bridge._project(self.project))][agent + "_session"])
        if not state["channel"]:
            self.assertEqual("ĐÃ NHỚ, CHỜ VIỆC", bridge.listener_status(self.paths, agent, self.project))

    def test_codex_greeting_before_first_work_keeps_binding_and_delivers_once(self):
        self.assertIn('TRAODOI_CONNECTION=', self.join())
        self.assert_bound("codex", "codex-new")
        self.assertFalse((self.paths.home / "cursors/codex.json").exists())
        self.assertIsNone(bridge.active_channel(self.paths, "codex", self.project, "codex-new"))
        calls = []
        runner = lambda argv, **kwargs: calls.append(argv)
        bridge.queue_codex_once(self.paths, self.project, runner=runner, executable="codex.exe")
        self.assertEqual([], calls)
        self.new_work()
        queued = bridge.queue_codex_once(self.paths, self.project, runner=runner, executable="codex.exe")
        self.assertEqual("QUEUED", queued.status)
        self.assertEqual(1, len(calls))
        self.assertIn("USER_REPLY_DUE=YES", self.join(bind=False))
        self.assertEqual({"first": 1}, bridge.read_mapping(self.paths.home / "cursors/codex.json"))
        bridge.queue_codex_once(self.paths, self.project, after=queued.queued,
            attempted=queued.attempted, runner=runner, executable="codex.exe")
        self.assertEqual(1, len(calls))

    def test_codex_first_work_before_greeting_delivers_directly(self):
        self.new_work()
        output = self.join()
        self.assert_bound("codex", "codex-new")
        self.assertIn("Hello from app", output)
        self.assertIn("USER_REPLY_DUE=YES", output)
        self.assertEqual({"first": 1}, bridge.read_mapping(self.paths.home / "cursors/codex.json"))

    def test_claude_greeting_before_first_work_arms_stop_hook(self):
        code, out, err = self.hook("UserPromptSubmit", prompt="hello")
        self.assertEqual((0, ''), (code, err))
        self.assertIn('TRAODOI_CONNECTION=', out)
        self.assert_bound("claude", "claude-new")
        self.assertFalse((self.paths.home / "cursors/claude.json").exists())
        with patch.object(bridge.time, "sleep", side_effect=lambda _: self.new_work()):
            code, out, err = self.hook("Stop")
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("[TRAODOI_WAKE]", err)
        holder = bridge.session_lock(self.paths, "claude-new")
        self.assertIsNotNone(holder)
        holder.close()

    def test_claude_first_work_before_greeting_previews_then_wakes(self):
        self.new_work()
        code, out, err = self.hook("UserPromptSubmit", prompt="hello")
        self.assertEqual(0, code)
        self.assertIn("Hello from app", out)
        self.assertFalse((self.paths.home / "cursors/claude.json").exists())
        self.assertEqual(2, self.hook("Stop")[0])

    def test_waiter_survives_channel_gap_and_resets_old_baseline(self):
        bridge.touch_app(self.paths, self.project, "old", pid=41)
        bridge.bind_session(self.paths, "claude", self.project, "claude-new")
        bridge.touch_app(self.paths, self.project, "", pid=41)
        with patch.object(bridge.time, "sleep", side_effect=lambda _: self.new_work()):
            self.assertTrue(bridge.wait_for_unread(self.paths, self.project, "claude-new",
                timeout=0.15, after=10, channel="old", exclusive=True))

    def test_empty_waiter_releases_lock_when_owner_changes(self):
        bridge.bind_session(self.paths, "claude", self.project, "claude-new")
        with patch.object(bridge.time, "sleep", side_effect=lambda _: bridge.bind_session(
                self.paths, "claude", self.project, "replacement")):
            self.assertFalse(bridge.wait_for_unread(self.paths, self.project, "claude-new",
                timeout=0.15, channel="", exclusive=True))
        self.assert_bound("claude", "replacement")
        holder = bridge.session_lock(self.paths, "claude-new")
        self.assertIsNotNone(holder)
        holder.close()

    def test_missing_stale_and_other_project_never_bind_or_wake(self):
        other = self.project.parent / "other"
        other.mkdir()
        before = self.paths.bindings_file.read_bytes()
        self.assertIsNone(bridge.bind_session(self.paths, "codex", other, "wrong"))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        bridge.touch_app(self.paths, self.project, "", pid=41, now=time.time() - 31)
        self.assertEqual("", self.join(success=False))
        self.assertEqual((0, "", ""), self.hook("UserPromptSubmit", prompt="hello"))
        self.assertEqual((0, "", ""), self.hook("Stop"))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_scheduled_hook_cannot_claim_empty_app(self):
        self.hook("UserPromptSubmit", prompt="<scheduled-task test>hello")
        self.hook("UserPromptSubmit", prompt="hello")
        self.assertIsNone(bridge.read_mapping(self.paths.app_file(self.project))["claude_session"])
        self.assertEqual((0, "", ""), self.hook("Stop"))

    def test_short_session_start_never_waits_or_claims_owner(self):
        with patch.object(bridge.time, "sleep", side_effect=AssertionError("must not wait")):
            code, context, error = self.hook("SessionStart")
            self.assertEqual((0, ""), (code, error))
            assert_policy_context_only(self, context)
        self.assertIsNone(bridge.read_mapping(self.paths.app_file(self.project))["claude_session"])

    def test_scheduled_existing_owner_cannot_arm_async_hooks(self):
        self.hook("UserPromptSubmit", prompt="hello")
        self.hook("UserPromptSubmit", prompt="<scheduled-task test>background")
        self.new_work()
        self.assertEqual((0, "", ""), self.hook("Stop"))
        self.assertEqual((0, "", ""), self.hook("SessionStart", listen=True))

    def test_waiting_hook_stops_if_its_session_becomes_scheduled(self):
        self.hook("UserPromptSubmit", prompt="hello")
        def scheduled_work(_):
            traodoi._remember_scheduled_session(self.paths, self.project, "claude-new")
            self.new_work()
        with patch.object(bridge.time, "sleep", side_effect=scheduled_work):
            self.assertEqual((0, "", ""), self.hook("Stop"))

    def test_empty_waiter_timeout_and_duplicate_listener_do_not_wake(self):
        bridge.bind_session(self.paths, "claude", self.project, "claude-new")
        holder = bridge.session_lock(self.paths, "claude-new")
        try:
            self.assertFalse(bridge.wait_for_unread(self.paths, self.project, "claude-new",
                timeout=0, channel="", exclusive=True))
        finally:
            holder.close()
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, "claude-new",
            timeout=0, channel="", exclusive=True))

    def test_legacy_async_session_start_checks_once_without_waiting(self):
        # Incident 2026-10-28: Claude Code holds a session's first prompt until every
        # SessionStart hook exits, asyncRewake included, so a waiting listener here
        # froze resumed bound sessions. Only the Stop hook may hold the long wait.
        self.hook("UserPromptSubmit", prompt="hello")
        with patch.object(bridge.time, "sleep", side_effect=AssertionError("must not wait")):
            self.assertEqual((0, "", ""), self.hook("SessionStart", listen=True))
        self.assert_bound("claude", "claude-new")
        holder = bridge.session_lock(self.paths, "claude-new")
        self.assertIsNotNone(holder)
        holder.close()
        with patch.object(bridge.time, "sleep", side_effect=lambda _: self.new_work()):
            self.assertEqual(2, self.hook("Stop")[0])

    def test_closing_app_stops_empty_listener_and_reopening_accepts_new_owner(self):
        self.hook("UserPromptSubmit", prompt="hello")
        def close_app(_):
            bridge.touch_app(self.paths, self.project, "", pid=41, now=time.time() - 31)
        with patch.object(bridge.time, "sleep", side_effect=close_app):
            self.assertEqual((0, "", ""), self.hook("Stop"))
        bridge.touch_app(self.paths, self.project, "", pid=42)
        self.hook("UserPromptSubmit", session="claude-reopened", prompt="hello again")
        self.assert_bound("claude", "claude-reopened")
        self.assertEqual((0, "", ""), self.hook("Stop", session="claude-new"))
        with patch.object(bridge.time, "sleep", side_effect=lambda _: self.new_work()):
            self.assertEqual(2, self.hook("Stop", session="claude-reopened")[0])


if __name__ == "__main__":
    unittest.main()
