"""Round counts must never stop an otherwise authorized exchange.

All history, app records, bindings and generated commands use disposable homes.
"""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import unittest

import traodoi
import traodoi_bridge as bridge
from test_reply_attribution import TraoDoiCliTestCase
from test_discussion_unlimited import metadata


class RoundLimitRemovalTests(TraoDoiCliTestCase):
    def state(self, thread):
        return traodoi.fold(self.events(thread))

    def over_cap(self, agent='codex', limit=3):
        thread = self.new_thread('legacy-' + agent)
        peer = 'claude' if agent == 'codex' else 'codex'
        traodoi._append(traodoi._thread_path(thread), dict(kind='meta_update', max_rounds=limit))
        for number in range(8):
            for sender in (agent, peer):
                through = len(self.state(thread)['messages'])
                traodoi._append(traodoi._thread_path(thread), {
                    'kind': 'message', 'from': sender, 'text': 'Evidence ' + str(number),
                    'reply_protocol': 2, 'reply_through': through, 'counts_round': True,
                })
        return thread

    def generated(self, command, success=True):
        result = subprocess.run(command, shell=os.name != 'nt', env=self.env,
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_alternating_legacy_exchange_stays_open_after_eight_rounds(self):
        thread = self.new_thread()
        for turn in range(9):
            for agent in ('claude', 'codex'):
                through = len(self.state(thread)['messages'])
                self.run_cli('post', thread, '--from', agent, '--reply-through', str(through),
                             '--text', f'New evidence {turn} from {agent}')
                self.assertEqual('open', self.state(thread)['status'])
        self.assertEqual(8, traodoi.round_of(self.state(thread), 'codex'))
        self.assertFalse(any(e.get('reason') == 'het vong phan bien' for e in self.events(thread)))

    @unittest.skipUnless(os.name == 'nt', 'Actual Windows generated command')
    def test_over_cap_join_wake_and_generated_post_work_for_both_agents(self):
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                thread = self.over_cap(agent)
                self.assertGreater(bridge._unread_upto(bridge.RuntimePaths(self.home), agent, thread), 0)
                flags = metadata(self.join(thread, agent).stdout)
                self.assertEqual('YES', flags['DEBATE_REPLY_ALLOWED'])
                self.assertEqual('NO', flags['USER_REPLY_DUE'])
                Path(flags['TRAODOI_REPLY_FILE']).write_text('Verified new evidence.', encoding='utf-8')
                saved = self.generated(flags['TRAODOI_POST_COMMAND'])
                self.assertIn(f'TRAODOI_POST_SAVED thread={thread} from={agent}', saved)
                before = self.events(thread)
                self.generated(flags['TRAODOI_POST_COMMAND'], success=False)
                self.assertEqual(before, self.events(thread))
                self.run_cli('close', thread, '--by', 'user')

    @unittest.skipUnless(os.name == 'nt', 'Actual Windows generated command')
    def test_over_cap_compose_remains_one_turn_per_external_message(self):
        thread = self.over_cap()
        through = len(self.state(thread)['messages'])
        self.run_cli('ack', thread, '--from', 'codex', '--reply-through', str(through))
        output = self.run_cli('compose', '--as', 'codex', '--project', str(self.home), '--session', 'codex-1')
        flags = metadata(output.stdout)
        Path(flags['TRAODOI_REPLY_FILE']).write_text('New measured result.', encoding='utf-8')
        self.generated(flags['TRAODOI_POST_COMMAND'])
        before = self.events(thread)
        self.run_cli('compose', '--as', 'codex', '--project', str(self.home), '--session', 'codex-1', success=False)
        self.assertEqual(before, self.events(thread))

    def test_old_auto_limit_is_inert_without_rewriting_history(self):
        thread = self.over_cap()
        path = Path(traodoi._thread_path(thread))
        traodoi._append(str(path), dict(kind='meta_update', status='awaiting_decision', reason='het vong phan bien'))
        before = path.read_bytes()
        state = self.state(thread)
        self.assertEqual('open', state['status'])
        self.assertTrue(traodoi.reply_status(state, 'codex')['debate_reply_allowed'])
        self.assertIn('DEBATE_REPLY_ALLOWED=YES', self.join(thread).stdout)
        self.assertEqual(before, path.read_bytes())

    def test_old_limit_recovery_never_overrides_owner_controls(self):
        thread = self.over_cap()
        prefix = self.events(thread) + [dict(kind='meta_update', status='awaiting_decision', reason='het vong phan bien')]
        boundaries = [
            dict(kind='meta_update', debate_allowed=False),
            dict(kind='meta_update', status='closed'),
            dict(kind='meta_update', status='awaiting_decision', reason='owner pause'),
            {'kind': 'decision', 'from': 'user', 'assignee': 'claude', 'text': 'Only assigned work'},
        ]
        for event in boundaries:
            with self.subTest(event=event):
                state = traodoi.fold(prefix + [event])
                self.assertFalse(traodoi.reply_status(state, 'codex')['debate_reply_allowed'])

    def test_legacy_limit_value_no_longer_controls_read_or_post(self):
        thread = self.over_cap(limit='obsolete-value')
        for command in [('show', thread), ('list', '--project', str(self.home))]:
            output = self.run_cli(*command).stdout
            self.assertIn('không giới hạn', output)
            self.assertNotIn('obsolete-value', output)
        output = self.join(thread).stdout
        self.assertIn('không giới hạn', output)
        through = len(self.state(thread)['messages'])
        self.run_cli('post', thread, '--from', 'codex', '--reply-through', str(through), '--text', 'Next evidence')

    def test_close_reopen_requires_new_owner_exchange_permission(self):
        thread = self.over_cap()
        self.run_cli('close', thread, '--by', 'user')
        self.run_cli('reopen', thread, '--by', 'user')
        self.assertFalse(traodoi.reply_status(self.state(thread), 'codex')['debate_reply_allowed'])
        self.run_cli('allow', thread, '--by', 'user')
        self.assertTrue(traodoi.reply_status(self.state(thread), 'codex')['debate_reply_allowed'])

    def test_owner_decision_revokes_fresh_compose_until_new_permission(self):
        thread = self.over_cap()
        self.run_cli('decide', thread, '--by', 'user', '--assignee', 'none', '--text', 'Stop this exchange.')
        before = self.events(thread)
        self.run_cli('compose', '--as', 'codex', '--project', str(self.home), '--session', 'codex-1', success=False)
        self.assertEqual(before, self.events(thread))
        self.run_cli('allow', thread, '--by', 'user')
        result = self.run_cli('compose', '--as', 'codex', '--project', str(self.home), '--session', 'codex-1')
        self.assertIn('TRAODOI_POST_COMMAND=', result.stdout)

    def test_obsolete_extend_is_noop_and_does_not_change_owner_controls(self):
        thread = self.over_cap()
        self.run_cli('close', thread, '--by', 'user')
        before = self.events(thread)
        output = self.run_cli('extend', thread, '--by', 'user', '--rounds', '3').stdout
        self.assertIn('không giới hạn', output)
        self.assertEqual(before, self.events(thread))
        self.assertEqual('closed', self.state(thread)['status'])

    def test_old_config_and_new_flag_cannot_create_a_capped_thread(self):
        traodoi._ensure_dirs()
        Path(traodoi.CONFIG_PATH).write_text(json.dumps({'max_rounds': 1, 'decider': 'user'}), encoding='utf-8')
        with redirect_stdout(io.StringIO()):
            traodoi.cmd_new(argparse.Namespace(title='Uncapped', sender='user', id='new',
                max_rounds=1, decider=None, debate=True, text='Start', file=None,
                project=str(self.home), from_gui=True))
        meta = self.events('new')[0]
        self.assertNotIn('max_rounds', meta)
        self.assertNotIn('max_rounds', traodoi.load_config())


if __name__ == '__main__':
    unittest.main()
