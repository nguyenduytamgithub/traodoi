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
        # SPEC V6.5 D: no implicit history on the first panel; "Xem tin nhắn" shows it.
        self.assertFalse(any('Start' in r['parameters']['text'] for r in self.outputs()))
        markup = self.keyboard()
        self.assertTrue(markup.get('is_persistent'))
        self.assertFalse(markup.get('one_time_keyboard', False))
        self.assertEqual([['Chat', 'Thảo luận', 'CHỐT'], ['Việc mới', 'Danh sách việc'],
                          ['Xem tin nhắn', 'Cấu hình']],
                         [[b['text'] for b in row] for row in markup['keyboard']])
        self.assertEqual([], self.jobs())
        self.assertEqual(before, core._read_events('test'))
        output_before = self.store.records('out-')
        self.controller.sync_events(now=100)
        self.assertEqual(output_before, self.store.records('out-'))
        restart = TelegramController(core, self.store, self.api)
        restart.sync_events(now=100)
        self.assertEqual(output_before, self.store.records('out-'))
        self.text('Xem tin nhắn')
        self.assertTrue(any('Start' in r['parameters']['text'] for r in self.outputs()))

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
        # SPEC V6.5 D: the upgrade panel no longer emits history by itself.
        self.assertFalse(any('Start' in r['parameters']['text'] for r in self.outputs()))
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
        self.text('Xem tin nhắn')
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
        self.text('Xem tin nhắn')  # SPEC V6.5 D: history is shown on request only.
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

    def test_chat_button_explains_plain_chat_without_posting_its_label(self):
        self.controller.sync_events(now=100)
        before = core._read_events('test')
        self.text('Chat')
        self.assertEqual([], self.jobs())
        self.assertEqual(before, core._read_events('test'))
        self.assertIn('Chat', self.outputs()[-1]['parameters']['text'])
        self.assertIn('gõ', self.outputs()[-1]['parameters']['text'].lower())

    def test_new_and_already_sent_list_labels_only_navigate(self):
        self.controller.sync_events(now=100)
        for label in ('Danh sách việc', 'Công việc'):
            self.text(label)
            self.assertIn('Đang mở', str(self.outputs()[-1]['parameters'].get('reply_markup')))
        for label in ('Xem tin nhắn', 'Hội thoại'):
            self.text(label)
            self.assertIn('Tải toàn bộ lịch sử',
                          str(self.outputs()[-1]['parameters'].get('reply_markup')))
        self.assertEqual([], self.jobs())

    def test_chat_button_keeps_draft_until_explicit_cancel_and_returns_to_chat(self):
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Nội dung chưa gửi')
        before = core._read_events('test')
        self.text('Chat')
        self.assertEqual(['Nội dung chưa gửi'], self.store.read('session')['draft']['parts'])
        self.assertIn('Tiếp tục soạn', str(self.outputs()[-1]['parameters'].get('reply_markup')))
        self.assertIn('Hủy bản nháp, về Chat', str(self.outputs()[-1]['parameters'].get('reply_markup')))
        self.assertEqual([], self.jobs())
        self.button('Hủy bản nháp, về Chat')
        self.assertIsNone(self.store.read('session').get('draft'))
        self.assertEqual([], self.jobs())
        self.assertEqual(before, core._read_events('test'))
        self.assertIn('Chat', self.outputs()[-1]['parameters']['text'])

    def test_stale_cancel_cannot_erase_a_newer_draft(self):
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Bản nháp cũ')
        self.text('Chat')
        self.text('/cancel')
        self.text('Thảo luận')
        self.text('Bản nháp mới')
        self.button('Hủy bản nháp, về Chat')
        self.assertEqual(['Bản nháp mới'], self.store.read('session')['draft']['parts'])
        self.assertEqual([], self.jobs())

    def test_pending_owner_request_cannot_be_cancelled_as_if_it_were_unsent(self):
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Yêu cầu đã xếp')
        self.button('Xem trước')
        self.button('Xác nhận')
        pending = self.store.read('session')['draft']['pending_job']
        self.text('Chat')
        self.assertEqual(pending, self.store.read('session')['draft']['pending_job'])
        self.assertNotIn('Hủy bản nháp, về Chat', str(self.outputs()[-1]['parameters'].get('reply_markup')))
        self.text('/cancel')
        self.assertEqual(pending, self.store.read('session')['draft']['pending_job'])
        self.assertEqual(1, len(self.jobs()))

    def _open_project_flow(self, launch_project):
        from traodoi_telegram_ui import DesktopBridge
        other = Path(self.tmp.name) / 'dự án khác'
        other.mkdir()
        bridge = DesktopBridge(core, self.store, str(self.project), 'window',
            get_thread=lambda: 'test', select_thread=lambda _: None, launch_project=launch_project)
        bridge.publish(now=100)
        self.controller.sync_events(now=100)
        self.text('Cấu hình')
        self.button('Mở thư mục dự án')
        self.text(str(other))
        self.button('Xác nhận mở dự án')
        job = self.jobs()[-1]
        self.assertEqual('open_project', job['op'])
        self.assertEqual(job['id'], self.store.read('session')['draft']['pending_job'])
        bridge.process_jobs(now=101)
        self.controller.sync_events(now=101)
        return job, canonical_project(str(other))

    def test_saved_open_project_clears_its_draft_so_new_work_starts(self):
        # Native R9 (main bot, 2026-11-07): after "Xác nhận mở dự án" the open_project draft
        # stayed, so the next Việc mới answered "Đang có bản nháp…" until /cancel.
        opened = []
        job, other = self._open_project_flow(opened.append)
        self.assertEqual('saved', self.store.read('result-' + job['id'])['status'])
        self.assertEqual([other], opened)
        self.assertIn(other, self.store.settings()['projects'])
        self.assertIsNone(self.store.read('session').get('draft'))
        self.text('Việc mới', now=101)
        self.assertEqual('new', self.store.read('session')['draft']['kind'])

    def test_failed_open_project_keeps_its_draft(self):
        def refuse(_project):
            raise ValueError('Không mở được dự án.')
        job, _other = self._open_project_flow(refuse)
        self.assertNotEqual('saved', self.store.read('result-' + job['id'])['status'])
        draft = self.store.read('session')['draft']
        self.assertEqual(('open_project', job['id']), (draft['kind'], draft['pending_job']))

    def test_rejected_open_project_can_still_be_discarded(self):
        # Codex review of 8b27361: once the GUI's verified rejection was notified, /cancel
        # must release the open_project draft, exactly as it does for owner/suffix jobs.
        def refuse(_project):
            raise ValueError('Không mở được dự án.')
        job, _other = self._open_project_flow(refuse)
        receipt = self.store.read('result-' + job['id'])
        self.assertEqual(('rejected', True), (receipt['status'], receipt.get('notified')))
        self.text('/cancel', now=101)
        self.assertIsNone(self.store.read('session').get('draft'))
        self.assertEqual(1, len(self.jobs()))

    def test_real_expired_gui_rejection_allows_local_discard_then_new_chat(self):
        from traodoi_telegram_ui import DesktopBridge
        bridge = DesktopBridge(core, self.store, str(self.project), 'window',
            get_thread=lambda: 'test', select_thread=lambda _: None, launch_project=lambda _: None)
        bridge.publish(now=100)
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Expired scope')
        self.button('Xem trước')
        self.button('Xác nhận')
        job = self.jobs()[0]
        before = core._read_events('test')
        bridge.process_jobs(now=701)
        receipt_name = 'result-' + job['id']
        self.assertEqual('rejected', self.store.read(receipt_name)['status'])
        self.controller.sync_events(now=701)
        self.assertTrue(self.store.read(receipt_name)['notified'])
        self.text('Chat', now=701)
        self.assertIn('Hủy bản nháp, về Chat', str(self.outputs()[-1]['parameters'].get('reply_markup')))
        self.button('Hủy bản nháp, về Chat', now=701)
        self.assertIsNone(self.store.read('session').get('draft'))
        self.assertEqual('rejected', self.store.read(receipt_name)['status'])
        self.assertEqual(job, self.store.read('job-' + job['id']))
        self.assertEqual(before, core._read_events('test'))
        self.text('Tin mới sau từ chối', now=701)
        self.assertEqual(2, len(self.jobs()))
        self.assertEqual('Tin mới sau từ chối',
                         next(j for j in self.jobs() if j['id'] != job['id'])['payload']['request']['payload']['text'])

    def test_untrusted_or_nonterminal_receipt_cannot_unlock_queued_draft(self):
        self.controller.sync_events(now=100)
        self.text('Thảo luận')
        self.text('Giữ nguyên')
        self.button('Xem trước')
        self.button('Xác nhận')
        job = self.jobs()[0]
        receipt_name = 'result-' + job['id']
        cases = [('applying', job['id'], job['project']),
                 ('uncertain', job['id'], job['project']),
                 ('rejected', 'wrong-id', job['project']),
                 ('rejected', job['id'], 'wrong-project')]
        for status, ident, project in cases:
            self.store.write(receipt_name, {'id': ident, 'project': project,
                'thread': 'test', 'status': status, 'notified': True, 'message': 'Test'})
            self.text('Chat')
            self.assertNotIn('Hủy bản nháp, về Chat',
                             str(self.outputs()[-1]['parameters'].get('reply_markup')))
            self.text('/cancel')
            self.assertEqual(job['id'], self.store.read('session')['draft']['pending_job'])
        self.assertEqual(1, len(self.jobs()))

    def test_repeated_keyboard_update_still_produces_only_one_draft_intent(self):
        self.controller.sync_events(now=100)
        update = self.text('CHỐT')
        self.assertEqual('decision', self.store.read('session').get('draft', {}).get('kind'))
        revision = self.store.read('session')['intent_revision']
        self.controller.handle_update(update, now=100)
        self.assertEqual(revision, self.store.read('session')['intent_revision'])
        self.assertEqual('decision', self.store.read('session')['draft']['kind'])
        self.assertEqual([], self.jobs())
