"""Compiled execution-to-review acceptance, isolated from all live sessions.

Usage: python accept_review_exe.py <absolute path to TraoDoi.exe>
The source dry-run entry point is run_suite([sys.executable, absolute_script]).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import traodoi_bridge as bridge
from test_command_transport import BODY, GIT_BASH, ShellTransportMixin, inner_command, metadata


class ReviewAcceptance(unittest.TestCase):
    setUp = ShellTransportMixin.setUp
    run_cli = ShellTransportMixin.run_cli
    run_generated = ShellTransportMixin.run_generated
    records = ShellTransportMixin.records

    def read(self, project, agent="claude"):
        return self.run_cli(
            "read", "--for", agent, "--project", str(project),
            "--session", project.name + "-" + agent,
        )

    def hook(self, project, thread, expected):
        # A real, still-running owner PID; no GUI or live application is touched.
        bridge.touch_app(bridge.RuntimePaths(self.home), project, thread, pid=os.getpid())
        payload = {"hook_event_name": "Stop", "cwd": str(project),
                   "session_id": thread + "-claude", "stop_hook_active": True}
        result = subprocess.run(
            [*self.command_prefix, "--home", str(self.home), "hook", "--timeout", "0"],
            input=json.dumps(payload), env=self.env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        output = result.stdout + result.stderr
        self.assertEqual(expected, result.returncode, output)
        if expected == 2:
            self.assertIn("[TRAODOI_WAKE]", output)
        else:
            self.assertNotIn("[TRAODOI_WAKE]", output)
            self.assertNotIn("TRAODOI_REVIEW_PENDING=", output)
        return output

    def prepare_review(self, thread, shell):
        project = self.home / thread
        project.mkdir()
        path = self.home / "threads" / (thread + ".jsonl")
        path.write_text(json.dumps({"kind": "meta", "id": thread,
            "title": "Nghiệm thu review", "max_rounds": 3,
            "project": os.path.normcase(str(project.resolve())),
            "decider": "user", "opener": "user"}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        self.run_cli("decide", thread, "--by", "user", "--assignee", "codex",
                     "--text", "Chỉ thực hiện trong fixture")
        paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(paths, project, thread, pid=os.getpid())
        for agent in ("codex", "claude"):
            bridge.bind_session(paths, agent, project, thread + "-" + agent)
        execution = self.read(project, "codex")
        self.read(project, "claude")  # Consume the decision before done arrives.
        for agent in ("codex", "claude"):
            cursor = json.loads((self.home / "cursors" / (agent + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(1, cursor[thread])
        self.hook(project, thread, 0)
        command = metadata(execution, "TRAODOI_REPORT_COMMAND")
        self.assertIn("--decision-index 1", inner_command(command))
        Path(metadata(execution, "TRAODOI_REPORT_FILE")).write_text(BODY, encoding="utf-8")
        output = self.run_generated(command, shell, path, success=True)
        self.assertIn(f"TRAODOI_REPORT_SAVED thread={thread} from=codex decision=1 status=done ", output)
        self.assertEqual("execution", self.records(path)[-1]["report_type"])
        self.hook(project, thread, 2)
        joined = self.run_cli("join", "--as", "claude", "--project", str(project),
                              "--session", thread + "-claude")
        read = self.read(project)
        for output in (joined, read):
            self.assertIn(f"TRAODOI_REVIEW_PENDING={thread}:1", output)
            self.assertNotIn("TRAODOI_DECISION=", output)
            self.assertNotIn("TRAODOI_POST_COMMAND=", output)
            self.assertNotIn("TRAODOI_ACK_COMMAND=", output)
            self.assertIn("USER_REPLY_DUE=NO", output)
            self.assertIn("DEBATE_REPLY_ALLOWED=NO", output)
            for suffix in ("", "_NEEDS_USER"):
                script = inner_command(metadata(output, "TRAODOI_REVIEW" + suffix + "_COMMAND"))
                self.assertIn("--decision-index 1", script)
                self.assertIn("--review", script)
                self.assertNotIn("--text", script)
        return path, project, read

    def assert_no_offer_or_debt(self, project):
        for agent in ("claude", "codex"):
            output = self.read(project, agent)
            self.assertNotIn("TRAODOI_REVIEW_PENDING=", output)
            self.assertNotIn("TRAODOI_REVIEW_COMMAND=", output)
            self.assertNotIn("TRAODOI_POST_COMMAND=", output)
            self.assertNotIn("TRAODOI_ACK_COMMAND=", output)
            self.assertNotIn("USER_REPLY_DUE=YES", output.splitlines())
            self.assertNotIn("DEBATE_REPLY_ALLOWED=YES", output.splitlines())

    def test_done_wakes_consumed_cursor_and_exactly_one_review_ends_offer(self):
        for shell in ("bash", "powershell"):
            for status, suffix in (("done", ""), ("needs_user", "_NEEDS_USER")):
                with self.subTest(shell=shell, status=status):
                    thread = "review-" + shell + "-" + status
                    path, project, read = self.prepare_review(thread, shell)
                    for variant in ("", "_NEEDS_USER"):
                        Path(metadata(read, "TRAODOI_REVIEW" + variant + "_FILE")).write_text(BODY, encoding="utf-8")
                    command = metadata(read, "TRAODOI_REVIEW" + suffix + "_COMMAND")
                    output = self.run_generated(command, shell, path, success=True)
                    self.assertIn(f"TRAODOI_REPORT_SAVED thread={thread} from=claude decision=1 status={status} ", output)
                    self.assertIn(" report_type=review", output)
                    saved = self.records(path)[-1]
                    self.assertEqual("review", saved["report_type"])
                    self.assertEqual(status, saved["status"])
                    self.assertEqual(1, saved["decision_index"])
                    self.assertEqual(BODY, saved["text"])
                    for variant in ("", "_NEEDS_USER"):
                        self.run_generated(metadata(read, "TRAODOI_REVIEW" + variant + "_COMMAND"),
                                           shell, path, success=False)
                    self.hook(project, thread, 0)
                    self.assert_no_offer_or_debt(project)

    def test_close_reopen_and_new_decision_reject_old_generated_review(self):
        for shell in ("bash", "powershell"):
            for cancellation in ("close", "decision"):
                with self.subTest(shell=shell, cancellation=cancellation):
                    thread = "stale-" + shell + "-" + cancellation
                    path, project, read = self.prepare_review(thread, shell)
                    command = metadata(read, "TRAODOI_REVIEW_COMMAND")
                    Path(metadata(read, "TRAODOI_REVIEW_FILE")).write_text(BODY, encoding="utf-8")
                    if cancellation == "close":
                        self.run_cli("close", thread, "--by", "user")
                        self.run_generated(command, shell, path, success=False)
                        self.run_cli("reopen", thread, "--by", "user")
                    else:
                        self.run_cli("decide", thread, "--by", "user", "--assignee", "codex",
                                     "--text", "Quyết định mới trong fixture")
                    self.run_generated(command, shell, path, success=False)
                    self.assertNotIn("TRAODOI_REVIEW_PENDING=", self.read(project))


def run_suite(command_prefix):
    """Reusable source dry run; the public CLI below accepts only a verified EXE."""
    class RuntimeReviewAcceptance(ReviewAcceptance):
        pass
    RuntimeReviewAcceptance.command_prefix = list(command_prefix)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RuntimeReviewAcceptance)
    return unittest.TextTestRunner(verbosity=2).run(suite)


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("Pass exactly one absolute path to TraoDoi.exe")
    if os.name != "nt" or not GIT_BASH.is_file():
        raise SystemExit("Windows and Git Bash are required")
    exe = Path(sys.argv[1]).resolve(strict=True)
    verified = subprocess.run([str(exe), "--exe-verify-runtime", str(exe.parent)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if verified.returncode:
        raise SystemExit("Runtime manifest verification failed:\n" + verified.stdout + verified.stderr)
    print("Runtime manifest verified:", exe)
    return 0 if run_suite([str(exe)]).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
