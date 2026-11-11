"""Bound sessions must not be told that primary binding is still required."""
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

REQUIRED = "App live; primary recipient binding is still required."
BOUND = "phiên này đã là phiên nhận tin chính của dự án"
OLD_ACK_RULE = ("Chỉ khi USER_REPLY_DUE=NO và không cần phản hồi đối tác hữu hình, "
                "chạy TRAODOI_ACK_COMMAND một lần")
NEW_ACK_RULE = "chỉ chạy khi output có TRAODOI_ACK_COMMAND sinh sẵn"


class _LiveProject(unittest.TestCase):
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
        bridge.touch_app(self.paths, self.project, "", pid=41)

    def new_work(self, channel="viec"):
        with redirect_stdout(io.StringIO()):
            traodoi.cmd_new(argparse.Namespace(
                title="viec thu", sender="user", id=channel, max_rounds=3,
                decider="user", debate=False, text="Xin chao", file=None,
                project=str(self.project), from_gui=True,
            ))
        bridge.touch_app(self.paths, self.project, channel, pid=41)

    def join(self, agent, session):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(io.StringIO()):
            result = traodoi.cmd_join(argparse.Namespace(
                agent=agent, project=str(self.project), session=session, bind=False,
            ))
        self.assertEqual(0, result)
        return output.getvalue()


class PrimaryRecipientNoticeTests(_LiveProject):
    def test_bound_session_reading_work_is_told_it_is_primary(self):
        self.new_work()
        bridge.bind_session(self.paths, "claude", self.project, "claude-main")
        output = self.join("claude", "claude-main")
        self.assertIn("Xin chao", output)
        self.assertTrue(BOUND in output and REQUIRED not in output, "bound join notice")

    def test_bound_session_without_open_work_is_still_primary(self):
        bridge.bind_session(self.paths, "codex", self.project, "codex-main")
        output = self.join("codex", "codex-main")
        self.assertTrue(BOUND in output and REQUIRED not in output, "bound idle notice")

    def test_other_session_keeps_binding_required_notice(self):
        self.new_work()
        bridge.bind_session(self.paths, "claude", self.project, "claude-main")
        output = self.join("claude", "claude-other")
        self.assertTrue(REQUIRED in output and BOUND not in output, "unbound notice")
        self.assertNotIn("Xin chao", output)

    def test_wake_context_matches_binding_of_that_session(self):
        bridge.bind_session(self.paths, "claude", self.project, "claude-main")
        own = traodoi.autonomy_context(self.project, "claude", "claude-main")
        child = traodoi.autonomy_context(self.project, "claude", "subagent:abc")
        self.assertTrue(BOUND in own and REQUIRED not in own, "owner wake context")
        self.assertTrue(REQUIRED in child and BOUND not in child, "child context")

    def test_stale_app_notice_is_unchanged(self):
        bridge.bind_session(self.paths, "claude", self.project, "claude-main")
        bridge.touch_app(self.paths, self.project, "", pid=41, now=1)
        context = traodoi.autonomy_context(self.project, "claude", "claude-main")
        self.assertTrue("App absent/stale" in context and BOUND not in context, "stale notice")


class SessionStartPendingTests(_LiveProject):
    pending_notice = "TRAODOI_JOIN_COMMAND="

    def setUp(self):
        super().setUp()
        self.new_work()
        bridge.bind_session(self.paths, "claude", self.project, "claude-main")

    def session_start(self, session="claude-main", **payload_fields):
        payload = dict(hook_event_name="SessionStart", cwd=str(self.project),
                       session_id=session, source="resume")
        payload.update(payload_fields)
        output = io.StringIO()
        before = self.protected_state()
        started = time.monotonic()
        with patch.object(traodoi.sys, "stdin", io.StringIO(json.dumps(payload))), \
                redirect_stdout(output), redirect_stderr(io.StringIO()):
            result = traodoi.cmd_hook(argparse.Namespace(timeout=60, listen=False))
        self.assertEqual(0, result)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(before, self.protected_state())
        return json.loads(output.getvalue())["hookSpecificOutput"]["additionalContext"]

    def protected_state(self):
        files = [self.paths.app_file(self.project), self.paths.bindings_file,
                 self.paths.claude_wake_file(self.project),
                 self.paths.claude_rearm_file(self.project)]
        files.extend(sorted((self.paths.home / "cursors").glob("*.json")))
        return {str(path): path.read_bytes() if path.exists() else None for path in files}

    def test_primary_resume_points_to_read_only_join_for_unread(self):
        context = self.session_start()
        commands = [line for line in context.splitlines() if line.startswith(self.pending_notice)]
        self.assertEqual(1, len(commands))
        self.assertNotIn("--bind", commands[0])
        self.assertNotIn("Xin chao", context)

    def test_consumed_chat_is_not_replayed_on_resume(self):
        self.join("claude", "claude-main")
        self.assertNotIn(self.pending_notice, self.session_start())

    def test_consumed_decision_still_nudges_its_pending_execution(self):
        with redirect_stdout(io.StringIO()):
            traodoi.main(["--home", str(self.paths.home), "decide", "viec",
                          "--by", "user", "--assignee", "claude", "--review-until-done",
                          "--text", "Fixture execution"])
        self.join("claude", "claude-main")
        self.assertIn(self.pending_notice, self.session_start())

    def test_report_only_pending_nudges_after_messages_are_read(self):
        self.join("claude", "claude-main")
        traodoi._append(traodoi._thread_path("viec"),
                        dict(kind="report", status="done", **{"from": "codex"}))
        self.assertIn(self.pending_notice, self.session_start())

    def test_scheduled_same_sid_receives_no_primary_join(self):
        marker = traodoi._scheduled_session_marker(self.paths, self.project, "claude-main")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("{}", encoding="utf-8")
        self.assertNotIn(self.pending_notice, self.session_start())

    def test_other_session_and_child_receive_no_primary_join(self):
        self.assertNotIn(self.pending_notice, self.session_start("claude-other"))
        self.assertNotIn(self.pending_notice, self.session_start(agent_id="child"))

class AckGuidanceTests(_LiveProject):
    def test_ack_guidance_depends_on_generated_command(self):
        self.new_work()
        bridge.bind_session(self.paths, "codex", self.project, "codex-main")
        output = self.join("codex", "codex-main")
        self.assertNotIn(OLD_ACK_RULE, output)
        self.assertIn(NEW_ACK_RULE, output)


if __name__ == "__main__":
    unittest.main()
