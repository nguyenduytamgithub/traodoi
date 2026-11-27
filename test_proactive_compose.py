"""Quiet-discussion regression; all commands run against a disposable home."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import traodoi
import traodoi_bridge as bridge
import test_reply_attribution as fixtures
from test_discussion_delivery import CONSENSUS


def metadata(output):
    return dict(line.split('=', 1) for line in output.splitlines()
                if line.startswith(('TRAODOI_', 'USER_REPLY_DUE=', 'DEBATE_REPLY_ALLOWED=')))


class ProactiveComposeTests(fixtures.TraoDoiCliTestCase):
    def program(self):
        return [sys.executable, str(self.script)]

    def quiet(self, name='compose'):
        for path in (self.home / 'threads').glob('*.jsonl'):
            if traodoi.fold(self.events(path.stem))['status'] != 'closed':
                self.run_cli('close', path.stem, '--by', 'user')
        thread = self.new_thread(name)
        traodoi._append(traodoi._thread_path(thread), dict(kind='meta_update', debate_allowed=False))
        self.run_cli('post', thread, '--from', 'user', '--discussion', '--text', 'Kiểm chứng cô lập.')
        self.run_cli('post', thread, '--from', 'codex', '--reply-through', '2', '--text', 'Phân tích độc lập.')
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '3', '--agree', '--text', CONSENSUS)
        self.run_cli('post', thread, '--from', 'codex', '--reply-through', '4', '--agree', '--text', CONSENSUS)
        self.join(thread, 'claude')
        self.run_cli('ack', thread, '--from', 'claude', '--reply-through', '5')
        self.join(thread, 'codex')
        return thread

    def compose(self, agent='claude', success=True, session=None, project=None):
        result = self.run_cli('compose', '--as', agent, '--project', str(project or self.home),
                              '--session', session or agent + '-1', success=success)
        return result.stdout + result.stderr

    def generated(self, command, success=True):
        result = subprocess.run(command, shell=os.name != 'nt', env=self.env,
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def prepared(self):
        flags = metadata(self.compose())
        Path(flags['TRAODOI_REPLY_FILE']).write_text('SHA mới: fixture-123; đã kiểm artifact, cần phản biện.', encoding='utf-8')
        return flags

    def test_quiet_agree_ack_can_post_once_and_wake_counterpart(self):
        thread = self.quiet()
        quiet = self.join(thread, 'claude').stdout
        self.assertNotIn('TRAODOI_POST_COMMAND=', quiet)
        before = bridge._unread_upto(bridge.RuntimePaths(self.home), 'codex', thread)
        flags = self.prepared()
        self.assertNotIn('TRAODOI_DECISION', flags)
        self.assertNotIn('TRAODOI_REWORK', flags)
        self.assertNotIn('TRAODOI_REVIEW_COMMAND', flags)
        self.assertEqual(before, bridge._unread_upto(bridge.RuntimePaths(self.home), 'codex', thread))
        saved = self.generated(flags['TRAODOI_POST_COMMAND'])
        self.assertIn(f'TRAODOI_POST_SAVED thread={thread} from=claude', saved)
        self.assertEqual(5, traodoi.fold(self.events(thread))['messages'][-1]['reply_through'])
        self.assertGreater(bridge._unread_upto(bridge.RuntimePaths(self.home), 'codex', thread), before)
        peer = metadata(self.join(thread, 'codex').stdout)
        self.assertEqual('YES', peer['DEBATE_REPLY_ALLOWED'])
        self.assertIn('TRAODOI_POST_COMMAND', peer)
        original = self.events(thread)
        self.generated(flags['TRAODOI_POST_COMMAND'], success=False)
        rejected = self.compose(success=False)
        self.assertIn('chủ động', rejected)
        self.assertEqual(original, self.events(thread))

    def test_repeated_request_preserves_same_snapshot_and_draft(self):
        thread = self.quiet()
        first = self.prepared()
        before = self.events(thread)
        again = metadata(self.compose())
        self.assertEqual(first['TRAODOI_POST_COMMAND'], again['TRAODOI_POST_COMMAND'])
        self.assertEqual(first['TRAODOI_REPLY_FILE'], again['TRAODOI_REPLY_FILE'])
        self.assertIn('fixture-123', Path(again['TRAODOI_REPLY_FILE']).read_text(encoding='utf-8'))
        self.assertEqual(before, self.events(thread))

    def test_handwritten_normal_post_cannot_bypass_proactive_quota(self):
        thread = self.quiet()
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '5',
                     '--text', 'Không tự mở lượt khi im.', success=False)
        self.generated(self.prepared()['TRAODOI_POST_COMMAND'])
        before = self.events(thread)
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '6',
                     '--text', 'Lượt chủ động thứ hai không có tin mới.', success=False)
        self.assertEqual(before, self.events(thread))

    def test_concurrent_generated_posts_save_only_one(self):
        thread = self.quiet()
        command = self.prepared()['TRAODOI_POST_COMMAND']
        processes = [subprocess.Popen(command, shell=os.name != 'nt', env=self.env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) for _ in range(2)]
        for process in processes:
            process.communicate(timeout=30)
        self.assertEqual(1, sum(p.returncode == 0 for p in processes))
        self.assertEqual(6, len(traodoi.fold(self.events(thread))['messages']))

    def test_closed_stopped_and_reopened_threads_refuse_compose(self):
        for operation in ('close', 'stop', 'reopen'):
            with self.subTest(operation=operation):
                thread = self.quiet(operation)
                if operation == 'stop':
                    self.run_cli('allow', thread, '--by', 'user', '--off')
                else:
                    self.run_cli('close', thread, '--by', 'user')
                    if operation == 'reopen':
                        self.run_cli('reopen', thread, '--by', 'user')
                self.compose(success=False)

    def test_grant_does_not_survive_owner_decision_or_stop_and_resume(self):
        for operation in ('decision', 'stop-resume', 'close-reopen'):
            with self.subTest(operation=operation):
                thread = self.quiet(operation)
                flags = self.prepared()
                if operation == 'decision':
                    self.run_cli('decide', thread, '--by', 'user', '--assignee', 'both',
                                 '--review-until-done', '--text', 'Phạm vi mới.')
                elif operation == 'stop-resume':
                    self.run_cli('allow', thread, '--by', 'user', '--off')
                    self.run_cli('allow', thread, '--by', 'user')
                else:
                    self.run_cli('close', thread, '--by', 'user')
                    self.run_cli('reopen', thread, '--by', 'user')
                before = self.events(thread)
                self.generated(flags['TRAODOI_POST_COMMAND'], success=False)
                self.assertEqual(before, self.events(thread))

    def test_new_owner_discussion_after_snapshot_remains_due(self):
        thread = self.quiet()
        flags = self.prepared()
        self.run_cli('post', thread, '--from', 'user', '--discussion', '--text', 'Câu hỏi mới sau snapshot.')
        self.generated(flags['TRAODOI_POST_COMMAND'])
        fresh = metadata(self.join(thread, 'claude').stdout)
        self.assertEqual('YES', fresh['USER_REPLY_DUE'])
        self.assertIn('TRAODOI_POST_COMMAND', fresh)

    def test_only_external_message_resets_quota_not_ack_or_report(self):
        thread = self.quiet()
        self.generated(self.prepared()['TRAODOI_POST_COMMAND'])
        self.run_cli('ack', thread, '--from', 'claude', '--reply-through', '6', success=False)
        # Historical report events must not count as new permission to start talking.
        traodoi._append(traodoi._thread_path(thread), {'kind': 'report', 'from': 'codex',
                        'status': 'done', 'text': 'Báo cáo chỉ đọc', 'decision_index': 0})
        self.compose(success=False)
        peer = metadata(self.join(thread, 'codex').stdout)
        Path(peer['TRAODOI_REPLY_FILE']).write_text('Đã kiểm SHA mới; có số đo mới.', encoding='utf-8')
        self.generated(peer['TRAODOI_POST_COMMAND'])
        self.join(thread, 'claude')
        self.run_cli('ack', thread, '--from', 'claude', '--reply-through', '7')
        self.assertIn('TRAODOI_POST_COMMAND=', self.compose())

    def test_peer_proactive_post_wakes_claude_stop_hook_only_once(self):
        thread = self.quiet()
        # Codex already answered every external message, without needing an ACK.
        flags = metadata(self.compose('codex'))
        Path(flags['TRAODOI_REPLY_FILE']).write_text('Số đo mới cần Claude phản biện.', encoding='utf-8')
        self.generated(flags['TRAODOI_POST_COMMAND'])
        # SPEC V6.5 G: wake, then exactly one reminder for the ignored snapshot, then quiet.
        for expected, active in ((2, False), (2, True), (0, True)):
            result = subprocess.run([*self.program(), '--home', str(self.home), 'hook', '--timeout', '0'],
                input=json.dumps(dict(hook_event_name='Stop', cwd=str(self.home),
                                      session_id='claude-1', stop_hook_active=active)),
                env=self.env, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(expected, result.returncode, result.stdout + result.stderr)
            self.assertEqual(expected == 2, '[TRAODOI_WAKE]' in result.stdout + result.stderr)
        flags = metadata(self.join(thread, 'claude').stdout)
        self.assertIn('TRAODOI_POST_COMMAND', flags)

    def test_legacy_open_allowed_turn_ignores_obsolete_cap(self):
        thread = self.new_thread('legacy')
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '1', '--text', 'Trả lời chủ.')
        self.assertIn('TRAODOI_POST_COMMAND=', self.compose())
        # A stored numeric cap no longer blocks a fresh proactive request.
        traodoi._append(traodoi._thread_path(thread), dict(kind='meta_update', max_rounds=0))
        self.assertIn('TRAODOI_POST_COMMAND=', self.compose())

    def test_wrong_session_project_and_rebind_cannot_use_grant(self):
        thread = self.quiet()
        before = self.events(thread)
        self.compose(session='wrong', success=False)
        self.compose(project=self.home / 'other-project', success=False)
        self.assertEqual(before, self.events(thread))
        flags = self.prepared()
        bridge.bind_session(bridge.RuntimePaths(self.home), 'claude', self.home, 'claude-new')
        self.generated(flags['TRAODOI_POST_COMMAND'], success=False)

    def test_forged_token_and_changed_snapshot_are_rejected(self):
        thread = self.quiet()
        flags = self.prepared()
        source = fixtures.command_source(flags['TRAODOI_POST_COMMAND'])
        self.assertIn('--compose-token', source)
        # Use the persisted local grant only to probe command-handler validation.
        grant = next(e for e in reversed(self.events(thread)) if e['kind'] == 'compose_grant')
        before = self.events(thread)
        for token, through in [('fake-token', '5'), (grant['token'], '4')]:
            self.run_cli('post', thread, '--from', 'claude', '--reply-through', through,
                         '--compose-token', token, '--text', 'Không được ghi.', success=False)
        self.assertEqual(before, self.events(thread))

    def test_compose_requires_debt_handled_and_does_not_replay_history_authority(self):
        thread = self.new_thread('debt')
        self.compose(success=False)
        self.quiet('history')
        output = self.compose()
        self.assertNotIn('TRAODOI_DISCUSSION=', output)
        self.assertNotIn('TRAODOI_DECISION=', output)
        self.assertNotIn('TRAODOI_ACK_COMMAND=', output)

    def test_quiet_join_hint_is_information_only_and_not_wake(self):
        thread = self.quiet()
        output = self.join(thread, 'claude').stdout
        self.assertIn('Đồng thuận #5', output)
        self.assertIn('chưa được chủ dự án CHỐT', output)
        self.assertIn('TRAODOI_COMPOSE_COMMAND=', output)  # Informational request, never a POST grant.
        for action in ('POST', 'ACK', 'REPORT', 'REVIEW'):
            self.assertNotIn('TRAODOI_' + action + '_COMMAND=', output)
        self.assertFalse(traodoi.actionable_for(traodoi.fold(self.events(thread)), 'claude', 5))
        self.run_cli('decide', thread, '--by', 'user', '--assignee', 'none', '--text', 'Chốt.')
        self.join(thread, 'claude')
        self.assertNotIn('Đồng thuận #5', self.join(thread, 'claude').stdout)


if __name__ == '__main__':
    unittest.main()
