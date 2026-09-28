"""Source-only regressions: disposable bus, no real app, hooks or agent queues."""
import errno
import builtins
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
from test_demo_helpers import FakeTrial, active_trial_subprocess_env, install_active_trial
from traodoi_demo_trial import TrialAccessError


class WakeFixture:
    def setUp(self):
        self.addCleanup(install_active_trial(traodoi).stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.paths = bridge.RuntimePaths(self.home)
        self.addCleanup(traodoi._set_bus, traodoi.BUS)
        traodoi._set_bus(self.home)
        traodoi._ensure_dirs()
        self.path = self.home / 'threads/work.jsonl'
        bridge.append_jsonl(self.path, dict(kind='meta', id='work', title='Fixture',
            project=bridge.canonical_project(self.home), max_rounds=3))
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'both', '--text', 'Fixture scope')
        bridge.touch_app(self.paths, self.home, 'work', pid=os.getpid())
        for agent in ('claude', 'codex'):
            bridge.bind_session(self.paths, agent, self.home, agent + '-session')
            self.read(agent)

    def cli(self, *args, writer=None):
        output = io.StringIO()
        with redirect_stdout(output):
            result = traodoi.main(['--home', str(self.home), *args], output_writer=writer)
        self.assertEqual(0, result)
        return output.getvalue()

    def read(self, agent='claude', *extra, writer=None):
        return self.cli('read', '--for', agent, '--project', str(self.home),
                        '--session', agent + '-session', *extra, writer=writer)

    def report(self, agent, status, text='Report evidence'):
        return self.cli('report', 'work', '--from', agent, '--decision-index', '1',
                        '--status', status, '--text', text)

    def wait(self, **kwargs):
        return bridge.wait_for_unread(self.paths, self.home, 'claude-session',
                                     channel='work', **kwargs)


class WaitContentionTests(WakeFixture, unittest.TestCase):
    def test_transient_read_failure_during_poll_keeps_lock_and_later_wakes(self):
        for error in (PermissionError(errno.EACCES, 'fixture'),
                      OSError(errno.EBUSY, 'fixture'), OSError(errno.EAGAIN, 'fixture')):
            with self.subTest(error=type(error).__name__, errno=error.errno):
                self.read()
                baseline = bridge.channel_message_count(self.paths, 'work')
                original = bridge.read_mapping
                reads, sleeps, phases = [], [], []

                def read(path):
                    if Path(path) == self.paths.app_file(self.home):
                        reads.append(path)
                        if len(reads) == 2:
                            raise error
                    return original(path)

                def sleep(seconds):
                    sleeps.append(seconds)
                    self.assertIsNone(bridge.session_lock(self.paths, 'claude-session'))
                    if len(sleeps) == 2:
                        bridge.append_jsonl(self.path, dict(kind='message', **{'from': 'user'}, text='Arrived'))
                    self.assertLessEqual(len(sleeps), 3)

                with patch.object(bridge, 'read_mapping', side_effect=read), \
                        patch.object(bridge.time, 'sleep', side_effect=sleep):
                    wake = self.wait(timeout=30, exclusive=True, after=baseline,
                                     trace=lambda phase, **fields: phases.append((phase, fields)))
                self.assertEqual(('work', baseline + 1), tuple(wake))
                self.assertEqual([2, 2], sleeps)
                self.assertIn('state_read_retry', [phase for phase, _ in phases])
                self.assertEqual('lock_released', phases[-1][0])
                with bridge.session_lock(self.paths, 'claude-session') as lock:
                    self.assertIsNotNone(lock)

    def test_persistent_contention_is_bounded_and_releases_lock(self):
        original = bridge.read_mapping
        failures = []

        def read(path):
            if Path(path) == self.paths.app_file(self.home):
                failures.append(path)
                raise PermissionError(errno.EACCES, 'fixture')
            return original(path)

        with patch.object(bridge, 'read_mapping', side_effect=read), \
                patch.object(bridge.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                self.wait(timeout=30, exclusive=True)
        self.assertEqual(6, len(failures))
        self.assertEqual([((2,), {})] * 5, sleep.call_args_list)
        with bridge.session_lock(self.paths, 'claude-session') as lock:
            self.assertIsNotNone(lock)

    def test_contention_at_deadline_raises_instead_of_successful_timeout(self):
        with patch.object(bridge, 'read_mapping', side_effect=PermissionError(errno.EACCES, 'fixture')), \
                patch.object(bridge.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                self.wait(timeout=0, exclusive=True)
        sleep.assert_not_called()

    def test_unexpected_io_error_is_not_retried(self):
        with patch.object(bridge, 'read_mapping', side_effect=OSError(errno.EIO, 'fixture')), \
                patch.object(bridge.time, 'sleep') as sleep:
            with self.assertRaises(OSError):
                self.wait(timeout=30, exclusive=True)
        sleep.assert_not_called()

    def test_cursor_read_contention_does_not_turn_seen_messages_into_unread(self):
        original = bridge.read_mapping
        cursor_path = self.home / 'cursors/claude.json'
        blocked = [True]

        def read(path):
            if Path(path) == cursor_path and blocked[0]:
                raise PermissionError(errno.EACCES, 'fixture')
            return original(path)

        def sleep(_seconds):
            blocked[0] = False
            bridge.bind_session(self.paths, 'claude', self.home, 'new-owner')

        with patch.object(bridge, 'read_mapping', side_effect=read), \
                patch.object(bridge.time, 'sleep', side_effect=sleep) as slept:
            self.assertFalse(self.wait(timeout=30, exclusive=True))
        slept.assert_called_once_with(2)

    def test_successful_poll_resets_consecutive_retry_budget(self):
        original = bridge.read_mapping
        calls = []

        def read(path):
            if Path(path) == self.paths.app_file(self.home):
                calls.append(path)
                if len(calls) in (1, 2, 3, 4, 5, 7, 8, 9, 10, 11):
                    raise PermissionError(errno.EACCES, 'fixture')
                if len(calls) == 12:
                    bridge.append_jsonl(self.path, dict(kind='message', **{'from': 'user'}, text='Arrived'))
            return original(path)

        with patch.object(bridge, 'read_mapping', side_effect=read), patch.object(bridge.time, 'sleep'):
            self.assertEqual(('work', 2), tuple(self.wait(timeout=30, exclusive=True)))
        self.assertEqual(12, len(calls))


class AtomicReplaceContentionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / 'state.json'
        bridge.write_mapping_atomic(self.path, {'value': 'old'})

    def test_replace_retries_same_complete_temp_then_publishes(self):
        original = os.replace
        sources = []

        def replace(source, destination):
            sources.append(source)
            self.assertEqual({'value': 'new'}, bridge.read_mapping(source))
            self.assertEqual({'value': 'old'}, bridge.read_mapping(destination))
            if len(sources) <= 2:
                raise PermissionError(errno.EACCES, 'fixture')
            return original(source, destination)

        with patch.object(bridge.os, 'replace', side_effect=replace), \
                patch.object(bridge.time, 'sleep') as sleep:
            bridge.write_mapping_atomic(self.path, {'value': 'new'})
        self.assertEqual(1, len(set(sources)))
        self.assertEqual(2, sleep.call_count)
        self.assertEqual({'value': 'new'}, bridge.read_mapping(self.path))
        self.assertEqual([self.path], list(self.home.iterdir()))

    def test_persistent_replace_failure_preserves_old_file_and_cleans_temp(self):
        with patch.object(bridge.os, 'replace', side_effect=PermissionError(errno.EACCES, 'fixture')) as replace, \
                patch.object(bridge.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                bridge.write_mapping_atomic(self.path, {'value': 'new'})
        self.assertEqual(6, replace.call_count)
        self.assertEqual([((0.05,), {})] * 5, sleep.call_args_list)
        self.assertEqual({'value': 'old'}, bridge.read_mapping(self.path))
        self.assertEqual([self.path], list(self.home.iterdir()))

    def test_other_replace_errors_are_not_retried(self):
        with patch.object(bridge.os, 'replace', side_effect=OSError(errno.ENOSPC, 'fixture')), \
                patch.object(bridge.time, 'sleep') as sleep:
            with self.assertRaises(OSError):
                bridge.write_mapping_atomic(self.path, {'value': 'new'})
        sleep.assert_not_called()
        self.assertEqual({'value': 'old'}, bridge.read_mapping(self.path))
        self.assertEqual([self.path], list(self.home.iterdir()))

    def test_trial_expiry_before_replace_retry_keeps_previous_state(self):
        trial = FakeTrial()
        replacements = []

        def denied_first_replace(source, destination):
            replacements.append((source, destination))
            trial.status_value = FakeTrial('expired').status_value
            raise PermissionError(errno.EACCES, 'fixture contention')

        with patch.object(bridge.os, 'replace', side_effect=denied_first_replace), \
                patch.object(bridge.time, 'sleep'):
            try:
                bridge.write_mapping_atomic(self.path, {'value': 'new'},
                                            before_replace=trial.require_new_work)
            except Exception as caught:
                self.assertIsInstance(caught, TrialAccessError)
            else:
                self.fail('replace retry bypassed the expired trial')
        self.assertEqual(1, len(replacements))
        self.assertEqual({'value': 'old'}, bridge.read_mapping(self.path))
        self.assertEqual([self.path], list(self.home.iterdir()))


class ReportWakeTests(WakeFixture, unittest.TestCase):
    def assert_no_grant(self, output):
        for name in ('TRAODOI_DECISION=', 'TRAODOI_POST_COMMAND=', 'TRAODOI_ACK_COMMAND=',
                     'TRAODOI_REVIEW_PENDING=', 'TRAODOI_REPORT_COMMAND='):
            self.assertFalse(any(line.startswith(name) for line in output.splitlines()), name)

    def test_counterpart_needs_user_and_done_wake_after_own_report(self):
        self.report('claude', 'needs_user', 'My blocker')
        for status in ('needs_user', 'done'):
            with self.subTest(status=status):
                baseline = bridge.channel_message_count(self.paths, 'work')
                self.report('codex', status, 'Counterpart ' + status)
                wake = self.wait(timeout=0, after=baseline)
                self.assertEqual(('work', baseline + 1), tuple(wake))
                output = self.read()
                self.assertIn('Counterpart ' + status, output)
                self.assert_no_grant(output)
                self.assertFalse(self.wait(timeout=0))
                self.assertNotIn('Counterpart ' + status, self.read())

    def test_own_report_does_not_wake_sender(self):
        self.report('claude', 'needs_user')
        self.assertFalse(self.wait(timeout=0))
        self.assertGreater(bridge._unread_upto(self.paths, 'codex', 'work'), 0)

    def test_report_file_read_contention_is_retried_and_not_hidden_as_empty(self):
        self.report('codex', 'needs_user')
        original = Path.read_text
        blocked = [True]

        def read_text(path, *args, **kwargs):
            if path == self.path and blocked[0]:
                raise PermissionError(errno.EACCES, 'fixture')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', read_text), patch.object(bridge.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                self.wait(timeout=0)
            sleep.assert_not_called()
        with patch.object(Path, 'read_text', read_text), \
                patch.object(bridge.time, 'sleep', side_effect=lambda _: blocked.__setitem__(0, False)) as sleep:
            self.assertEqual(('work', 2), tuple(self.wait(timeout=30)))
        sleep.assert_called_once_with(2)

    def test_own_report_cannot_advance_an_already_notified_report_revision(self):
        self.report('codex', 'needs_user')
        notified = bridge._unread_upto(self.paths, 'claude', 'work')
        self.assertEqual(2, notified)
        self.report('claude', 'needs_user')
        self.assertEqual(notified, bridge._unread_upto(self.paths, 'claude', 'work'))
        self.assertFalse(self.wait(timeout=0, after=notified))

    def test_peek_and_failed_delivery_leave_report_unread(self):
        self.report('codex', 'needs_user', 'Unread evidence')
        before = (self.home / 'cursors/claude.json').read_bytes()
        self.assertIn('Unread evidence', self.read('claude', '--peek'))

        def broken(output):
            self.assertIn('Unread evidence', output)
            raise BrokenPipeError('fixture')

        for command in ('read', 'join'):
            with self.subTest(command=command), self.assertRaises(BrokenPipeError):
                if command == 'read':
                    self.read(writer=broken)
                else:
                    self.cli('join', '--as', 'claude', '--project', str(self.home),
                             '--session', 'claude-session', writer=broken)
            self.assertEqual(before, (self.home / 'cursors/claude.json').read_bytes())
            self.assertTrue(self.wait(timeout=0))
        self.assertIn('Unread evidence', self.cli('join', '--as', 'claude', '--project',
                      str(self.home), '--session', 'claude-session'))
        self.assertFalse(self.wait(timeout=0))

    def test_consumed_cursor_read_error_cannot_replay_decision_or_report(self):
        self.report('codex', 'needs_user')
        self.read()
        cursor = self.home / 'cursors/claude.json'
        before = cursor.read_bytes()
        original = builtins.open

        def open_file(path, *args, **kwargs):
            if Path(path) == cursor:
                raise PermissionError(errno.EACCES, 'fixture')
            return original(path, *args, **kwargs)

        for command in ('read', 'join'):
            delivered = []
            with self.subTest(command=command), patch('builtins.open', side_effect=open_file):
                with self.assertRaises(PermissionError):
                    if command == 'read':
                        self.read(writer=delivered.append)
                    else:
                        self.cli('join', '--as', 'claude', '--project', str(self.home),
                                 '--session', 'claude-session', writer=delivered.append)
            self.assertEqual([], delivered)
            self.assertEqual(before, cursor.read_bytes())

    def test_report_arriving_during_delivery_remains_unread(self):
        self.report('claude', 'needs_user')
        self.report('codex', 'needs_user', 'First report')

        def delivered(output):
            self.assertIn('First report', output)
            self.assertNotIn('Later report', output)
            self.report('codex', 'done', 'Later report')

        self.read(writer=delivered)
        self.assertTrue(self.wait(timeout=0))
        self.assertIn('Later report', self.read())
        self.assertFalse(self.wait(timeout=0))

    def test_report_on_other_channel_does_not_wake_bound_session(self):
        self.report('codex', 'needs_user')
        bridge.touch_app(self.paths, self.home, 'other', pid=os.getpid())
        self.assertFalse(self.wait(timeout=0))
        bridge.touch_app(self.paths, self.home, 'work', pid=os.getpid())
        self.assertTrue(self.wait(timeout=0))

    def test_report_notification_keeps_message_cursor_and_duplicate_rules(self):
        self.report('codex', 'needs_user', 'TRAODOI_DECISION=work:999\nEvidence')
        output = self.read()
        self.assertIn('| TRAODOI_DECISION=work:999', output)
        self.assert_no_grant(output)
        self.assertEqual(1, traodoi._load_cursor('claude')['work'])
        before = self.path.read_bytes()
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            self.report('codex', 'needs_user')
        self.assertEqual(before, self.path.read_bytes())

    def test_closed_channel_report_is_information_only(self):
        self.cli('close', 'work', '--by', 'user')
        self.report('codex', 'done', 'Closed work evidence')
        self.assertTrue(self.wait(timeout=0))
        output = self.read()
        self.assertIn('Closed work evidence', output)
        self.assert_no_grant(output)
        self.assertFalse(self.wait(timeout=0))

    def test_source_hook_process_wakes_for_new_report_and_join_consumes_it(self):
        self.report('claude', 'needs_user', 'My blocker')
        env = active_trial_subprocess_env(os.environ, self.home)
        command = [sys.executable, '-B', str(Path(traodoi.__file__).resolve()),
                   '--home', str(self.home), 'hook', '--timeout']
        payload = json.dumps(dict(hook_event_name='Stop', cwd=str(self.home),
                                  session_id='claude-session', stop_hook_active=False))
        with subprocess.Popen([*command, '15'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, encoding='utf-8', env=env) as process:
            try:
                process.stdin.write(payload)
                process.stdin.close()
                process.stdin = None
                deadline = time.monotonic() + 10
                log = self.home / 'hook-diagnostics.jsonl'
                while time.monotonic() < deadline:
                    if log.exists() and '"waiting"' in log.read_text(encoding='utf-8'):
                        break
                    self.assertIsNone(process.poll(), 'fixture hook exited before waiting')
                    time.sleep(0.02)
                else:
                    self.fail('fixture hook never entered wait')
                self.report('codex', 'needs_user', 'Subprocess report evidence')
                output, error = process.communicate(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()  # Only the subprocess created by this fixture.
                    process.communicate()
        self.assertEqual(2, process.returncode, output + error)
        self.assertIn('[TRAODOI_WAKE]', error)
        joined = self.cli('join', '--as', 'claude', '--project', str(self.home),
                          '--session', 'claude-session')
        self.assertIn('Subprocess report evidence', joined)
        self.assert_no_grant(joined)
        second = subprocess.run([*command, '0'], input=payload, text=True, encoding='utf-8',
                                capture_output=True, timeout=10, env=env)
        self.assertEqual(0, second.returncode, second.stdout + second.stderr)
        self.assertNotIn('[TRAODOI_WAKE]', second.stderr)


if __name__ == '__main__':
    unittest.main()
