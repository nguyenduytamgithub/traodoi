"""Real detached worker, private inbox and production bridge state in a fixture."""
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time
import json
import unittest

import traodoi
import traodoi_bridge as bridge
import traodoi_resume as resume
from traodoi_autonomy import set_enabled, stop_policy
import test_initial_connection as fixture


@unittest.skipUnless(sys.platform == 'darwin' and hasattr(select, 'kqueue'), 'Mac parent lifecycle')
class ResumeWorkerTests(unittest.TestCase):
    new_work = fixture.InitialConnectionTests.new_work

    def setUp(self):
        fixture.InitialConnectionTests.setUp(self)
        bridge.bind_session(self.paths, 'claude', self.project, 'resume-owner')
        set_enabled(self.paths.home, self.project, True)
        self.temp_socket = tempfile.TemporaryDirectory(prefix='td-rw-', dir='/tmp')
        self.addCleanup(self.temp_socket.cleanup)
        self.socket_path = str(Path(self.temp_socket.name) / 'inbox')
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.server.close)
        self.server.bind(self.socket_path)
        self.server.listen(2)
        self.server.settimeout(3)
        self.env = dict(os.environ, CLAUDE_CODE_SESSION_ID='resume-owner',
            CLAUDE_CODE_MESSAGING_SOCKET=self.socket_path,
            CLAUDE_CODE_MESSAGING_TOKEN='private-worker-fixture-secret', CLAUDE_PID=str(os.getpid()))
        self.payload = dict(hook_event_name='SessionStart', source='resume',
                            cwd=str(self.project), session_id='resume-owner')

    def arm(self, **changes):
        args = dict(timeout=1.5, environ=self.env)
        args.update(changes)
        child = resume.arm(self.paths, self.payload, str(self.project), 'resume-owner',
            [sys.executable, str(Path(traodoi.__file__).resolve())], **args)
        if child:
            def cleanup():
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=4)
            self.addCleanup(cleanup)
        return child

    def test_arm_returns_quickly_then_first_work_wakes_once_without_binding_or_cursor(self):
        before = self.paths.bindings_file.read_bytes()
        start = time.monotonic()
        child = self.arm()
        self.assertIsNotNone(child)
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertIsNone(self.arm(), 'A second SessionStart must not spawn another worker')
        self.new_work()
        conn, _ = self.server.accept()
        with conn, conn.makefile('rb') as stream:
            received = [json.loads(line) for line in stream]
        self.assertEqual(0, child.wait(timeout=4))
        self.assertEqual(2, len(received))
        self.assertEqual({'type': 'auth', 'token': 'private-worker-fixture-secret'}, received[0])
        wake = received[1]['message']['content']
        self.assertTrue(wake.startswith('[TRAODOI_WAKE] '))
        self.assertLess(len(wake), 600)
        self.assertNotIn('--auto-bind', wake)
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        self.assertFalse((self.paths.home / 'cursors/claude.json').exists())
        self.assertEqual(1, bridge.read_mapping(self.paths.claude_wake_file(self.project))['upto'])
        duplicate = self.arm(timeout=0.2)
        self.assertIsNotNone(duplicate)
        self.assertEqual(0, duplicate.wait(timeout=4))
        self.server.settimeout(0.05)
        with self.assertRaises(TimeoutError):
            self.server.accept()
        for path in self.paths.home.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'private-worker-fixture-secret', path.read_bytes(), str(path))

    def test_compact_child_wrong_env_and_off_never_arm(self):
        for change in (dict(source='compact'), dict(agent_id='subagent'),
                       dict(source='unknown')):
            original = dict(self.payload)
            self.payload.update(change)
            try:
                self.assertIsNone(self.arm())
            finally:
                self.payload = original
        self.assertIsNone(self.arm(environ=dict(self.env, CLAUDE_CODE_SESSION_ID='other')))
        self.assertIsNone(self.arm(environ=dict(self.env, CLAUDE_CODE_MESSAGING_SOCKET=str(self.project))))
        set_enabled(self.paths.home, self.project, False)
        self.assertIsNone(self.arm())

    def test_scope_revocation_stops_without_a_send(self):
        for revoke in ('off', 'stop', 'binding', 'revision'):
            with self.subTest(revoke=revoke):
                set_enabled(self.paths.home, self.project, True)
                bridge.bind_session(self.paths, 'claude', self.project, 'resume-owner')
                child = self.arm()
                self.assertIsNotNone(child)
                if revoke == 'off':
                    set_enabled(self.paths.home, self.project, False)
                elif revoke == 'stop':
                    stop_policy(self.paths.home, self.project)
                elif revoke == 'binding':
                    bridge.bind_session(self.paths, 'claude', self.project, 'replacement')
                else:
                    set_enabled(self.paths.home, self.project, True)
                self.assertEqual(0, child.wait(timeout=4))
                self.assertFalse(self.paths.claude_wake_file(self.project).exists())

    def test_stop_handoff_releases_existing_session_lock(self):
        child = self.arm(timeout=10)
        self.assertIsNotNone(child)
        self.assertTrue(resume.cancel(self.paths, str(self.project), 'resume-owner', timeout=3))
        self.assertEqual(0, child.wait(timeout=4))
        lock = bridge.session_lock(self.paths, 'resume-owner')
        self.assertIsNotNone(lock)
        lock.close()

    def test_parent_death_or_timeout_releases_worker_without_a_wake(self):
        parent = subprocess.Popen(['/bin/sleep', '10'])
        self.addCleanup(lambda: parent.poll() is None and parent.terminate())
        child = self.arm(timeout=10, environ=dict(self.env, CLAUDE_PID=str(parent.pid)))
        self.assertIsNotNone(child)
        parent.terminate()
        parent.wait(timeout=2)
        self.assertEqual(0, child.wait(timeout=4))
        bounded = self.arm(timeout=0.2)
        self.assertIsNotNone(bounded)
        self.assertEqual(0, bounded.wait(timeout=4))
        self.assertFalse(self.paths.claude_wake_file(self.project).exists())

    def test_damaged_lease_is_not_replaced_or_used(self):
        child = self.arm(timeout=0.2)
        self.assertIsNotNone(child)
        path = next((self.paths.home / 'claude_resume').glob('*.json'))
        original = bridge.read_mapping(path)
        child.wait(timeout=4)
        original['pid'] = child.pid  # A finished worker, so only validation blocks a new spawn.
        for change in ('boolean_version', 'boolean_revision'):
            stored = json.loads(json.dumps(original))
            if change == 'boolean_version':
                stored['version'] = True
            else:
                stored['scope']['policy_revision'] = True
            bridge.write_mapping_atomic(path, stored)
            before = path.read_bytes()
            with self.subTest(change=change):
                self.assertIsNone(self.arm())
                self.assertEqual(before, path.read_bytes())

    def test_native_hook_command_exits_without_holding_captured_stdio(self):
        self.addCleanup(resume.cancel, self.paths, str(self.project), 'resume-owner')
        started = time.monotonic()
        result = subprocess.run([sys.executable, str(Path(traodoi.__file__).resolve()),
            '--home', str(self.paths.home), 'hook', '--timeout', '5'],
            input=json.dumps(self.payload), capture_output=True, text=True, env=self.env, timeout=1.5)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertLess(time.monotonic()-started, 1)
        context = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
        self.assertTrue(context)
        logs = (self.paths.home / 'hook-diagnostics.jsonl').read_text()
        rows = [json.loads(line) for line in logs.splitlines()]
        diagnostic = next(row for row in rows if row['phase'] == 'session_start_context')
        self.assertEqual(('resume', len(context)), (diagnostic['source'], diagnostic['context_length']))
        self.assertNotIn('private-worker-fixture-secret', logs)
        self.assertNotIn(context, logs)


if __name__ == '__main__':
    unittest.main()
