import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge
from test_reply_attribution import TraoDoiCliTestCase, command_source
from test_session_fixture import session_args


CONSENSUS = """Giải thích trước khối.
[ĐỒNG THUẬN]
CHỐT: Giữ snapshot đã đọc.
BẰNG CHỨNG: Test cạnh tranh đã kiểm.
ĐÃ LOẠI: Tự nâng mốc.
CHƯA CHẮC: Không bảo đảm suy luận luôn đúng.
CHỦ DỰ ÁN CẦN LÀM: Duyệt phạm vi.
"""


class DiscussionDeliveryTests(TraoDoiCliTestCase):
    def post(self, thread, snapshot, text="Trả lời", *extra, success=True):
        return self.run_cli("post", thread, "--from", "codex",
                            "--reply-through", str(snapshot), "--text", text,
                            *extra, success=success)

    def metadata(self, output, key):
        return next(line.split("=", 1)[1] for line in output.splitlines()
                    if line.startswith(key + "="))

    def begin_discussion(self):
        thread = self.new_thread()
        self.run_cli("post", thread, "--from", "user", "--discussion", "--text",
                     "[THẢO LUẬN] Rà soát")
        return thread

    def peer_reply_pending(self, thread):
        self.post(thread, 1, "Visible owner answer")
        self.run_cli("post", thread, "--from", "claude", "--reply-through", "2",
                     "--text", "Peer point")

    def test_used_snapshot_cannot_append_again_even_with_new_debt(self):
        thread = self.new_thread()
        self.post(thread, 1)
        self.run_cli("post", thread, "--from", "user", "--text", "Tin mới")
        before = self.events(thread)
        denied = self.post(thread, 1, success=False)
        self.assertEqual(before, self.events(thread))
        self.assertIn("join", denied.stderr.lower())
        self.assertNotIn("TRAODOI_POST_SAVED", denied.stdout)
        self.assertNotIn("TRAODOI_POST_COMMAND", denied.stdout + denied.stderr)

    def test_ack_watermark_also_supersedes_post_snapshot(self):
        thread = self.new_thread()
        self.peer_reply_pending(thread)
        self.run_cli("ack", thread, "--from", "codex", "--reply-through", "3")
        before = self.events(thread)
        self.post(thread, 3, success=False)
        self.assertEqual(before, self.events(thread))

    def test_missing_snapshot_cannot_bypass_watermark_after_debt_cleared(self):
        thread = self.begin_discussion()
        self.post(thread, 2, "Visible owner answer")
        before = self.events(thread)
        denied = self.run_cli("post", thread, "--from", "codex", "--text", "No snapshot",
                              success=False)
        self.assertEqual(before, self.events(thread))
        self.assertNotIn("TRAODOI_POST_SAVED", denied.stdout)

    def test_old_consensus_cannot_end_discussion_restarted_after_its_snapshot(self):
        thread = self.begin_discussion()
        self.run_cli("post", thread, "--from", "claude", "--reply-through", "2", "--text", "Peer phân tích")
        self.join(thread)
        self.run_cli("post", thread, "--from", "user", "--discussion", "--text", "[THẢO LUẬN] Yêu cầu mới")
        before = self.events(thread)
        self.post(thread, 3, CONSENSUS, "--agree", success=False)
        self.assertEqual(before, self.events(thread))
        posted = self.post(thread, 3, "Trả lời trước yêu cầu mới")
        observed = json.loads(self.metadata(posted.stdout, "TRAODOI_POST_STATE"))
        self.assertTrue(observed["user_reply_due"])
        self.assertTrue(observed["discussion_active"])

    def test_old_consensus_keeps_unread_peer_disagreement_actionable(self):
        thread = self.begin_discussion()
        self.run_cli("allow", thread, "--by", "user", "--off")
        self.run_cli("post", thread, "--from", "user", "--discussion", "--text", "Điều tra tiếp.")
        self.join(thread)
        self.run_cli("post", thread, "--from", "claude", "--reply-through", "3",
                     "--text", "New evidence contradicts the proposal")
        before = self.events(thread)
        self.post(thread, 3, CONSENSUS, "--agree", success=False)
        self.assertEqual(before, self.events(thread))
        result = self.post(thread, 3, "Trao đổi trên snapshot cũ")
        observed = json.loads(self.metadata(result.stdout, "TRAODOI_POST_STATE"))
        self.assertTrue(observed["discussion_active"])
        self.assertTrue(observed["debate_reply_allowed"])

    def test_windows_case_alias_cannot_bypass_thread_lock(self):
        if os.name != "nt":
            self.skipTest("Windows case-insensitive filesystem")
        thread = self.new_thread("lock-case")
        before = self.events(thread)
        with traodoi._thread_write_transaction(thread):
            code = "import traodoi; traodoi.THREAD_WRITE_TIMEOUT=.05; traodoi.main()"
            result = subprocess.run([sys.executable, "-c", code, "post", thread.upper(),
                                     "--from", "codex", "--reply-through", "1", "--text", "Alias"],
                                    cwd=self.script.parent, env=self.env, capture_output=True,
                                    text=True, encoding="utf-8", timeout=10)
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertEqual(before, self.events(thread))

    def test_receipt_distinguishes_saved_old_snapshot_from_new_debt(self):
        thread = self.new_thread()
        self.join(thread)
        self.run_cli("post", thread, "--from", "user", "--text", "Tin đến sau")
        posted = self.post(thread, 1)
        state = json.loads(self.metadata(posted.stdout, "TRAODOI_POST_STATE"))
        self.assertEqual(1, state["saved_through"])
        self.assertEqual(3, state["observed_through"])
        self.assertTrue(state["user_reply_due"])
        self.assertFalse(state["debate_reply_allowed"])
        self.assertNotIn("TRAODOI_POST_COMMAND", posted.stdout)
        self.assertNotIn("TRAODOI_DECISION=", posted.stdout)

    def test_parallel_posts_cannot_both_commit_same_snapshot(self):
        thread = self.new_thread()
        command = [sys.executable, str(self.script), *session_args(self.home,
            ["post", thread, "--from", "codex", "--reply-through", "1", "--text", "Race"])]
        children = [subprocess.Popen(command, env=self.env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8")
                    for _ in range(6)]
        results = [child.communicate(timeout=15) for child in children]
        self.assertEqual(1, sum(child.returncode == 0 for child in children), results)
        self.assertEqual(1, sum(e.get("from") == "codex" for e in self.events(thread)))

    def test_ack_in_flight_serializes_against_post(self):
        thread = self.new_thread()
        self.peer_reply_pending(thread)
        ready, release = self.home / "ready", self.home / "release"
        code = """
import sys, time
from pathlib import Path
import traodoi
original = traodoi._append
def gated(path, record):
    if record.get('kind') == 'reply_ack':
        Path(sys.argv[1]).touch()
        deadline = time.monotonic() + 10
        while not Path(sys.argv[2]).exists():
            if time.monotonic() > deadline: raise RuntimeError('test gate timed out')
            time.sleep(.01)
    return original(path, record)
traodoi._append = gated
traodoi.main(['ack', sys.argv[3], '--from', 'codex', '--reply-through', '3', '--session', 'codex-1'])
"""
        child = subprocess.Popen([sys.executable, "-c", code, str(ready), str(release), thread],
                                 cwd=self.script.parent, env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(ready.exists())
            post = subprocess.Popen([sys.executable, str(self.script), "post", thread,
                                     "--from", "codex", "--reply-through", "3",
                                     "--text", "Must not overtake ACK", "--session", "codex-1"], env=self.env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            release.touch()
            output = post.communicate(timeout=15)
            self.assertNotEqual(0, post.returncode, output)
        finally:
            release.touch()
            ack_output = child.communicate(timeout=15)
        self.assertEqual(0, child.returncode, ack_output)
        self.assertEqual(2, sum(e.get("from") == "codex" for e in self.events(thread)))

    def test_busy_thread_fails_without_append(self):
        thread = self.new_thread()
        before = self.events(thread)
        holder = traodoi_bridge.session_lock(traodoi.RuntimePaths(self.home),
                                             "thread-write:" + os.path.normcase(os.path.abspath(traodoi._thread_path(thread))))
        self.assertIsNotNone(holder)
        try:
            code = "import traodoi; traodoi.THREAD_WRITE_TIMEOUT=.05; traodoi.main()"
            result = subprocess.run([sys.executable, "-c", code, "post", thread,
                                     "--from", "codex", "--reply-through", "1",
                                     "--text", "Busy"], cwd=self.script.parent, env=self.env,
                                    capture_output=True, text=True, encoding="utf-8", timeout=10)
        finally:
            holder.close()
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertEqual(before, self.events(thread))
        self.assertNotIn("TRAODOI_POST_SAVED", result.stdout)
        self.post(thread, 1)

    def test_append_error_releases_lock_and_emits_no_receipt(self):
        thread = self.new_thread()
        args = traodoi.build_parser().parse_args(session_args(self.home,
            ["post", thread, "--from", "codex", "--reply-through", "1", "--text", "X"]))
        output = io.StringIO()
        with patch.object(traodoi, "_append", side_effect=OSError("disk full")), \
                redirect_stdout(output), self.assertRaises(OSError):
            traodoi.cmd_post(args)
        self.assertNotIn("TRAODOI_POST_SAVED", output.getvalue())
        self.post(thread, 1)

    def test_committed_post_with_lost_output_cannot_be_written_twice(self):
        thread = self.new_thread()
        args = traodoi.build_parser().parse_args(session_args(self.home,
            ["post", thread, "--from", "codex", "--reply-through", "1", "--text", "Saved"]))
        with patch("builtins.print", side_effect=OSError("output lost")), self.assertRaises(OSError):
            traodoi.cmd_post(args)
        self.assertEqual(1, sum(e.get("from") == "codex" for e in self.events(thread)))
        self.post(thread, 1, success=False)
        self.assertEqual(1, sum(e.get("from") == "codex" for e in self.events(thread)))

    def test_explicit_consensus_with_leading_prose_does_not_end_discussion(self):
        thread = self.begin_discussion()
        self.run_cli("post", thread, "--from", "claude", "--reply-through", "2", "--text", "Peer đã kiểm tra.")
        posted = self.post(thread, 3, CONSENSUS, "--agree")
        state = traodoi.fold(self.events(thread))
        self.assertTrue(traodoi.discussion_active(state))
        self.assertEqual("open", state["status"])
        self.assertEqual(0, sum(e.get("kind") == "decision" for e in self.events(thread)))
        observation = json.loads(self.metadata(posted.stdout, "TRAODOI_POST_STATE"))
        self.assertTrue(observation["discussion_active"])

    def test_consensus_text_without_explicit_operation_is_ordinary_text(self):
        thread = self.begin_discussion()
        self.post(thread, 2, CONSENSUS.split("\n", 1)[1])
        self.assertTrue(traodoi.discussion_active(traodoi.fold(self.events(thread))))

    def test_missing_empty_or_quoted_consensus_sections_append_nothing(self):
        thread = self.begin_discussion()
        before = self.events(thread)
        for body in ("[ĐỒNG THUẬN]\nĐồng ý", CONSENSUS.replace("Duyệt phạm vi.", ""),
                     "```\n" + CONSENSUS + "```", 
                     "\n".join("> " + line for line in CONSENSUS.splitlines())):
            with self.subTest(body=body):
                denied = self.post(thread, 2, body, "--agree", success=False)
                self.assertEqual(before, self.events(thread))
                self.assertNotIn("TRAODOI_POST_SAVED", denied.stdout)

    def test_join_generates_file_post_and_consensus_with_identical_snapshot(self):
        thread = self.begin_discussion()
        early = self.join(thread).stdout
        self.assertNotIn("TRAODOI_CONSENSUS_COMMAND=", early)
        self.run_cli("post", thread, "--from", "claude", "--reply-through", "2", "--text", "Peer phản biện.")
        joined = self.join(thread).stdout
        reply_file = Path(self.metadata(joined, "TRAODOI_REPLY_FILE"))
        normal = command_source(self.metadata(joined, "TRAODOI_POST_COMMAND"))
        agree = command_source(self.metadata(joined, "TRAODOI_CONSENSUS_COMMAND"))
        self.assertNotIn("TRAODOI_ACK_COMMAND=", joined)
        self.assertTrue(reply_file.is_absolute())
        self.assertFalse(reply_file.exists())
        for command in (normal, agree):
            self.assertIn("--reply-through 3", command)
        for command in (normal, agree):
            self.assertIn("--file", command)
            self.assertNotIn("--text", command)
        self.assertIn("--agree", agree)
        reply_file.write_text("Không được ghi đè", encoding="utf-8")
        self.join(thread)
        self.assertEqual("Không được ghi đè", reply_file.read_text(encoding="utf-8"))
        self.run_cli("post", thread, "--from", "codex", "--reply-through", "3", "--text", "Codex phản hồi.")
        other = self.metadata(self.join(thread, "claude").stdout, "TRAODOI_REPLY_FILE")
        self.assertNotEqual(str(reply_file), other)

    def test_generated_powershell_command_preserves_body_metacharacters(self):
        if os.name != "nt":
            self.skipTest("PowerShell acceptance")
        # A dollar and apostrophe in the home also exercise argument quoting.
        self.home = self.home / "Nhà $x & O'Brien"
        self.home.mkdir()
        self.env["TRAODOI_HOME"] = str(self.home)
        traodoi._set_bus(self.home)
        thread = self.new_thread()
        joined = self.join(thread).stdout
        path = Path(self.metadata(joined, "TRAODOI_REPLY_FILE"))
        body = 'Tiếng Việt\nC$: $(throw "INJECTED") ` & | ; < > "\'\n[ĐỒNG THUẬN] chỉ trích dẫn'
        path.write_text(body, encoding="utf-8")
        command = self.metadata(joined, "TRAODOI_POST_COMMAND")
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                                 "-Command", command], env=self.env,
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(body, self.events(thread)[-1]["text"])


if __name__ == "__main__":
    unittest.main()
