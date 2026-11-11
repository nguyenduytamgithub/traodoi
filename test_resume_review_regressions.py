"""Review regressions against real detached workers in disposable bridge homes.

These private sockets exercise our transport and hook integration. Native Claude
receipt/self-join and installed-runtime acceptance remain separate, pending proof.
"""
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import traodoi
import traodoi_bridge as bridge
import traodoi_resume as resume
from traodoi_autonomy import set_enabled
import test_initial_connection as fixture


@unittest.skipUnless(sys.platform == 'darwin' and hasattr(select, 'kqueue'),
                     'Mac detached worker integration')
class ResumeReviewRegressionTests(unittest.TestCase):
    new_work = fixture.InitialConnectionTests.new_work

    def setUp(self):
        fixture.InitialConnectionTests.setUp(self)
        self.session = 'resume-review-owner'
        bridge.bind_session(self.paths, 'claude', self.project, self.session)
        set_enabled(self.paths.home, self.project, True)
        inbox = tempfile.TemporaryDirectory(prefix='td-review-', dir='/tmp')
        self.addCleanup(inbox.cleanup)
        self.address = Path(inbox.name) / 'inbox'
        self.server = self.make_server()
        self.env = dict(os.environ, CLAUDE_CODE_SESSION_ID=self.session,
            CLAUDE_PID=str(os.getpid()), CLAUDE_CODE_MESSAGING_SOCKET=str(self.address),
            CLAUDE_CODE_MESSAGING_TOKEN='isolated-review-fixture-value')
        self.payload = dict(hook_event_name='SessionStart', source='resume',
            cwd=str(self.project), session_id=self.session)
        self.command = [sys.executable, '-B', str(Path(traodoi.__file__).resolve()),
            '--home', str(self.paths.home)]
        self.addCleanup(resume.cancel, self.paths, str(self.project), self.session)

    def make_server(self):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(str(self.address))
        server.listen(2)
        return server

    def arm(self, timeout=2):
        child = resume.arm(self.paths, self.payload, str(self.project), self.session,
            self.command[:3], timeout=timeout, environ=self.env)
        self.assertIsNotNone(child, 'Valid isolated owner/inbox must arm a worker')
        def cleanup():
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=4)
        self.addCleanup(cleanup)
        return child

    def wait_listening(self, child):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if self.paths.claude_listener_file(self.project, self.session).is_file():
                return
            self.assertIsNone(child.poll(), 'Worker exited before entering its wait')
            time.sleep(0.02)
        self.fail('Isolated worker did not enter its wait')

    def receive_frames(self, server, timeout=2):
        server.settimeout(timeout)
        connection, _ = server.accept()
        connection.settimeout(timeout)
        with connection, connection.makefile('rb') as stream:
            return [json.loads(line) for line in stream]

    def test_session_start_finishes_while_another_process_holds_project_transaction(self):
        # A blocking project-lock acquisition in arm() regresses first-prompt latency.
        blocked = False
        with bridge._project_state_transaction(self.paths, self.project):
            child = subprocess.Popen([*self.command, 'hook', '--timeout', '0.2'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=self.env)
            try:
                out, err = child.communicate(json.dumps(self.payload), timeout=0.75)
            except subprocess.TimeoutExpired:
                blocked = True
        if blocked:
            try:
                out, err = child.communicate(timeout=3)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate(timeout=3)
        self.assertFalse(blocked,
            'SessionStart waited for the contended project lock before exiting')
        self.assertEqual(0, child.returncode, err)
        self.assertEqual('SessionStart', json.loads(out)['hookSpecificOutput']['hookEventName'])

    def test_missing_inbox_before_connect_leaves_unread_eligible_after_socket_returns(self):
        # Advancing the receipt for a definite pre-connect failure loses this wake.
        child = self.arm()
        self.wait_listening(child)
        self.address.unlink()
        self.new_work()
        self.assertEqual(0, child.wait(timeout=4))
        premature_receipt = self.paths.claude_wake_file(self.project).is_file()

        replacement = self.make_server()
        next_child = self.arm(timeout=0.4)
        try:
            frames = self.receive_frames(replacement, timeout=1)
        except TimeoutError:
            frames = []
        self.assertEqual(0, next_child.wait(timeout=4))
        self.assertTrue(frames,
            'Restored own inbox received no wake for unread revision 1; '
            f'pre-connect failure had saved a receipt: {premature_receipt}')
        self.assertFalse(premature_receipt,
            'A definite unavailable result must not advance the wake receipt')
        self.assertEqual(['auth', 'user'], [frame['type'] for frame in frames])
        self.assertEqual(1, bridge._unread_upto(self.paths, 'claude', 'first'))

    def test_next_ordinary_stop_does_not_repeat_a_successful_resume_wake(self):
        # Socket wakes start ordinary turns; their next Stop need not be active.
        child = self.arm()
        self.new_work()
        frames = self.receive_frames(self.server)
        self.assertEqual(0, child.wait(timeout=4))
        self.assertEqual(1, sum(frame.get('type') == 'user' for frame in frames))
        self.assertEqual(1, bridge._unread_upto(self.paths, 'claude', 'first'))
        payload = dict(hook_event_name='Stop', cwd=str(self.project),
            session_id=self.session, stop_hook_active=False)
        result = subprocess.run([*self.command, 'hook', '--timeout', '0.2'],
            input=json.dumps(payload), capture_output=True, text=True,
            env=self.env, timeout=4)
        self.assertNotIn('[TRAODOI_WAKE] CHƯA ĐỌC:', result.stderr,
            'The ordinary Stop repeated the already-sent resume wake')
        self.assertIn('NHẮC MỘT LẦN',result.stderr,
            'Ignored resume wake still needs the existing one reminder')
        self.assertEqual(2, result.returncode, result.stderr)


if __name__ == '__main__':
    unittest.main()
