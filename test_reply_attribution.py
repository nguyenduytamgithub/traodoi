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

def assert_policy_context_only(case, output):
    """Awareness is informational; it never delivers channel content or task authority."""
    if output.lstrip().startswith('{'):
        context = json.loads(output)['hookSpecificOutput']['additionalContext']
    else:
        context = output
    case.assertIn('TRAODOI_AUTONOMY=OFF', context)
    case.assertIn('TRAODOI_COMPOSE_COMMAND=', context)
    for forbidden in ('TRAODOI_CONNECTION=', 'TRAODOI_DECISION=', 'TRAODOI_DISCUSSION=',
                      'TRAODOI_REWORK=', 'TRAODOI_TASK=', 'TRAODOI_CYCLE=', 'TRAODOI_REPLY_FILE=',
                      'TRAODOI_POST_COMMAND=', 'TRAODOI_ACK_COMMAND=', 'TRAODOI_REPORT_COMMAND=',
                      'TRAODOI_REVIEW_COMMAND=', 'TRAODOI_REVIEW_PENDING=', 'USER_REPLY_DUE=',
                      'DEBATE_REPLY_ALLOWED='):
        case.assertNotIn(forbidden, context)
    case.assertFalse(any(line.startswith('| ') for line in context.splitlines()))



def message(sender, *, protocol=2, reply_through=None, text="x"):
    event = {"kind": "message", "from": sender, "text": text}
    if protocol is not None:
        event["reply_protocol"] = protocol
    if reply_through is not None:
        event["reply_through"] = reply_through
    return event



def command_source(command):
    """Decode only for assertions; execution tests use the emitted command intact."""
    if ' -EncodedCommand ' in command:
        import base64
        return base64.b64decode(command.rsplit(' -EncodedCommand ', 1)[1]).decode('utf-16le')
    return command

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
        self.assertTrue(traodoi.reply_status(state, "codex")["user_reply_due"])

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
        from test_session_fixture import session_args
        args = session_args(self.home, args)
        # No body comes from stdin here: an inherited open pipe would make
        # `post` without --text wait for EOF forever (traodoi._text_from_args).
        result = subprocess.run(
            [sys.executable, str(self.script), *args],
            cwd=self.script.parent,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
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
    def peer_reply_pending(self, thread):
        self.run_cli("post", thread, "--from", "codex", "--reply-through", "1",
                     "--text", "Visible answer to the owner")
        self.run_cli("post", thread, "--from", "claude", "--reply-through", "2",
                     "--text", "Peer point for Codex")

    def metadata_line(self, output, name):
        return next(
            line for line in output.splitlines()
            if line.startswith(name + "=")
        )

    def test_join_freezes_same_reply_through_in_post_and_ack_commands(self):
        thread = self.new_thread()
        self.peer_reply_pending(thread)

        joined = self.join(thread)

        post = self.metadata_line(joined.stdout, "TRAODOI_POST_COMMAND")
        ack = self.metadata_line(joined.stdout, "TRAODOI_ACK_COMMAND")
        self.assertIn("--reply-through 3", command_source(post))
        self.assertIn("--reply-through 3", command_source(ack))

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

    def test_ack_is_durable_silent_and_clears_only_peer_debt(self):
        thread = self.new_thread()
        self.peer_reply_pending(thread)
        self.join(thread)

        acked = self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "3",
        )

        self.assertIn("TRAODOI_ACK_SAVED", acked.stdout)
        events = self.events(thread)
        self.assertEqual("reply_ack", events[-1]["kind"])
        state = traodoi.fold(events)
        self.assertEqual(3, len(state["messages"]))
        self.assertFalse(traodoi.reply_status(state, "codex")["user_reply_due"])
        repeated = self.run_cli(
            "join", "--as", "codex", "--project", str(self.home),
            "--session", "codex-1",
        )
        assert_policy_context_only(self, repeated.stdout)

    def test_ack_leaves_an_operational_audit_event(self):
        thread = self.new_thread("ack-audit")
        self.peer_reply_pending(thread)

        self.run_cli(
            "ack", thread, "--from", "codex", "--reply-through", "3",
        )

        audit = (self.home / "events.log").read_text(encoding="utf-8")
        self.assertIn(
            f"ACK  {thread} <- codex (im lang, khong tinh vong)", audit,
        )

    def test_debate_debt_is_rendered_again_after_cursor_advanced(self):
        thread = self.new_thread("repeat-debate")
        self.join(thread)
        self.run_cli(
            "post", thread, "--from", "codex", "--reply-through", "1",
            "--text", "Visible answer to the owner",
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
            self.assertIn("--reply-through 3", command_source(self.metadata_line(delivery, "TRAODOI_POST_COMMAND")))

    def test_old_snapshot_post_leaves_later_agent_debate_due(self):
        thread = self.new_thread("debate-race")
        self.join(thread)
        self.run_cli(
            "post", thread, "--from", "codex", "--reply-through", "1",
            "--text", "Visible answer to the owner",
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
            "post", thread, "--from", "claude", "--reply-through", "3",
            "--text", "Claude point arriving after the snapshot",
        )

        self.run_cli(
            "post", thread, "--from", "codex", "--reply-through", "3",
            "--text", "Codex answer prepared from the old snapshot",
        )

        status = traodoi.reply_status(
            traodoi.fold(traodoi._read_events(thread)), "codex",
        )
        self.assertTrue(status["debate_reply_allowed"])
        self.assertEqual(4, status["reply_through_required"])

    def test_ack_without_reply_obligation_is_rejected_before_append(self):
        thread = self.new_thread("ack-without-debt")
        self.join(thread)
        self.run_cli(
            "post", thread, "--from", "codex", "--reply-through", "1",
            "--text", "Visible answer to the owner",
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
        self.peer_reply_pending(thread)
        output = io.StringIO()
        args = argparse.Namespace(
            thread=thread, sender="codex", reply_through=3, session="codex-1",
        )

        with patch.object(traodoi, "_append", side_effect=OSError("disk full")), \
                redirect_stdout(output), self.assertRaises(OSError):
            traodoi.cmd_ack(args)

        self.assertNotIn("TRAODOI_ACK_SAVED", output.getvalue())


class UnattributedPostGuardTests(TraoDoiCliTestCase):
    def test_missing_snapshot_requires_join_even_when_cursor_has_advanced(self):
        for from_file in (False, True):
            with self.subTest(from_file=from_file):
                thread = self.new_thread("missing-file" if from_file else "missing-text")
                self.join(thread)
                path = self.home / "threads" / f"{thread}.jsonl"
                before = path.read_bytes()
                body_path = self.home / "prepared.txt"
                body_path.write_text("Prepared answer", encoding="utf-8")
                body_args = ("--file", str(body_path)) if from_file else ("--text", "Prepared answer")
                denied = self.run_cli("post", thread, "--from", "codex", *body_args, success=False)
                self.assertEqual(before, path.read_bytes())
                error = denied.stdout + denied.stderr
                self.assertIn("join", error.lower())
                self.assertNotIn("--reply-through 1", error)
                self.assertNotIn("Prepared answer", error)
                self.assertNotIn("TRAODOI_POST_COMMAND=", error)

    def test_generated_command_uses_exe_launcher_and_file_without_python(self):
        args = argparse.Namespace(command_prefix=[str(self.home / "TraoDoi.exe")], agent="codex")
        command = command_source(traodoi._assigned_report_command(args, "work", 7, "done"))
        self.assertIn("TraoDoi.exe", command)
        self.assertNotIn(str(Path(sys.executable).resolve()), command)
        self.assertIn("--decision-index 7", command)
        self.assertIn("--file", command)
        self.assertNotIn("--text", command)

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
