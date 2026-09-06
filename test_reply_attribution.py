import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge


def message(sender, *, protocol=2, reply_through=None, text="x"):
    event = {"kind": "message", "from": sender, "text": text}
    if protocol is not None:
        event["reply_protocol"] = protocol
    if reply_through is not None:
        event["reply_through"] = reply_through
    return event


class ReplyAttributionStateTests(unittest.TestCase):
    def state(self, *events, debate=True):
        return traodoi.fold([
            {
                "kind": "meta",
                "id": "reply-attribution",
                "title": "Reply attribution",
                "project": "C:/project",
                "debate_allowed": debate,
            },
            *events,
        ])

    def test_later_unattributed_post_does_not_clear_new_user_debt(self):
        state = self.state(
            message("user"),
            message("codex"),
        )

        status = traodoi.reply_status(state, "codex")

        self.assertTrue(status["user_reply_due"])
        self.assertFalse(status["debate_reply_allowed"])
        self.assertEqual(1, status["reply_through_required"])

    def test_old_snapshot_post_does_not_clear_new_agent_debate(self):
        state = self.state(
            message("user"),
            message("codex", reply_through=1),
            message("claude"),
            message("codex", reply_through=1),
        )

        status = traodoi.reply_status(state, "codex")

        self.assertFalse(status["user_reply_due"])
        self.assertTrue(status["debate_reply_allowed"])
        self.assertEqual(3, status["reply_through_required"])

    def test_reply_through_acknowledges_consecutive_user_messages_cumulatively(self):
        state = self.state(
            message("user", text="first"),
            message("user", text="second"),
            message("codex", reply_through=2),
        )

        status = traodoi.reply_status(state, "codex")

        self.assertFalse(status["user_reply_due"])
        self.assertFalse(status["debate_reply_allowed"])
        self.assertIsNone(status["reply_through_required"])

    def test_external_message_after_frozen_snapshot_remains_due(self):
        state = self.state(
            message("user", text="first"),
            message("codex", reply_through=1),
            message("user", text="arrived later"),
        )

        status = traodoi.reply_status(state, "codex")

        self.assertTrue(status["user_reply_due"])
        self.assertEqual(3, status["reply_through_required"])

    def test_reply_ack_updates_watermark_without_entering_message_index(self):
        state = self.state(
            message("user"),
            {
                "kind": "reply_ack",
                "from": "codex",
                "reply_through": 1,
            },
        )

        self.assertEqual(1, len(state["messages"]))
        self.assertEqual(1, state["reply_acks"]["codex"])
        self.assertFalse(traodoi.reply_status(state, "codex")["user_reply_due"])

    def test_legacy_history_keeps_positional_reply_fallback(self):
        state = self.state(
            message("user", protocol=None),
            message("codex", protocol=None),
        )

        status = traodoi.reply_status(state, "codex")

        self.assertFalse(status["user_reply_due"])
        self.assertFalse(status["debate_reply_allowed"])
        self.assertIsNone(status["reply_through_required"])


class TraoDoiCliTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.home = Path(self.temp_dir.name)
        self.script = Path(__file__).with_name("traodoi.py")
        self.env = os.environ.copy()
        self.env["TRAODOI_HOME"] = str(self.home)
        traodoi._set_bus(self.home)

    def run_cli(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, str(self.script), *args],
            cwd=self.script.parent,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if success and result.returncode != 0:
            self.fail(result.stdout + result.stderr)
        if not success and result.returncode == 0:
            self.fail("Command should have failed: " + result.stdout)
        return result

    def new_thread(self, thread="reply-work"):
        traodoi._ensure_dirs()
        created = traodoi._now()
        traodoi._append(traodoi._thread_path(thread), {
            "kind": "meta", "id": thread, "title": "Reply work",
            "max_rounds": 3, "decider": "user", "opener": "user",
            "created_at": created,
            "project": traodoi.canonical_project(self.home),
            "context": {}, "debate_allowed": True,
        })
        traodoi._append(traodoi._thread_path(thread), {
            "kind": "message", "from": "user", "at": created,
            "round": 1, "agree": False, "text": "First user request",
            "reply_protocol": 2,
        })
        paths = traodoi.RuntimePaths(self.home)
        traodoi.touch_app(paths, self.home, thread, pid=123)
        traodoi.bind_session(paths, "claude", self.home, "claude-1")
        traodoi.bind_session(paths, "codex", self.home, "codex-1")
        return thread

    def events(self, thread):
        path = self.home / "threads" / f"{thread}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def join(self, thread, agent="codex"):
        return self.run_cli(
            "join", "--as", agent, "--project", str(self.home),
            "--session", f"{agent}-1", "--bind",
        )


class ReplyCommandTests(TraoDoiCliTestCase):
    def metadata_line(self, output, name):
        return next(
            line for line in output.splitlines()
            if line.startswith(name + "=")
        )

    def test_join_freezes_same_reply_through_in_post_and_ack_commands(self):
        thread = self.new_thread()

        joined = self.join(thread)

        post = self.metadata_line(joined.stdout, "TRAODOI_POST_COMMAND")
        ack = self.metadata_line(joined.stdout, "TRAODOI_ACK_COMMAND")
        self.assertIn("--reply-through 1", post)
        self.assertIn("--reply-through 1", ack)

    def test_stale_post_does_not_acknowledge_message_arriving_after_join(self):
        thread = self.new_thread()
        self.join(thread)
        self.run_cli(
            "post", thread, "--from", "user", "--text", "Second user request",
        )

        self.run_cli(
            "post", thread, "--from", "codex", "--reply-through", "1",
            "--text", "Answer prepared from the first snapshot",
        )

        state = traodoi.fold(traodoi._read_events(thread))
        status = traodoi.reply_status(state, "codex")
        self.assertTrue(status["user_reply_due"])
        self.assertEqual(2, status["reply_through_required"])
        self.assertEqual(1, state["messages"][-1]["reply_through"])

    def test_ack_is_durable_silent_and_clears_debt(self):
        thread = self.new_thread()
        self.join(thread)

        acked = self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "1",
        )

        self.assertIn("TRAODOI_ACK_SAVED", acked.stdout)
        events = self.events(thread)
        self.assertEqual("reply_ack", events[-1]["kind"])
        state = traodoi.fold(events)
        self.assertEqual(1, len(state["messages"]))
        self.assertFalse(traodoi.reply_status(state, "codex")["user_reply_due"])
        repeated = self.run_cli(
            "join", "--as", "codex", "--project", str(self.home),
            "--session", "codex-1",
        )
        self.assertEqual("", repeated.stdout)

    def test_ack_leaves_an_operational_audit_event(self):
        thread = self.new_thread("ack-audit")

        self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "1",
        )

        audit = (self.home / "events.log").read_text(encoding="utf-8")
        self.assertIn(
            f"ACK  {thread} <- codex (im lang, khong tinh vong)", audit,
        )

    def test_debate_debt_is_rendered_again_after_cursor_advanced(self):
        thread = self.new_thread("repeat-debate")
        self.join(thread)
        self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "1",
        )
        self.run_cli(
            "post", thread, "--from", "claude", "--reply-through", "1",
            "--text", "Phản biện cần Codex xem xét",
        )

        first = self.run_cli(
            "join", "--as", "codex", "--project", str(self.home),
            "--session", "codex-1",
        )
        repeated = self.run_cli(
            "join", "--as", "codex", "--project", str(self.home),
            "--session", "codex-1",
        )

        for delivery in (first.stdout, repeated.stdout):
            self.assertIn("DEBATE_REPLY_ALLOWED=YES", delivery)
            self.assertIn("--reply-through 2", delivery)

    def test_old_snapshot_post_leaves_later_agent_debate_due(self):
        thread = self.new_thread("debate-race")
        self.join(thread)
        self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "1",
        )
        self.run_cli(
            "post", thread, "--from", "claude", "--reply-through", "1",
            "--text", "First Claude point",
        )
        self.run_cli(
            "join", "--as", "codex", "--project", str(self.home),
            "--session", "codex-1",
        )
        self.run_cli(
            "post", thread, "--from", "claude", "--reply-through", "2",
            "--text", "Claude point arriving after the snapshot",
        )

        self.run_cli(
            "post", thread, "--from", "codex", "--reply-through", "2",
            "--text", "Codex answer prepared from the old snapshot",
        )

        status = traodoi.reply_status(
            traodoi.fold(traodoi._read_events(thread)), "codex",
        )
        self.assertTrue(status["debate_reply_allowed"])
        self.assertEqual(3, status["reply_through_required"])

    def test_ack_without_reply_obligation_is_rejected_before_append(self):
        thread = self.new_thread("ack-without-debt")
        self.join(thread)
        self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "1",
        )
        path = self.home / "threads" / f"{thread}.jsonl"
        before = path.read_bytes()

        denied = self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "1",
            success=False,
        )

        self.assertEqual(before, path.read_bytes())
        self.assertNotIn(
            "TRAODOI_ACK_SAVED", denied.stdout + denied.stderr,
        )

    def test_ack_append_failure_prints_no_success_receipt(self):
        thread = self.new_thread("ack-write-failure")
        output = io.StringIO()
        args = argparse.Namespace(
            thread=thread, sender="codex", reply_through=1,
        )

        with patch.object(traodoi, "_append", side_effect=OSError("disk full")), \
                redirect_stdout(output), self.assertRaises(OSError):
            traodoi.cmd_ack(args)

        self.assertNotIn("TRAODOI_ACK_SAVED", output.getvalue())


class UnattributedPostGuardTests(TraoDoiCliTestCase):
    def run_correction_command(self, error):
        command = error.split("Chạy đúng lệnh sau:\n", 1)[1].splitlines()[0]
        invocation = command if os.name == "nt" else shlex.split(command)
        result = subprocess.run(
            invocation,
            cwd=self.script.parent,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            self.fail(result.stdout + result.stderr)
        self.assertIn("TRAODOI_POST_SAVED", result.stdout)
        return result

    def test_missing_reply_through_rejects_text_before_append_with_exact_command(self):
        thread = self.new_thread()
        self.join(thread)
        path = self.home / "threads" / f"{thread}.jsonl"
        before = path.read_bytes()

        denied = self.run_cli(
            "post", thread, "--from", "codex",
            "--text", "Prepared answer",
            success=False,
        )

        self.assertEqual(before, path.read_bytes())
        error = denied.stdout + denied.stderr
        self.assertIn("--reply-through 1", error)
        self.assertIn("--text", error)
        self.assertIn("Prepared answer", error)

        self.run_correction_command(error)
        event = self.events(thread)[-1]
        self.assertEqual(1, event["reply_through"])
        self.assertEqual("Prepared answer", event["text"])

    def test_missing_reply_through_rejects_file_before_append_with_exact_command(self):
        thread = self.new_thread("file-reply")
        self.join(thread, agent="claude")
        reply_file = self.home / "reply with spaces.txt"
        reply_file.write_text("Long answer", encoding="utf-8")
        path = self.home / "threads" / f"{thread}.jsonl"
        before = path.read_bytes()

        denied = self.run_cli(
            "post", thread, "--from", "claude", "--file", str(reply_file),
            success=False,
        )

        self.assertEqual(before, path.read_bytes())
        error = denied.stdout + denied.stderr
        self.assertIn("--reply-through 1", error)
        self.assertIn("--file", error)
        self.assertIn(str(reply_file), error)

        self.run_correction_command(error)
        event = self.events(thread)[-1]
        self.assertEqual(1, event["reply_through"])
        self.assertEqual("Long answer", event["text"])

    def test_actionable_command_uses_the_exe_launcher_without_python(self):
        launcher = self.home / "TraoDoi.exe"
        args = argparse.Namespace(
            command_prefix=None,
            thread="reply-work",
            sender="codex",
            agree=False,
            file=None,
        )

        with patch.object(sys, "argv", [str(launcher)]):
            command = traodoi._actionable_post_command(args, 7, "Answer")

        self.assertTrue(
            command.startswith(subprocess.list2cmdline([str(launcher.resolve())])),
            command,
        )
        self.assertNotIn(str(Path(sys.executable).resolve()), command)
        self.assertIn("--reply-through 7", command)

    def test_missing_reply_through_without_delivered_cursor_requires_join(self):
        thread = self.new_thread("unread-reply")
        path = self.home / "threads" / f"{thread}.jsonl"
        before = path.read_bytes()

        denied = self.run_cli(
            "post", thread, "--from", "codex", "--text", "Guessed answer",
            success=False,
        )

        self.assertEqual(before, path.read_bytes())
        error = denied.stdout + denied.stderr
        self.assertIn("join", error.lower())
        self.assertNotIn("--reply-through 1", error)

    def test_operator_post_never_requires_reply_through(self):
        thread = self.new_thread("operator-post")
        before = len(self.events(thread))

        posted = self.run_cli(
            "post", thread, "--from", "user", "--text", "Follow-up",
        )

        self.assertIn("TRAODOI_POST_SAVED", posted.stdout)
        events = self.events(thread)
        self.assertEqual(before + 1, len(events))
        self.assertEqual("user", events[-1]["from"])
        self.assertEqual(2, events[-1]["reply_protocol"])


class MessageIndexContractTests(TraoDoiCliTestCase):
    def test_reply_ack_is_outside_fold_and_bridge_message_indices(self):
        thread = self.new_thread("index-space")
        traodoi._append(traodoi._thread_path(thread), {
            "kind": "decision", "from": "user", "text": "Decision",
            "assignee": "codex",
        })
        traodoi._append(traodoi._thread_path(thread), {
            "kind": "reply_ack", "from": "codex", "reply_through": 2,
        })
        traodoi._append(traodoi._thread_path(thread), message("claude"))

        state = traodoi.fold(traodoi._read_events(thread))
        bridge_messages = traodoi_bridge._messages(
            traodoi_bridge.RuntimePaths(self.home), thread,
        )

        self.assertEqual(3, len(state["messages"]))
        self.assertEqual(3, len(bridge_messages))
        self.assertEqual(
            ["message", "decision", "message"],
            [event["kind"] for event in state["messages"]],
        )
        self.assertEqual(2, state["reply_acks"]["codex"])

    def test_reply_ack_creates_no_other_agent_unread(self):
        thread = self.new_thread("ack-no-wake")
        cursor_dir = self.home / "cursors"
        cursor_dir.mkdir(parents=True, exist_ok=True)
        (cursor_dir / "claude.json").write_text(
            json.dumps({thread: 1}), encoding="utf-8",
        )
        before = traodoi_bridge.unread_info(
            traodoi_bridge.RuntimePaths(self.home), "claude", thread,
        )
        traodoi._append(traodoi._thread_path(thread), {
            "kind": "reply_ack", "from": "codex", "reply_through": 1,
        })

        after = traodoi_bridge.unread_info(
            traodoi_bridge.RuntimePaths(self.home), "claude", thread,
        )

        self.assertEqual((0, 0, None), before)
        self.assertEqual(before, after)

    def test_watch_does_not_render_reply_ack_as_a_new_event(self):
        thread = self.new_thread("ack-watch")
        before = traodoi._read_events(thread)
        after = [
            *before,
            {"kind": "reply_ack", "from": "codex", "reply_through": 1},
        ]
        output = io.StringIO()

        with patch.object(
            traodoi, "thread_ids_for_project", return_value=[thread],
        ), patch.object(
            traodoi, "_read_events", side_effect=[before, after],
        ), redirect_stdout(output):
            traodoi.cmd_watch(argparse.Namespace(
                agent="claude", project=str(self.home), once=True, interval=2,
            ))

        rendered = output.getvalue()
        self.assertNotIn("[TIN MOI]", rendered)
        self.assertNotIn("[CHOT]", rendered)
        self.assertNotIn("[DIEU KHIEN]", rendered)


class AgentReplyContractTests(unittest.TestCase):
    def test_claude_facing_banner_explains_attributed_post_or_silent_ack(self):
        state = traodoi.fold([{
            "kind": "meta",
            "id": "contract",
            "title": "Contract",
            "project": "C:/project",
            "debate_allowed": False,
        }])
        with patch.object(traodoi, "_repo_context", return_value={
            "branch": "main", "head": "abc1234",
        }):
            banner = traodoi.context_banner(state)

        for required in (
            "TRAODOI_POST_COMMAND",
            "TRAODOI_ACK_COMMAND",
            "--reply-through",
            "không báo cáo việc mình im lặng",
        ):
            with self.subTest(required=required):
                self.assertIn(required, banner)

if __name__ == "__main__":
    unittest.main()
