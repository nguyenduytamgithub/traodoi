"""Incident 2026-10-05: keep only the existing owner's idle listener alive."""
import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import time
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture
import test_hook_worktree as worktree_fixture


class ListenerRecoveryTests(unittest.TestCase):
    setUp = fixture.InitialConnectionTests.setUp
    new_work = fixture.InitialConnectionTests.new_work

    def set_owner(self):
        bridge.bind_session(self.paths, 'claude', self.project, 'owner')

    def unavailable(self, reason):
        if reason == 'heartbeat_stale':
            bridge.touch_app(self.paths, self.project, '', now=time.time() - 90)
        else:
            self.paths.app_file(self.project).unlink()

    def hook(self, event='Stop', active=False):
        payload = dict(hook_event_name=event, cwd=str(self.project), session_id='owner',
                       stop_hook_active=active)
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_hook(argparse.Namespace(timeout=1, listen=True))
        return code, out.getvalue(), err.getvalue()

    def test_idle_listener_survives_stale_missing_restart_and_wakes_exact_owner(self):
        self.set_owner()
        before = self.paths.bindings_file.read_bytes()
        transitions = iter(['heartbeat_stale', 'app_missing', 'restart'])
        def advance(_):
            step = next(transitions)
            self.new_work() if step == 'restart' else self.unavailable(step)
        with patch.object(bridge.time, 'sleep', side_effect=advance):
            wake = bridge.wait_for_unread(self.paths, self.project, 'owner',
                                          timeout=1, exclusive=True, channel='')
        self.assertEqual(bridge.ClaudeWake('first', 1), wake)
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        with bridge.session_lock(self.paths, 'owner') as lock:
            self.assertIsNotNone(lock)

    def test_stop_starting_offline_waits_for_restart_without_binding(self):
        self.new_work()
        for reason in ('heartbeat_stale', 'app_missing'):
            with self.subTest(reason=reason):
                with redirect_stdout(io.StringIO()):
                    traodoi.main(['--home', str(self.paths.home), 'post', 'first', '--from', 'user',
                                  '--text', 'New message for ' + reason])
                bridge.touch_app(self.paths, self.project, '')
                self.set_owner()
                self.unavailable(reason)
                before = self.paths.bindings_file.read_bytes()
                with patch.object(bridge.time, 'sleep', side_effect=lambda _: bridge.touch_app(
                        self.paths, self.project, 'first')):
                    code, out, err = self.hook()
                self.assertEqual(2, code)
                self.assertIn('[TRAODOI_WAKE]', err)
                self.assertEqual('', out)
                self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_offline_listener_stops_when_persisted_owner_changes(self):
        self.set_owner()
        self.unavailable('app_missing')
        def change_owner(_):
            bindings = bridge.read_mapping(self.paths.bindings_file)
            bindings['projects'][bridge.canonical_project(self.project)]['claude_session'] = 'replacement'
            bridge.write_mapping_atomic(self.paths.bindings_file, bindings)
        with patch.object(bridge.time, 'sleep', side_effect=change_owner):
            self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=1))
        self.assertEqual('replacement', bridge.read_mapping(self.paths.bindings_file)
                         ['projects'][bridge.canonical_project(self.project)]['claude_session'])

    def test_unowned_offline_session_never_waits_or_claims(self):
        self.unavailable('app_missing')
        with patch.object(bridge.time, 'sleep', side_effect=AssertionError('unowned wait')):
            self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=1))

    def test_missing_app_recovery_retains_wake_receipt_and_only_wakes_new_message(self):
        self.new_work()
        self.set_owner()
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 1))
        self.unavailable('app_missing')
        steps = []
        def advance(_):
            steps.append(len(steps))
            if len(steps) == 1:
                bridge.touch_app(self.paths, self.project, 'first')
            else:
                with redirect_stdout(io.StringIO()):
                    traodoi.main(['--home', str(self.paths.home), 'post', 'first', '--from', 'user',
                                  '--text', 'New after restart'])
        with patch.object(bridge.time, 'sleep', side_effect=advance):
            code, _, err = self.hook(active=True)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_WAKE]', err)
        self.assertEqual(2, bridge.read_mapping(self.paths.claude_wake_file(self.project))['upto'])

    def test_offline_wait_is_bounded_and_does_not_wake_for_stale_messages(self):
        self.new_work()
        self.set_owner()
        self.unavailable('heartbeat_stale')
        traces = []
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0,
            trace=lambda phase, **kw: traces.append((phase, kw))))
        self.assertIn('timeout', [phase for phase, _ in traces])

    def test_restart_through_empty_channel_keeps_receipt_until_new_message(self):
        self.new_work()
        self.set_owner()
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 1))
        bridge.touch_app(self.paths, self.project, 'first', now=time.time() - 90)
        steps = iter(['empty', 'restore', 'message'])
        def advance(_):
            step = next(steps)
            if step != 'message':
                bridge.touch_app(self.paths, self.project, '' if step == 'empty' else 'first')
            else:
                with redirect_stdout(io.StringIO()):
                    traodoi.main(['--home', str(self.paths.home), 'post', 'first', '--from', 'user',
                                  '--text', 'New revision'])
        with patch.object(bridge.time, 'sleep', side_effect=advance):
            wake = bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=1,
                                         channel='first', after=1)
        self.assertEqual(bridge.ClaudeWake('first', 2), wake)


class OfflineWorktreeDiagnosticsTests(unittest.TestCase):
    setUp = worktree_fixture.HookWorktreeTests.setUp
    append = worktree_fixture.HookWorktreeTests.append
    git = worktree_fixture.HookWorktreeTests.git
    hook = worktree_fixture.HookWorktreeTests.hook

    def test_offline_root_is_resolved_and_real_reason_is_logged(self):
        bridge.touch_app(self.paths, self.home, 'work', pid=48024, now=time.time() - 90)
        before = self.paths.bindings_file.read_bytes()
        self.assertEqual(0, self.hook()[0])
        rows = [json.loads(line) for line in (self.home / 'hook-diagnostics.jsonl')
                .read_text(encoding='utf8').splitlines()]
        unbound = next(row for row in rows if row['phase'] == 'unbound')
        self.assertEqual('heartbeat_stale', unbound['reason'])
        self.assertEqual(bridge.canonical_project(self.home), unbound['project'])
        self.assertEqual(48024, unbound['app_pid'])
        self.assertTrue(any(row.get('hook_cwd') == str(self.worktree) for row in rows))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_compose_names_offline_root_reason_without_grant_or_write(self):
        for reason in ('heartbeat_stale', 'app_missing'):
            with self.subTest(reason=reason):
                if reason == 'heartbeat_stale':
                    bridge.touch_app(self.paths, self.home, 'work', now=time.time() - 90)
                else:
                    self.paths.app_file(self.home).unlink()
                before = self.paths.bindings_file.read_bytes()
                thread_before = (self.home / 'threads/work.jsonl').read_bytes()
                with self.assertRaises(SystemExit) as error:
                    traodoi.cmd_compose(argparse.Namespace(agent='claude', project=str(self.worktree),
                                                          session='session'))
                self.assertIn(reason, str(error.exception))
                self.assertIn(bridge.canonical_project(self.home), str(error.exception))
                self.assertEqual(before, self.paths.bindings_file.read_bytes())
                self.assertEqual(thread_before, (self.home / 'threads/work.jsonl').read_bytes())


if __name__ == '__main__':
    unittest.main()
