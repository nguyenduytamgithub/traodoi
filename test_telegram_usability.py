"""Button-first owner UX, with real core state and only the HTTP boundary faked."""
from pathlib import Path
from contextlib import redirect_stdout
import argparse
import io

from test_telegram_actions import ControllerFixture, core, OwnerActions
from traodoi_telegram import TelegramController, _id, project_key
from traodoi_bridge import canonical_project


class Usability(ControllerFixture):
    def outputs(self):
        return sorted((v for _, v in self.store.records('out-') if v['method'] == 'sendMessage'),
                      key=lambda r: r['order'])

    def keyboard(self):
        return next((r['parameters']['reply_markup'] for r in reversed(self.outputs())
                     if 'keyboard' in r['parameters'].get('reply_markup', {})), {})

    def test_pairing_bootstrap_shows_live_work_and_recent_text_without_commands(self):
        before = core._read_events('test')
        self.controller.sync_events(now=100)
        self.assertEqual(self.view['thread'], self.store.read('session').get('context', {}).get('thread'))
        self.assertTrue(any('Start' in r['parameters']['text'] for r in self.outputs()))
        markup = self.keyboard()
        self.assertTrue(markup.get('is_persistent'))
        self.assertFalse(markup.get('one_time_keyboard', False))
        self.assertEqual([['Thảo luận', 'CHỐT'], ['Việc mới', 'Công việc'], ['Hội thoại', 'Cấu hình']],
                         [[b['text'] for b in row] for row in markup['keyboard']])
        self.assertEqual([], self.jobs())
        self.assertEqual(before, core._read_events('test'))
        output_before = self.store.records('out-')
        self.controller.sync_events(now=100)
        self.assertEqual(output_before, self.store.records('out-'))
        restart = TelegramController(core, self.store, self.api)
        restart.sync_events(now=100)
        self.assertEqual(output_before, self.store.records('out-'))

    def test_sole_project_opens_when_pc_view_appears_after_first_sync(self):
        self.store.write(self.view_name, {})
        self.controller.sync_events(now=100)
        self.assertFalse(self.store.read('session').get('context'))
        self.store.write(self.view_name, self.view)
        self.controller.sync_events(now=100)
        self.assertEqual('test', self.store.read('session')['context']['thread'])
        self.assertTrue(self.keyboard().get('is_persistent'))

    def test_upgrade_existing_matching_context_opens_keyboard_and_recent_history_once(self):
        context = {k: self.view[k] for k in ('project', 'thread', 'instance_id', 'selection')}
        draft = {'kind': 'discussion', 'parts': ['Chưa gửi'], 'context': context}
        self.store.write('session', {'context': context, 'intent_revision': 4, 'draft': draft})
        self.store.write('mirror-' + _id(self.controller.identity, project_key(context['project'])),
                         {'tails': {'test': len(core._read_events('test'))}})
        before = core._read_events('test')
        self.controller.sync_events(now=100)
        self.assertTrue(self.keyboard().get('is_persistent'))
        self.assertTrue(any('Start' in r['parameters']['text'] for r in self.outputs()))
        self.assertEqual(draft, self.store.read('session')['draft'])
        self.assertEqual(4, self.store.read('session')['intent_revision'])
        self.assertEqual([], self.jobs())
        self.assertEqual(before, core._read_events('test'))
        out_before = self.store.records('out-')
        self.controller.sync_events(now=100)
        TelegramController(core, self.store, self.api).sync_events(now=100)
        self.assertEqual(out_before, self.store.records('out-'))

    def test_conversation_button_reopens_recent_history_and_older_controls(self):
        self.controller.sync_events(now=100)
        for i in range(12):
            request = OwnerActions(core).prepare(str(self.project), 'test', 'chat', body=f'Bài {i:02}')
            OwnerActions(core).execute(request)
        prior = len(self.outputs())
        self.text('Hội thoại')
        opened = self.outputs()[prior:]
        self.assertTrue(any('Bài 11' in r['parameters']['text'] for r in opened))
        self.assertFalse(any('Bài 00' in r['parameters']['text'] for r in opened))
        self.assertIn('Cũ hơn', str(opened[-1]['parameters'].get('reply_markup')))
        self.assertIn('Tải toàn bộ lịch sử', str(opened[-1]['parameters'].get('reply_markup')))
        self.assertEqual([], self.jobs())

    def test_config_is_separate_and_keyboard_labels_never_become_owner_chat(self):
        self.controller.sync_events(now=100)
        self.assertNotIn('Hậu tố', str(self.keyboard()))
        self.text('Cấu hình')
        self.assertEqual([], self.jobs())
        self.assertIn('Hậu tố CHỐT', str(self.outputs()[-1]['parameters'].get('reply_markup')))
        self.text('Hội thoại')
        self.text('Thảo luận')
        self.assertEqual('discussion', self.store.read('session').get('draft', {}).get('kind'))
        self.text('Điều tra đúng phạm vi')
        self.button('Xem trước')
        self.button('Xác nhận')
        self.assertEqual(1, len(self.jobs()))
        self.assertEqual('discussion', self.jobs()[0]['payload']['request']['action'])

    def test_history_starts_with_latest_page_and_has_older_button(self):
        for i in range(12):
            req = OwnerActions(core).prepare(str(self.project), 'test', 'chat', body=f'Body {i:02}')
            OwnerActions(core).execute(req)
        self.controller.sync_events(now=100)
        texts = '\n'.join(r['parameters']['text'] for r in self.outputs())
        self.assertIn('Body 11', texts)
        self.assertNotIn('Body 00', texts)
        self.assertIn('Cũ hơn', str(self.outputs()))
        self.button('Cũ hơn')
        self.assertTrue(any('Body 00' in r['parameters']['text'] for r in self.outputs()))

    def test_multiple_projects_offer_buttons_without_guessing_a_context(self):
        other = Path(self.tmp.name) / 'other'
        other.mkdir()
        cfg = self.store.settings()
        self.store.write('settings', {**cfg, 'projects': [canonical_project(self.project), canonical_project(other)]})
        self.store.write('view-' + project_key(other), {**self.view, 'project': canonical_project(other)})
        self.controller.sync_events(now=100)
        self.assertFalse(self.store.read('session').get('context'))
        self.assertIn('inline_keyboard', str(self.outputs()))
        self.assertNotIn('/history', '\n'.join(r['parameters']['text'] for r in self.outputs()))

    def move_pc(self):
        owner = OwnerActions(core)
        req = owner.prepare(str(self.project), 'test', 'new', body='Việc mới trên PC')
        result = owner.execute(req, confirmation=req['confirmation'])
        self.assertEqual('saved', result['status'])
        self.changed_thread = req['thread']
        self.store.write(self.view_name, {**self.view, 'thread': self.changed_thread, 'selection': 'two'})

    def test_pc_change_follows_reading_but_first_chat_requires_frozen_target_confirmation(self):
        self.controller.sync_events(now=100)
        self.move_pc()
        self.controller.sync_events(now=100)
        self.assertEqual(self.changed_thread, self.store.read('session').get('context', {}).get('thread'))
        self.text('Không được gửi nhầm')
        self.assertEqual([], self.jobs())
        self.assertEqual(['Không được gửi nhầm'], self.store.read('session')['draft']['parts'])
        self.button('Xác nhận')
        self.assertEqual(self.changed_thread, self.jobs()[0]['payload']['request']['thread'])

    def test_pc_change_before_sync_keeps_incoming_chat_until_explicit_target_preview(self):
        self.controller.sync_events(now=100)
        self.move_pc()
        self.text('Tin đến đúng lúc đổi việc')
        self.assertEqual([], self.jobs())
        self.assertEqual(['Tin đến đúng lúc đổi việc'], self.store.read('session')['draft']['parts'])
        self.assertEqual('test', self.store.read('session')['draft']['context']['thread'])
        self.text('Phần bổ sung')
        self.assertEqual(['Tin đến đúng lúc đổi việc', 'Phần bổ sung'],
                         self.store.read('session')['draft']['parts'])
        self.button('Xem đích mới')
        self.assertEqual([], self.jobs())
        preview = self.outputs()[-1]['parameters']['text']
        self.assertIn(self.changed_thread, preview)
        self.assertIn('Tin đến đúng lúc đổi việc', preview)
        self.assertIn('Phần bổ sung', preview)
        self.button('Xác nhận')
        self.assertEqual(self.changed_thread, self.jobs()[0]['payload']['request']['thread'])

    def test_config_cannot_replace_an_existing_discussion_draft(self):
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Nội dung không thể mất')
        self.text('Cấu hình')
        self.button('Hậu tố CHỐT')
        draft = self.store.read('session')['draft']
        self.assertEqual('discussion', draft['kind'])
        self.assertEqual(['Nội dung không thể mất'], draft['parts'])
        self.assertEqual([], self.jobs())

    def test_pc_change_keeps_draft_and_old_confirmation_cannot_write(self):
        self.select()
        self.text('Thảo luận')
        self.text('Bản nháp nguyên vẹn')
        self.button('Xem trước')
        self.move_pc()
        self.controller.sync_events(now=100)
        self.assertEqual('test', self.store.read('session')['context']['thread'])
        self.assertEqual(['Bản nháp nguyên vẹn'], self.store.read('session')['draft']['parts'])
        self.button('Xác nhận')
        self.assertEqual([], self.jobs())
        self.assertIn('Hủy soạn và theo PC', str(self.outputs()))
        self.button('Hủy soạn và theo PC')
        self.assertEqual(self.changed_thread, self.store.read('session')['context']['thread'])
        self.assertIsNone(self.store.read('session').get('draft'))

    def test_navigation_does_not_discard_or_reinterpret_draft_body_as_a_button(self):
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Nội dung đã soạn')
        self.text('Cấu hình')
        self.assertEqual(['Nội dung đã soạn'], self.store.read('session').get('draft', {}).get('parts'))
        self.assertEqual([], self.jobs())
        self.text('Hội thoại')
        self.assertEqual(['Nội dung đã soạn'], self.store.read('session')['draft']['parts'])

    def test_repeated_keyboard_update_still_produces_only_one_draft_intent(self):
        self.controller.sync_events(now=100)
        update = self.text('CHỐT')
        self.assertEqual('decision', self.store.read('session').get('draft', {}).get('kind'))
        revision = self.store.read('session')['intent_revision']
        self.controller.handle_update(update, now=100)
        self.assertEqual(revision, self.store.read('session')['intent_revision'])
        self.assertEqual('decision', self.store.read('session')['draft']['kind'])
        self.assertEqual([], self.jobs())
