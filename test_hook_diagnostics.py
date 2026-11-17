"""Hook lifecycle evidence must survive silent exits without exposing prompt text."""
import io
import json
import os
import shlex
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import test_claude_wake as fixture
import traodoi
import traodoi_bridge as bridge


class HookDiagnosticsTests(unittest.TestCase):
    setUp = fixture.ClaudeWakeTests.setUp
    append = fixture.ClaudeWakeTests.append
    hook = fixture.ClaudeWakeTests.hook

    def records(self):
        path = self.home / 'hook-diagnostics.jsonl'
        self.assertTrue(path.is_file(), 'hook must leave lifecycle evidence')
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]

    def invoke(self, payload):
        output, errors = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(payload)), redirect_stdout(output), redirect_stderr(errors):
            result = traodoi.main(['--home', str(self.home), 'hook', '--timeout', '0'])
        return result, output.getvalue(), errors.getvalue()

    def test_timeout_records_entry_lock_wait_and_exit(self):
        self.assertEqual(0, self.hook()[0])
        rows = self.records()
        self.assertEqual('start', rows[0]['phase'])
        self.assertEqual('Stop', next(row for row in rows if row['phase'] == 'input')['event'])
        self.assertTrue(any(row['phase'] == 'lock_acquired' for row in rows))
        self.assertTrue(any(row['phase'] == 'waiting' for row in rows))
        self.assertEqual(('exit', 'timeout', 0), (rows[-1]['phase'], rows[-1]['reason'], rows[-1]['code']))
        self.assertTrue(all(row['pid'] == os.getpid() and row['time'] and row['version'] for row in rows))

    def test_lock_contention_is_distinct_from_timeout(self):
        with bridge.session_lock(self.paths, 'session'):
            self.assertEqual(0, self.hook()[0])
        rows = self.records()
        self.assertTrue(any(row['phase'] == 'lock_busy' for row in rows))
        self.assertEqual('lock_busy', rows[-1]['reason'])
        self.assertFalse(any(row['phase'] == 'waiting' for row in rows))

    def test_malformed_input_logs_start_and_safe_exception_without_raw_text(self):
        self.assertEqual((0, '', ''), self.invoke('{PRIVATE_PROMPT_SENTINEL'))
        rows = self.records()
        self.assertEqual('start', rows[0]['phase'])
        self.assertEqual('exception', rows[-1]['reason'])
        failure = next(row for row in rows if row['phase'] == 'exception')
        self.assertEqual('JSONDecodeError', failure['error_type'])
        self.assertTrue(failure['stack'])
        self.assertNotIn('PRIVATE_PROMPT_SENTINEL', json.dumps(rows))

    def test_normal_wake_still_returns_two_and_records_revision(self):
        code, error = self.hook(active=False)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_WAKE]', error)
        rows = self.records()
        self.assertEqual(('wake', 2), (rows[-1]['reason'], rows[-1]['code']))
        wake = next(row for row in rows if row['phase'] == 'wake_ready')
        self.assertEqual(('work', 1), (wake['channel'], wake['upto']))

    def test_stale_heartbeat_logs_binding_evidence(self):
        bridge.touch_app(self.paths, self.home, 'work', now=1)
        self.assertEqual(0, self.hook()[0])
        rows = self.records()
        binding = next(row for row in rows if row['phase'] == 'unbound')
        self.assertEqual('heartbeat_stale', binding['reason'])
        self.assertGreater(binding['heartbeat_age'], 30)
        self.assertEqual('timeout', rows[-1]['reason'])

    def test_exception_from_wait_is_logged_without_exception_message(self):
        with patch.object(traodoi, 'wait_for_unread', side_effect=OSError(5, 'PRIVATE_ERROR_SENTINEL')):
            code, error = self.hook()
        self.assertEqual(2, code)
        self.assertIn('TRAODOI_HOOK_ERROR', error)
        self.assertIn('join --as claude', error)
        if os.name == 'nt':
            self.assertIn('--session "session"', error)
        else:
            command = next(line.split('Run: ', 1)[1] for line in error.splitlines() if 'Run: ' in line)
            words = shlex.split(command)
            self.assertEqual(words[words.index('--session') + 1], 'session')
        self.assertNotIn('PRIVATE_ERROR_SENTINEL', error)
        rows = self.records()
        failure = next(row for row in rows if row['phase'] == 'exception')
        self.assertEqual(('OSError', 5), (failure['error_type'], failure['errno']))
        self.assertNotIn('PRIVATE_ERROR_SENTINEL', json.dumps(rows))
        self.assertEqual(('exception', 2), (rows[-1]['reason'], rows[-1]['code']))

    def test_prompt_body_is_never_logged(self):
        from test_hook_payload import human_payload
        payload = dict(hook_event_name='UserPromptSubmit', cwd=str(self.home), session_id='session',
                       prompt='PRIVATE_PROMPT_SENTINEL')
        payload = human_payload(payload, self.home)
        self.assertEqual(0, self.invoke(json.dumps(payload))[0])
        rows = self.records()
        self.assertEqual('prompt_complete', rows[-1]['reason'])
        self.assertNotIn('PRIVATE_PROMPT_SENTINEL', json.dumps(rows))

    def test_log_io_failure_does_not_discard_wake(self):
        (self.home / 'hook-diagnostics.jsonl').mkdir()
        code, error = self.hook(active=False)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_WAKE]', error)

    def test_large_log_keeps_previous_and_accepts_new_lifecycle(self):
        path = self.home / 'hook-diagnostics.jsonl'
        path.write_bytes(b'x' * (2 * 1024 * 1024 + 1))
        self.assertEqual(2, self.hook(active=False)[0])
        self.assertEqual('start', self.records()[0]['phase'])
        self.assertGreater(path.with_suffix('.previous.jsonl').stat().st_size, 2 * 1024 * 1024)

    def test_owner_change_while_waiting_is_logged_and_releases_lock(self):
        payload = dict(hook_event_name='Stop', cwd=str(self.home), session_id='session', stop_hook_active=True)
        def changed(_seconds):
            bridge.bind_session(self.paths, 'claude', self.home, 'new-owner')
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), patch.object(bridge.time, 'sleep', changed):
            self.assertEqual(0, traodoi.main(['--home', str(self.home), 'hook', '--timeout', '5']))
        rows = self.records()
        self.assertTrue(any(row['phase'] == 'waiting' for row in rows))
        self.assertEqual('session_changed', next(row for row in rows if row['phase'] == 'unbound')['reason'])
        self.assertEqual('unbound', rows[-1]['reason'])
        with bridge.session_lock(self.paths, 'session') as lock:
            self.assertIsNotNone(lock)


if __name__ == '__main__':
    unittest.main()
