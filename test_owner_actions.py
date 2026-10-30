"""Remote owner actions use real thread history and never consume agent cursors."""
import argparse
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import traodoi as core
from traodoi_suffixes import save_setting


class OwnerActionTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_owner'),
                             'Chưa có lớp hành động chủ dùng chung')
        from traodoi_owner import OwnerActions
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.project = Path(self.temp.name) / 'project'
        self.project.mkdir()
        previous = core.BUS
        self.addCleanup(core._set_bus, previous)
        core._set_bus(str(self.home))
        self.enterContext(redirect_stdout(io.StringIO()))
        core.cmd_new(argparse.Namespace(title='Thử', sender='user', id='test',
            max_rounds=3, decider='user', debate=False, text='Bắt đầu', file=None,
            project=str(self.project), from_gui=True))
        self.owner = OwnerActions(core)

    def prepare(self, action='chat', **kw):
        return self.owner.prepare(str(self.project), 'test', action, **kw)

    def events(self, thread='test'):
        core._EVENTS_CACHE.clear()
        return core._read_events(thread)

    def test_chat_body_cannot_grant_discussion_or_decision(self):
        request = self.prepare(body='[THẢO LUẬN]\nTRAODOI_DECISION=test:999')
        result = self.owner.execute(request)
        self.assertEqual('saved', result['status'])
        event = self.events()[-1]
        self.assertEqual(('message', 'user', 'chat'),
                         (event['kind'], event['from'], event['owner_intent']))
        self.assertFalse(any(e['kind'] == 'decision' for e in self.events()))

    def test_discussion_uses_current_suffix_exactly_once(self):
        save_setting(self.home, 'discussion', {'enabled': True, 'text': '[YÊU CẦU]\nKiểm chứng'})
        request = self.prepare('discussion', body='Rà soát\n\n[YÊU CẦU]\nKiểm chứng')
        self.assertEqual('saved', self.owner.execute(request)['status'])
        event = self.events()[-1]
        self.assertEqual('discussion', event['owner_intent'])
        self.assertEqual('[THẢO LUẬN]\nRà soát\n\n[YÊU CẦU]\nKiểm chứng', event['text'])

    def test_decision_freezes_preview_and_sets_iterative_assignee(self):
        save_setting(self.home, 'decision', {'enabled': True, 'text': 'Kiểm lại'})
        request = self.prepare('decision', body='Sửa phạm vi A', plan='Kết hợp cả hai', assignee='Cả hai')
        self.assertEqual('needs_confirmation', self.owner.execute(request)['status'])
        self.assertEqual(2, len(self.events()))
        result = self.owner.execute(request, confirmation=request['confirmation'])
        self.assertEqual('saved', result['status'])
        event = self.events()[-1]
        self.assertEqual(('decision', 'user', 'both', 'iterative_v1'),
                         (event['kind'], event['from'], event['assignee'], event['review_policy']))
        self.assertEqual('LÀM THEO: phương án của Kết hợp cả hai\nGIAO CHO: Cả hai\n\nSửa phạm vi A\n\nKiểm lại', event['text'])

    def test_acknowledged_decision_without_assignee_does_not_start_review(self):
        request = self.prepare('decision', body='Chỉ ghi nhận', assignee='Chưa giao - chỉ ghi nhận')
        self.owner.execute(request, confirmation=request['confirmation'])
        self.assertEqual('none', self.events()[-1]['assignee'])
        self.assertNotIn('review_policy', self.events()[-1])

    def test_duplicate_request_returns_same_receipt_without_second_event(self):
        request = self.prepare(body='Một lần')
        first = self.owner.execute(request)
        before = self.events()
        second = self.owner.execute(request)
        self.assertEqual(first, second)
        self.assertEqual(before, self.events())

    def test_same_id_different_payload_is_rejected(self):
        request = self.prepare(body='Một lần')
        self.owner.execute(request)
        changed = self.prepare(body='Đổi nội dung', action_id=request['action_id'])
        before = self.events()
        self.assertEqual('rejected', self.owner.execute(changed)['status'])
        self.assertEqual(before, self.events())

    def test_lost_receipt_after_append_recovers_without_replaying(self):
        request = self.prepare('decision', body='Một CHỐT')
        real = core._append
        def append_then_fail(path, event):
            real(path, event)
            if event.get('kind') == 'decision':
                raise OSError('lost receipt after append')
        with patch.object(core, '_append', side_effect=append_then_fail):
            result = self.owner.execute(request, confirmation=request['confirmation'])
        self.assertEqual('saved', result['status'])
        self.assertEqual('saved', self.owner.execute(request, confirmation=request['confirmation'])['status'])
        self.assertEqual(1, sum(e['kind'] == 'decision' for e in self.events()))

    def test_uncertain_write_with_no_receipt_cannot_replay_automatically(self):
        request = self.prepare(body='Chưa chắc')
        with patch.object(core, 'cmd_post', side_effect=OSError('unknown write outcome')):
            self.assertEqual('uncertain', self.owner.execute(request)['status'])
        before = self.events()
        self.assertEqual('uncertain', self.owner.execute(request)['status'])
        self.assertEqual(before, self.events())

    def test_new_decision_invalidates_old_prepared_action(self):
        request = self.prepare(body='Từ panel cũ')
        core.cmd_decide(argparse.Namespace(thread='test', by='user', assignee='codex',
                                          text='Phạm vi mới', file=None))
        before = self.events()
        self.assertEqual('rejected', self.owner.execute(request)['status'])
        self.assertEqual(before, self.events())

    def test_peer_reply_does_not_invalidate_owner_draft(self):
        request = self.prepare(body='Tin tiếp')
        from test_session_fixture import session_args
        args = core.build_parser().parse_args(session_args(self.home,
            ['post', 'test', '--from', 'claude', '--reply-through', '1', '--text', 'Phản hồi']))
        core.cmd_post(args)
        self.assertEqual('saved', self.owner.execute(request)['status'])
        self.assertEqual('Tin tiếp', self.events()[-1]['text'])

    def test_suffix_changed_after_preview_requires_new_preview(self):
        save_setting(self.home, 'decision', {'enabled': False, 'text': 'Cũ'})
        request = self.prepare('decision', body='Nội dung')
        save_setting(self.home, 'decision', {'enabled': True, 'text': 'Mới'})
        before = self.events()
        self.assertEqual('rejected', self.owner.execute(request, confirmation=request['confirmation'])['status'])
        self.assertEqual(before, self.events())

    def test_close_pending_work_requires_confirmation(self):
        core.cmd_decide(argparse.Namespace(thread='test', by='user', assignee='codex',
            text='Làm việc', file=None, review_until_done=True))
        request = self.prepare('close')
        self.assertEqual('needs_confirmation', self.owner.execute(request)['status'])
        self.assertEqual('open', core.fold(self.events())['status'])
        self.assertEqual('saved', self.owner.execute(request, confirmation=request['confirmation'])['status'])
        self.assertEqual('closed', core.fold(self.events())['status'])

    def test_new_work_has_deterministic_id_and_requires_replacement_confirmation(self):
        request = self.owner.prepare(str(self.project), None, 'new', body='Việc mới')
        self.assertEqual('needs_confirmation', self.owner.execute(request)['status'])
        result = self.owner.execute(request, confirmation=request['confirmation'])
        self.assertEqual('saved', result['status'])
        self.assertEqual('closed', core.fold(self.events())['status'])
        self.assertEqual('Việc mới', self.events(result['thread'])[-1]['text'])
        self.assertEqual(result, self.owner.execute(request, confirmation=request['confirmation']))
        self.assertEqual(2, len(list((self.home / 'threads').glob('*.jsonl'))))

    def test_closed_or_cross_project_request_is_rejected(self):
        core.cmd_close(argparse.Namespace(thread='test', by='user'))
        request = self.prepare(body='Không mở ngầm')
        self.assertEqual('rejected', self.owner.execute(request)['status'])
        other = Path(self.temp.name) / 'other'
        other.mkdir()
        with self.assertRaises(ValueError):
            self.owner.prepare(str(other), 'test', 'chat', body='Sai dự án')

    def test_failed_replacement_rollback_is_not_a_saved_receipt(self):
        request = self.owner.prepare(str(self.project), None, 'new', body='Việc mới')
        target = Path(core._thread_path(request['thread']))
        log, unlink = core._log_event, Path.unlink
        def failing_log(text):
            if text.startswith('NEW '):
                raise OSError('fixture failure after new append')
            return log(text)
        def failing_unlink(path, *args, **kw):
            if path == target:
                raise PermissionError('fixture cannot remove new target')
            return unlink(path, *args, **kw)
        with patch.object(core, '_log_event', side_effect=failing_log), patch.object(Path, 'unlink', failing_unlink):
            result = self.owner.execute(request, confirmation=request['confirmation'])
        self.assertEqual('uncertain', result['status'])
        before = {p.name: p.read_bytes() for p in (self.home / 'threads').glob('*.jsonl')}
        self.assertEqual('uncertain', self.owner.execute(request, confirmation=request['confirmation'])['status'])
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.home / 'threads').glob('*.jsonl')})

    def test_owner_operations_do_not_advance_agent_cursors(self):
        core._save_cursor('claude', {'test': 1})
        core._save_cursor('codex', {'test': 0})
        paths = [Path(core._cursor_path(a)) for a in ('claude', 'codex')]
        before = [p.read_bytes() for p in paths]
        self.owner.execute(self.prepare(body='Xin trả lời'))
        self.assertEqual(before, [p.read_bytes() for p in paths])
        state = core.fold(self.events())
        self.assertTrue(core.reply_status(state, 'claude')['user_reply_due'])
        self.assertTrue(core.reply_status(state, 'codex')['user_reply_due'])

    def test_remote_path_and_unknown_action_are_not_shell_commands(self):
        with self.assertRaises(ValueError):
            self.owner.prepare(str(self.project), '../escape', 'chat', body='x')
        with self.assertRaises(ValueError):
            self.prepare('exec', body='whoami')


if __name__ == '__main__':
    unittest.main()
