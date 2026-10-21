"""Real generated commands through Windows PowerShell and Git Bash.

The fixture only writes beneath TemporaryDirectory. Shared by EXE acceptance.
"""
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BODY = 'Tiếng Việt: giữ nguyên\n$env:HOME $(throw "INJECTED") ` & | ; "\'\\\nDòng cuối'


def metadata(output, name):
    return next(line.split("=", 1)[1] for line in output.splitlines()
                if line.startswith(name + "="))


def inner_command(command):
    match = re.fullmatch(
        r"powershell\.exe -NoProfile -NonInteractive -EncodedCommand ([A-Za-z0-9+/=]+)",
        command,
    )
    if not match:
        raise AssertionError("Generated command is not shell-neutral EncodedCommand: " + command)
    return base64.b64decode(match[1], validate=True).decode("utf-16le")


class ShellTransportMixin:
    """Unittest assertions shared with the compiled runtime harness."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="traodoi-shell-accept-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "Nhà kiểm thử $x & O'Brien"
        (self.home / "threads").mkdir(parents=True)
        self.env = {**os.environ, "TRAODOI_HOME": str(self.home),
                    "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

    def run_cli(self, *args):
        from test_session_fixture import session_args
        args = session_args(self.home, args)
        result = subprocess.run(
            [*self.command_prefix, "--home", str(self.home), *args],
            env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def new_thread(self, thread, decision=False):
        (self.home / thread).mkdir()
        now = datetime.now().astimezone().isoformat()
        events = [
            {"kind": "meta", "id": thread, "title": "Isolated shell acceptance",
             "project": os.path.normcase(str((self.home / thread).resolve())),
             "debate_allowed": False, "max_rounds": 3,
             "decider": "user", "opener": "user", "created_at": now},
            {"kind": "message", "from": "user", "reply_protocol": 2,
             "text": "Yêu cầu kiểm thử", "at": now},
        ]
        if decision:
            events.append({"kind": "decision", "from": "user", "assignee": "codex",
                           "text": "Chỉ thực hiện trong fixture", "at": now})
        path = self.home / "threads" / (thread + ".jsonl")
        path.write_text("".join(json.dumps(event, ensure_ascii=False) + "\n"
                                for event in events), encoding="utf-8")
        output = self.run_cli(
            "next", "--for", "codex", "--project", str(self.home / thread),
            "--timeout", "1", "--quiet",
        )
        return path, output

    def run_generated(self, command, shell, path, success):
        # The published command is passed unchanged to each real outer shell.
        argv = ([str(GIT_BASH), "-c", command] if shell == "bash" else
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command])
        before = path.read_bytes()
        result = subprocess.run(argv, env=self.env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=45)
        output = result.stdout + result.stderr
        if success:
            self.assertEqual(0, result.returncode, output)
        else:
            self.assertNotEqual(0, result.returncode, output)
            self.assertNotRegex(output, r"TRAODOI_(POST|ACK|REPORT)_SAVED")
            self.assertEqual(before, path.read_bytes(), "Failed command mutated thread")
        return output

    def records(self, path):
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def peer_ack_offer(self, thread):
        path, _ = self.new_thread(thread)
        self.run_cli('allow', thread, '--by', 'user')
        self.run_cli('post', thread, '--from', 'codex', '--reply-through', '1', '--text', 'Owner answer')
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '2', '--text', 'Peer point')
        read = self.run_cli('next', '--for', 'codex', '--project', str(self.home / thread),
                            '--timeout', '1', '--quiet')
        return path, read

    def test_post_exact_utf8_missing_file_and_replay(self):
        for shell in ("bash", "powershell"):
            with self.subTest(shell=shell):
                thread = "post-" + shell
                path, read = self.new_thread(thread)
                command = metadata(read, "TRAODOI_POST_COMMAND")
                self.assertIn("--reply-through 1", inner_command(command))
                self.assertNotIn("--text", inner_command(command))
                body_file = Path(metadata(read, "TRAODOI_REPLY_FILE"))
                self.assertFalse(body_file.exists())
                self.run_generated(command, shell, path, success=False)
                body_file.write_text(BODY, encoding="utf-8")
                output = self.run_generated(command, shell, path, success=True)
                self.assertIn(f"TRAODOI_POST_SAVED thread={thread} from=codex ", output)
                receipt = json.loads(metadata(output, "TRAODOI_POST_STATE"))
                self.assertEqual(thread, receipt["thread"])
                self.assertEqual("codex", receipt["from"])
                self.assertEqual(1, receipt["saved_through"])
                self.assertEqual(BODY, self.records(path)[-1]["text"])
                self.assertEqual(1, self.records(path)[-1]["reply_through"])
                self.run_generated(command, shell, path, success=False)

    def test_post_keeps_frozen_snapshot_when_new_user_message_arrives(self):
        for shell in ("bash", "powershell"):
            with self.subTest(shell=shell):
                thread = "stale-post-" + shell
                path, read = self.new_thread(thread)
                command = metadata(read, "TRAODOI_POST_COMMAND")
                self.assertIn("--reply-through 1", inner_command(command))
                self.run_cli("post", thread, "--from", "user", "--text", "Tin mới")
                Path(metadata(read, "TRAODOI_REPLY_FILE")).write_text(BODY, encoding="utf-8")
                output = self.run_generated(command, shell, path, success=True)
                receipt = json.loads(metadata(output, "TRAODOI_POST_STATE"))
                self.assertEqual(1, receipt["saved_through"])
                self.assertTrue(receipt["user_reply_due"])
                self.assertEqual(1, self.records(path)[-1]["reply_through"])
                self.assertEqual(BODY, self.records(path)[-1]["text"])
                self.run_generated(command, shell, path, success=False)

    def test_ack_receipt_and_replay(self):
        for shell in ("bash", "powershell"):
            with self.subTest(shell=shell):
                thread = "ack-" + shell
                path, read = self.peer_ack_offer(thread)
                command = metadata(read, "TRAODOI_ACK_COMMAND")
                self.assertIn("--reply-through 3", inner_command(command))
                output = self.run_generated(command, shell, path, success=True)
                self.assertIn(f"TRAODOI_ACK_SAVED thread={thread} from=codex through=3 ", output)
                self.assertEqual("reply_ack", self.records(path)[-1]["kind"])
                self.assertEqual(3, self.records(path)[-1]["reply_through"])
                self.run_generated(command, shell, path, success=False)

    def test_ack_does_not_upgrade_frozen_snapshot(self):
        for shell in ("bash", "powershell"):
            with self.subTest(shell=shell):
                thread = "stale-ack-" + shell
                path, read = self.peer_ack_offer(thread)
                command = metadata(read, "TRAODOI_ACK_COMMAND")
                self.assertIn("--reply-through 3", inner_command(command))
                self.run_cli("post", thread, "--from", "user", "--text", "Tin mới")
                self.run_generated(command, shell, path, success=False)

    def test_report_exact_utf8_missing_file_and_replay(self):
        for shell in ("bash", "powershell"):
            with self.subTest(shell=shell):
                thread = "report-" + shell
                path, read = self.new_thread(thread, decision=True)
                command = metadata(read, "TRAODOI_REPORT_COMMAND")
                script = inner_command(command)
                self.assertIn("--decision-index 2", script)
                self.assertNotIn("--text", script)
                body_file = Path(metadata(read, "TRAODOI_REPORT_FILE"))
                self.assertIn(str(body_file).replace("'", "''"), script)
                self.assertFalse(body_file.exists())
                self.run_generated(command, shell, path, success=False)
                body_file.write_text(BODY, encoding="utf-8-sig")
                output = self.run_generated(command, shell, path, success=True)
                self.assertIn(f"TRAODOI_REPORT_SAVED thread={thread} from=codex decision=2 status=done ", output)
                self.assertEqual(BODY, self.records(path)[-1]["text"])
                self.assertEqual(2, self.records(path)[-1]["decision_index"])
                self.assertEqual("report", self.records(path)[-1]["kind"])
                self.run_generated(command, shell, path, success=False)


@unittest.skipUnless(os.name == "nt" and GIT_BASH.is_file(), "Windows and Git Bash required")
class SourceCommandTransportTests(ShellTransportMixin, unittest.TestCase):
    command_prefix = [sys.executable, str(Path(__file__).with_name("traodoi.py").resolve())]

    def test_generated_launcher_waits_for_gui_process_and_preserves_nonzero_exit(self):
        # Windows GUI-subsystem native programs do not set LASTEXITCODE when
        # invoked as a bare PowerShell statement. WScript is an OS fixture for
        # that process contract; it only sleeps briefly and returns a known code.
        import traodoi
        gui = Path(os.environ['SystemRoot']) / 'System32' / 'wscript.exe'
        if not gui.is_file():
            self.skipTest('Windows Script Host GUI fixture unavailable')
        script = self.home / 'exit-seven.vbs'
        script.write_text('WScript.Sleep 150\nWScript.Quit 7\n', encoding='ascii')
        parts = [str(gui), '//B', '//NoLogo', str(script)]
        direct = subprocess.run(parts, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(7, direct.returncode, 'OS GUI fixture must return its known failure')
        command = traodoi._shell_command(parts)
        for shell in ('bash', 'powershell'):
            with self.subTest(shell=shell):
                argv = ([str(GIT_BASH), '-c', command] if shell == 'bash' else
                        ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                         command + '; exit $LASTEXITCODE'])
                result = subprocess.run(argv, env=self.env, capture_output=True,
                                        text=True, encoding='utf-8', timeout=15)
                self.assertEqual(7, result.returncode, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
