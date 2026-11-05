import argparse
from contextlib import redirect_stdout
import io
import importlib.util
from pathlib import Path
import tempfile
import unittest

import traodoi as core
import telegram_test_secrets  # noqa: F401  (macOS: in-memory token store)
from traodoi_telegram_state import TelegramStore
from traodoi_owner import OwnerActions
from traodoi_bridge import canonical_project


class API:
    def __init__(self):
        self.calls = []
        self.updates = []
        self.error = None
    def request(self, method, parameters=None):
        self.calls.append((method, parameters))
        if self.error:
            raise self.error
        if method == 'getUpdates':
            return self.updates
        if method == 'getWebhookInfo':
            return {}
        return {'message_id': len(self.calls)}
    def download_text(self, file_id, **kw):
        return 'File text'
    def send_document(self, chat_id, filename, content, caption=''):
        self.calls.append(('sendDocument', {'chat_id': chat_id, 'filename': filename, 'content': content, 'caption': caption}))
        if self.error:
            raise self.error
        return {'message_id': len(self.calls)}


class ControllerFixture(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_telegram'), 'Controller missing')
        from traodoi_telegram import TelegramController, project_key
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.project = Path(self.tmp.name) / 'project'
        self.project.mkdir()
        previous = core.BUS
        self.addCleanup(core._set_bus, previous)
        core._set_bus(str(self.home))
        with redirect_stdout(io.StringIO()):
            core.cmd_new(argparse.Namespace(title='Test', sender='user', id='test', max_rounds=3,
                decider='user', debate=False, text='Start', file=None, project=str(self.project), from_gui=True))
        self.store = TelegramStore(self.home)
        self.store.write('settings', dict(enabled=True, bot_id=12345, owner_user_id=9, chat_id=9, projects=[str(self.project)]))
        self.view_name = 'view-' + project_key(str(self.project))
        self.view = dict(project=canonical_project(self.project), instance_id='window', pid=1, at=100, thread='test', selection='one')
        self.store.write(self.view_name, self.view)
        self.api = API()
        self.controller = TelegramController(core, self.store, self.api)
        self.index = 0
    def text(self, body, *, now=100, **extra):
        self.index += 1
        update = {'update_id': self.index, 'message': {'from': {'id': 9, 'is_bot': False}, 'chat': {'id': 9, 'type': 'private'}, 'date': now, 'text': body, **extra}}
        self.controller.handle_update(update, now=now)
        return update
    def button(self, label, *, now=100):
        if label in ('Chat', 'Thảo luận', 'CHỐT', 'Việc mới', 'Danh sách việc',
                     'Công việc', 'Xem tin nhắn', 'Hội thoại', 'Cấu hình'):
            return self.text(label)
        rows = self.store.records('out-')
        choices = [(record.get('order', 0), b) for _, record in rows for row in record.get('parameters', {}).get('reply_markup', {}).get('inline_keyboard', []) for b in row if b['text'] == label]
        self.assertTrue(choices, label)
        data = max(choices, key=lambda pair: pair[0])[1]['callback_data']
        self.index += 1
        update = {'update_id': self.index, 'callback_query': {'id': str(self.index), 'from': {'id': 9, 'is_bot': False}, 'message': {'chat': {'id': 9, 'type': 'private'}}, 'data': data}}
        self.controller.handle_update(update, now=now)
        return update
    def select(self):
        self.text('/projects')
        self.button(self.project.name)
    def jobs(self):
        return [v for _, v in self.store.records('job-')]


class Actions(ControllerFixture):
    def test_stale_chat_holds_exact_draft_until_fresh_confirmation(self):
        from traodoi_telegram_ui import DesktopBridge
        bridge = DesktopBridge(core, self.store, str(self.project), 'window', get_thread=lambda: 'test',
            select_thread=lambda _: None, launch_project=lambda _: None)
        bridge.publish(now=100)
        self.select()
        bridge.publish(now=800)
        self.index += 1
        update = {'update_id': self.index, 'message': {'from': {'id': 9, 'is_bot': False},
            'chat': {'id': 9, 'type': 'private'}, 'date': 100, 'text': 'Old exact body\nsecond line'}}
        self.controller.handle_update(update, now=800)
        self.assertEqual([], self.jobs())
        self.assertEqual(['Old exact body\nsecond line'], self.store.read('session')['draft']['parts'])
        previews = [v['parameters'].get('text', '') for _, v in self.store.records('out-')
            if 'Xác nhận' in str(v['parameters'].get('reply_markup', {}))]
        self.assertTrue(any('Dự án: ' + canonical_project(self.project) in text
            and 'Công việc: test' in text and 'Old exact body\nsecond line' in text for text in previews))
        self.controller.handle_update(update, now=800)
        self.assertEqual([], self.jobs())
        confirm = self.button('Xác nhận', now=800)
        bridge.process_jobs(now=800)
        self.assertEqual('Old exact body\nsecond line', core._read_events('test')[-1]['text'])
        before = core._read_events('test')
        confirm['update_id'] = 999
        self.controller.handle_update(confirm, now=800)
        bridge.process_jobs(now=800)
        self.assertEqual(before, core._read_events('test'))

    def test_missing_date_chat_holds_and_cancel_preserves_history(self):
        self.select()
        before = core._read_events('test')
        self.text('Undated chat', date=None)
        self.assertEqual([], self.jobs())
        self.assertEqual('chat', self.store.read('session')['draft']['kind'])
        self.text('/cancel')
        self.assertEqual(before, core._read_events('test'))

    def test_suffix_save_retains_pending_job_until_matching_receipt(self):
        self.select()
        self.text('Cấu hình')
        self.button('Hậu tố CHỐT')
        self.button('Lưu hậu tố')
        job = self.jobs()[0]
        self.assertEqual(job['id'], self.store.read('session')['draft'].get('pending_job'))
        self.store.write('result-' + job['id'], {'id': job['id'], 'project': job['project'], 'status': 'saved', 'message': 'Saved'})
        self.controller.sync_events(now=100)
        self.assertIsNone(self.store.read('session').get('draft'))

    def test_job_order_is_monotonic_for_same_timestamp_batch(self):
        self.select()
        self.text('First')
        self.text('Second')
        jobs = sorted(self.jobs(), key=lambda j: j['payload']['request']['payload']['text'])
        self.assertIn('order', jobs[0])
        self.assertLess(jobs[0]['order'], jobs[1]['order'])

    def test_chat_queue_execute_and_duplicate_input(self):
        self.select()
        update = self.text('Hello /exec harmless')
        self.controller.handle_update(update, now=100)
        self.assertEqual(1, len(self.jobs()))
        job = self.jobs()[0]
        self.assertEqual('owner', job['op'])
        result = OwnerActions(core).execute(job['payload']['request'])
        self.assertEqual('saved', result['status'])
        self.assertEqual('Hello /exec harmless', core._read_events('test')[-1]['text'])
    def test_unauthorized_and_group_have_no_effect(self):
        self.select()
        for sender, kind in [(7, 'private'), (9, 'group')]:
            self.controller.handle_update({'update_id': 100 + sender, 'message': {'from': {'id': sender, 'is_bot': False}, 'chat': {'id': 9, 'type': kind}, 'text': 'No'}}, now=100)
        self.assertEqual([], self.jobs())
    def test_selection_change_preserves_draft_and_blocks_write(self):
        self.select()
        self.button('Thảo luận')
        self.text('Research')
        self.store.write(self.view_name, {**self.view, 'selection': 'two'})
        self.button('Xem trước')
        self.assertEqual([], self.jobs())
        self.assertIn('Research', str(self.store.read('session')))
    def test_discussion_and_chot_freeze_explicit_intent(self):
        self.select()
        self.button('Thảo luận')
        self.text('Part one')
        self.text('Part two')
        self.assertEqual([], self.jobs())
        self.button('Xem trước')
        self.button('Xác nhận')
        request = self.jobs()[0]['payload']['request']
        self.assertEqual('discussion', request['action'])
        self.assertIn('Part one\nPart two', request['payload']['text'])
    def test_decision_plan_assignee_and_repeated_confirm(self):
        from traodoi_suffixes import save_setting
        save_setting(core.BUS, 'decision', {'enabled': True, 'text': 'Bound suffix'})
        self.select()
        self.button('CHỐT')
        self.text('Scope')
        self.button('Xem trước')
        self.button('Kết hợp cả hai')
        self.button('Cả hai')
        update = self.button('Xác nhận CHỐT')
        update['update_id'] = 999
        self.controller.handle_update(update, now=100)
        self.assertEqual(1, len(self.jobs()))
        req = self.jobs()[0]['payload']['request']
        self.assertEqual('both', req['payload']['assignee'])
        self.assertIn('Kết hợp cả hai', req['payload']['text'])
        self.assertEqual('LÀM THEO: phương án của Kết hợp cả hai\nGIAO CHO: Cả hai\n\nScope\n\nBound suffix', req['payload']['text'])
        self.assertEqual(req['confirmation'], self.jobs()[0]['payload']['confirmation'])

    def test_project_switch_does_not_redirect_existing_draft(self):
        from traodoi_telegram import project_key
        self.select()
        self.button('Thảo luận')
        self.text('Original scope')
        other = Path(self.tmp.name) / 'other'
        other.mkdir()
        cfg = self.store.settings()
        self.store.write('settings', {**cfg, 'projects': cfg['projects'] + [canonical_project(other)]})
        self.store.write('view-' + project_key(other), {**self.view, 'project': canonical_project(other), 'thread': ''})
        self.text('/projects')
        self.button(other.name)
        self.button('Xem trước')
        self.assertFalse(any('Original scope' in v['parameters'].get('text', '') and
            'Xác nhận' in str(v['parameters'].get('reply_markup')) for _, v in self.store.records('out-')))
        self.assertEqual([], self.jobs())

    def test_cancel_invalidates_unconsumed_confirmation(self):
        self.select()
        self.button('Thảo luận')
        self.text('Cancelled')
        self.button('Xem trước')
        self.text('/cancel')
        self.button('Xác nhận')
        self.assertEqual([], self.jobs())

    def test_editing_draft_invalidates_previous_preview(self):
        self.select()
        self.button('Thảo luận')
        self.text('First')
        self.button('Xem trước')
        self.text('Second')
        self.button('Xác nhận')
        self.assertEqual([], self.jobs())

    def test_menu_returns_current_panel(self):
        self.select()
        self.text('/menu')
        latest = max((v for _, v in self.store.records('out-')), key=lambda v: v['order'])
        self.assertIn('Thảo luận', str(latest['parameters']))

    def test_suffix_toggle_then_edit_preserves_both_changes(self):
        self.select()
        self.text('Cấu hình')
        self.button('Hậu tố CHỐT')
        self.button('Bật/tắt')
        self.button('Sửa nội dung')
        self.text('Adjusted')
        self.button('Lưu hậu tố')
        self.assertEqual({'enabled': False, 'text': 'Adjusted'}, self.jobs()[0]['payload']['value'])

    def test_suffix_edit_then_toggle_preserves_text(self):
        self.select()
        self.text('Cấu hình')
        self.button('Hậu tố CHỐT')
        self.button('Sửa nội dung')
        self.text('Adjusted')
        self.button('Bật/tắt')
        self.button('Lưu hậu tố')
        self.assertEqual({'enabled': False, 'text': 'Adjusted'}, self.jobs()[0]['payload']['value'])

    def test_regular_exchange_does_not_offer_extend(self):
        self.select()
        self.text('Cấu hình')
        latest = max((v for _, v in self.store.records('out-')), key=lambda v: v['order'])
        self.assertNotIn('Thêm 3 lượt', str(latest['parameters']))

    def test_unlimited_discussion_does_not_offer_extend(self):
        self.select()
        req = OwnerActions(core).prepare(str(self.project), 'test', 'discussion', body='Read only')
        self.assertEqual('saved', OwnerActions(core).execute(req)['status'])
        self.text('Cấu hình')
        latest = max((v for _, v in self.store.records('out-')), key=lambda v: v['order'])
        self.assertNotIn('Thêm 3 lượt', str(latest['parameters']))


if __name__ == '__main__':
    unittest.main()
