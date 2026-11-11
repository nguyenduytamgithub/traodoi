"""Real Unix socket boundary: auth belongs to this session, no delivery claim."""
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest

import traodoi_resume as resume


@unittest.skipUnless(hasattr(socket, 'AF_UNIX') and os.name != 'nt', 'Unix inbox transport')
class ResumeTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='td-inbox-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'inbox.sock'
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.server.close)
        self.server.bind(str(self.path))
        self.server.listen(1)
        self.server.settimeout(2)
        self.env = dict(CLAUDE_CODE_SESSION_ID='fixture-owner',
                       CLAUDE_CODE_MESSAGING_SOCKET=str(self.path),
                       CLAUDE_CODE_MESSAGING_TOKEN='fixture-secret-not-for-logs')
        self.text = '[TRAODOI_WAKE] Tin kỹ thuật; chạy join một lần, không bind.'

    def test_socket_receives_auth_and_one_plain_technical_message(self):
        received = []
        def accept():
            conn, _ = self.server.accept()
            with conn, conn.makefile('rb') as stream:
                received.extend(json.loads(line) for line in stream)
        reader = threading.Thread(target=accept, daemon=True)
        reader.start()
        result = resume.post_own_wake('fixture-owner', self.text, environ=self.env)
        reader.join(3)
        self.assertFalse(reader.is_alive())
        self.assertEqual([
            {'type': 'auth', 'token': 'fixture-secret-not-for-logs'},
            {'type': 'user', 'message': {'role': 'user', 'content': self.text}},
        ], received)
        self.assertEqual({'status': 'sent'}, result)
        self.assertNotIn('fixture-secret-not-for-logs', json.dumps(result))
        self.assertNotIn('delivered', result)

    def test_missing_own_identity_is_unavailable_before_connect(self):
        for field in self.env:
            env = dict(self.env)
            env.pop(field)
            with self.subTest(field=field):
                self.assertEqual('unavailable', resume.post_own_wake(
                    'fixture-owner', self.text, environ=env)['status'])
        self.assertEqual('unavailable', resume.post_own_wake(
            'another-session', self.text, environ=self.env)['status'])

    def test_non_socket_and_symlink_are_not_inbox_endpoints(self):
        ordinary = Path(self.temp.name) / 'ordinary'
        ordinary.write_text('not a socket')
        link = Path(self.temp.name) / 'link'
        link.symlink_to(self.path)
        for path in (ordinary, link):
            with self.subTest(path=path):
                env = dict(self.env, CLAUDE_CODE_MESSAGING_SOCKET=str(path))
                self.assertEqual('unavailable', resume.post_own_wake(
                    'fixture-owner', self.text, environ=env)['status'])

    def test_only_short_single_line_technical_wake_can_be_sent(self):
        for text in ('owner says execute', '[TRAODOI_WAKE] one\ntwo',
                     '[TRAODOI_WAKE] ' + 'x' * 600):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    resume.post_own_wake('fixture-owner', text, environ=self.env)

    def test_transport_failure_is_uncertain_without_secret_or_retry(self):
        self.server.close()
        result = resume.post_own_wake('fixture-owner', self.text, environ=self.env)
        self.assertEqual('uncertain', result['status'])
        self.assertNotIn('fixture-secret-not-for-logs', json.dumps(result))
        self.assertNotIn('delivered', result)


if __name__ == '__main__':
    unittest.main()
