"""Bound sessions must not be told that primary binding is still required."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest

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


class AckGuidanceTests(_LiveProject):
    def test_ack_guidance_depends_on_generated_command(self):
        self.new_work()
        bridge.bind_session(self.paths, "codex", self.project, "codex-main")
        output = self.join("codex", "codex-main")
        self.assertNotIn(OLD_ACK_RULE, output)
        self.assertIn(NEW_ACK_RULE, output)


if __name__ == "__main__":
    unittest.main()
