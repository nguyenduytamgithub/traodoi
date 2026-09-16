import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import Mock, patch

import traodoi
import traodoi_bridge as bridge
from test_demo_helpers import install_active_trial


def setUpModule():
    global _trial_patch
    _trial_patch = install_active_trial(traodoi)


def tearDownModule():
    _trial_patch.stop()


class ReviewFollowupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        traodoi._set_bus(self.home)
        traodoi._ensure_dirs()
        self.path = Path(traodoi._thread_path('work'))
        traodoi._append(self.path, {'kind': 'meta', 'id': 'work', 'title': 'Review',
            'project': traodoi.canonical_project(self.home), 'max_rounds': 3})
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'Implement')
        self.paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(self.paths, self.home, 'work', pid=os.getpid())
        for agent in ('codex', 'claude'):
            bridge.bind_session(self.paths, agent, self.home, agent + '-session')
            self.read(agent)

    def cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            traodoi.main(['--home', str(self.home), *args])
        return out.getvalue()

    def read(self, agent='claude', *extra):
        return self.cli(
            'read', '--for', agent, '--project', str(self.home),
            '--session', agent + '-session', *extra,
        )

    def report(self, agent='codex', index=1, status='done', review=False):
        return self.cli('report', 'work', '--from', agent, '--decision-index', str(index),
                        '--status', status, '--text', 'Result evidence',
                        *(['--review'] if review else []))

    def state(self):
        return traodoi.fold(traodoi._read_events('work'))

    def test_done_wakes_counterpart_after_both_cursors_consumed(self):
        self.report()
        self.assertTrue(traodoi.actionable_for(self.state(), 'claude', 1))
        self.assertFalse(traodoi.actionable_for(self.state(), 'codex', 1))
        for _ in range(2):
            output = self.read()
            self.assertIn('TRAODOI_REVIEW_PENDING=work:1', output)
            self.assertIn('TRAODOI_REVIEW_COMMAND=', output)
            self.assertIn('Result evidence', output)
            self.assertNotIn('TRAODOI_DECISION=', output)
            self.assertNotIn('TRAODOI_POST_COMMAND=', output)
        self.assertTrue(bridge.wait_for_unread(self.paths, self.home, 'claude-session',
                        timeout=0, after=999, channel='work'))

    def test_preview_has_no_review_grant_or_generated_review_commands(self):
        self.report()
        preview = self.read('claude', '--peek')
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', preview)
        self.assertNotIn('TRAODOI_REVIEW_COMMAND=', preview)
        self.assertIn('TRAODOI_REVIEW_PENDING=', self.read())

    def test_one_review_of_either_status_ends_offer_without_chat_debt(self):
        self.report()
        self.assertIn('TRAODOI_REPORT_SAVED', self.report('claude', review=True))
        state = self.state()
        self.assertEqual('review', state['reports'][-1]['report_type'])
        self.assertEqual(1, len(state['messages']))
        self.assertEqual('open', state['status'])
        for agent in ('claude', 'codex'):
            self.assertFalse(traodoi.actionable_for(state, agent, 1))
            self.assertFalse(traodoi.reply_status(state, agent)['debate_reply_allowed'])
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())
        before = self.path.read_bytes()
        for status in ('done', 'needs_user'):
            with self.assertRaises(SystemExit):
                self.report('claude', status=status, review=True)
        self.assertEqual(before, self.path.read_bytes())

    def test_needs_user_execution_does_not_offer_review(self):
        self.report(status='needs_user')
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())
        with self.assertRaises(SystemExit):
            self.report('claude', review=True)

    def test_close_even_after_reopen_cancels_old_review(self):
        self.report()
        self.cli('close', 'work', '--by', 'user')
        self.cli('reopen', 'work', '--by', 'user')
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())
        with self.assertRaises(SystemExit):
            self.report('claude', review=True)

    def test_new_decision_cancels_frozen_old_review(self):
        self.report()
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'New task')
        with self.assertRaises(SystemExit):
            self.report('claude', review=True)
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())
        self.report(index=2)
        self.assertIn('TRAODOI_REVIEW_PENDING=work:2', self.read())

    def test_codex_queue_uses_report_revision_and_deduplicates(self):
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'claude', '--text', 'Swap')
        self.read('codex')
        self.report('claude', index=2)
        runner = Mock()
        first = bridge.queue_codex_once(self.paths, self.home, executable='codex.exe', runner=runner)
        self.assertEqual('QUEUED', first.status)
        second = bridge.queue_codex_once(self.paths, self.home, after=first.queued,
                    attempted=first.attempted, executable='codex.exe', runner=runner)
        self.assertEqual('IDLE', second.status)
        self.assertEqual(1, runner.call_count)
        self.report('codex', index=2, review=True)
        self.assertEqual('IDLE', bridge.queue_codex_once(self.paths, self.home,
                         executable='codex.exe', runner=runner).status)

    def test_real_stop_hook_signals_review_after_consumed_cursor(self):
        self.report()
        output, errors = io.StringIO(), io.StringIO()
        payload = {'hook_event_name': 'Stop', 'cwd': str(self.home),
                   'session_id': 'claude-session', 'stop_hook_active': True}
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), redirect_stdout(output), redirect_stderr(errors):
            result = traodoi.main(['--home', str(self.home), 'hook', '--timeout', '0'])
        self.assertEqual(2, result)
        self.assertIn('[TRAODOI_WAKE]', errors.getvalue())

    def test_concurrent_review_results_save_exactly_one(self):
        self.report()
        command = [sys.executable, str(Path(traodoi.__file__).resolve()), '--home', str(self.home),
                   'report', 'work', '--from', 'claude', '--decision-index', '1',
                   '--review', '--text', 'Concurrent review']
        children = [subprocess.Popen(command + ['--status', status], stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE) for status in ('done', 'needs_user')]
        for child in children:
            child.communicate(timeout=15)
        self.assertEqual(1, sum(child.returncode == 0 for child in children))
        self.assertEqual(1, sum(r.get('report_type') == 'review' for r in self.state()['reports']))

    def test_needs_user_review_also_consumes_the_only_result(self):
        self.report()
        self.report('claude', status='needs_user', review=True)
        with self.assertRaises(SystemExit):
            self.report('claude', review=True)
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())

    def test_review_does_not_satisfy_execution_report_on_both_assignment(self):
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'both', '--text', 'Both execute')
        self.report('codex', index=2)
        self.report('claude', index=2, review=True)
        self.assertEqual(['claude'], traodoi.pending_report_agents(self.state()))
        self.report('claude', index=2)
        self.assertEqual([], traodoi.pending_report_agents(self.state()))
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read('codex'))

    def test_attention_and_visible_report_distinguish_review(self):
        self.report()
        self.assertEqual('review', traodoi.attention_for('claude', self.home)['kind'])
        self.report('claude', review=True)
        self.assertIn('REVIEW', self.cli('show', 'work'))
        self.assertIn('REVIEW', traodoi.work_item_mark(self.state()))

    def test_both_assigned_reviewer_with_any_execution_result_gets_no_offer(self):
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'both', '--text', 'Both execute')
        self.report('claude', index=2, status='needs_user')
        self.report('codex', index=2)
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read('claude'))
        with self.assertRaises(SystemExit):
            self.report('claude', index=2, review=True)

    def test_failed_review_append_has_no_receipt_and_keeps_offer(self):
        self.report()
        before = self.path.read_bytes()
        output = io.StringIO()
        with patch.object(traodoi, '_append', side_effect=OSError('disk unavailable')):
            with redirect_stdout(output), self.assertRaises(OSError):
                traodoi.main(['--home', str(self.home), 'report', 'work', '--from', 'claude',
                              '--decision-index', '1', '--status', 'done', '--review', '--text', 'Result'])
        self.assertNotIn('TRAODOI_REPORT_SAVED', output.getvalue())
        self.assertEqual(before, self.path.read_bytes())
        self.assertIn('TRAODOI_REVIEW_PENDING=', self.read())

    def test_unknown_assignment_and_review_result_cannot_create_review_offer(self):
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'none', '--text', 'No implementer')
        traodoi._append(self.path, {'kind':'report','from':'codex','decision_index':2,'status':'done'})
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())
        self.cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'Implement')
        traodoi._append(self.path, {'kind':'report','from':'codex','decision_index':3,
                                 'status':'done','report_type':'review'})
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read())


if __name__ == '__main__':
    unittest.main()
