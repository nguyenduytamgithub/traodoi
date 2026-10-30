from test_telegram_actions import ControllerFixture, core, OwnerActions
from traodoi_telegram_api import TelegramError
import argparse
from contextlib import redirect_stdout
import io
import hashlib
import json
from test_session_fixture import session_args


class Sync(ControllerFixture):
    def evidence_report(self, args):
        # New owner decisions opt into evidence_v1. Mirror/export tests still
        # submit real reports with an immutable fixture and independent log copy.
        artifact=self.project/'report-artifact.txt'
        artifact.write_text('export/mirror fixture',encoding='utf-8')
        descriptor={'type':'files','files':[{'path':str(artifact.resolve()),
            'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}]}
        data={'artifacts':{'codex':descriptor},'verification_level':'co_lap'}
        if args.review:
            log=self.project/'review-check.log'
            log.write_text('Fixture identity and readback checked by reviewer',encoding='utf-8')
            data['attach']=[str(log)]
            args.text+='\nTỰ KIỂM: Đọc fixture và log đính kèm.\nPHẢN VÍ DỤ: Bên cùng đọc là export/mirror; hợp đồng runtime Telegram ngoài phạm vi cô lập.\nCHƯA CHỨNG MINH: Runtime ngoài phạm vi; các tiêu chí cô lập đã kiểm.'
        submission=self.project/('submission-'+args.sender+'.json')
        submission.write_text(json.dumps(data),encoding='utf-8')
        args.submission_file=str(submission)
        return core.cmd_report(args)

    def export_history(self):
        self.text('/history')
        self.button('Tải toàn bộ lịch sử (.txt)')
        return next((name, v) for name, v in self.store.records('out-') if v['method'] == 'sendDocument')

    def test_history_export_is_full_utf8_snapshot_without_cursor_mutation(self):
        self.select()
        for index in range(9):
            req = OwnerActions(core).prepare(str(self.project), 'test', 'chat', body=f'Entry {index} 🙂')
            OwnerActions(core).execute(req)
        req = OwnerActions(core).prepare(str(self.project), 'test', 'decision', body='Export decision')
        OwnerActions(core).execute(req, confirmation=req['confirmation'])
        with redirect_stdout(io.StringIO()):
            for sender, review, verdict in [('codex', False, None), ('claude', True, 'pass')]:
                self.evidence_report(argparse.Namespace(thread='test', sender=sender, status='done', decision_index=11,
                    review=review, cycle=1, verdict=verdict,
                    text=f'KẾT QUẢ: {sender}\nBẰNG CHỨNG: Kiểm thử\nCÒN VƯỚNG: Không', file=None))
        before = core._read_events('test')
        core._save_cursor('codex', {'test': 1})
        core._save_cursor('claude', {'test': 2})
        cursor_before = {str(p): p.read_bytes() for p in self.home.rglob('*') if p.is_file() and 'telegram' not in p.parts}
        name, record = self.export_history()
        snapshot = record['document']['text']
        for event in before:
            if event.get('text'):
                self.assertIn(event['text'], snapshot)
        self.assertEqual(len(before), snapshot.count(' | #'))
        cursor_after = {str(p): p.read_bytes() for p in self.home.rglob('*') if p.is_file() and 'telegram' not in p.parts}
        # Telegram lock files can be created; all pre-existing canonical files retain bytes.
        self.assertTrue(all(cursor_after.get(p) == body for p, body in cursor_before.items()))
        for other_name, value in self.store.records('out-'):
            if other_name != name:
                self.store.write(other_name, {**value, 'status': 'sent'})
        self.controller.flush_outbox(now=100)
        self.assertEqual('sendDocument', self.api.calls[-1][0])
        self.assertEqual(snapshot, self.api.calls[-1][1]['content'].decode('utf-8'))
        self.assertEqual('sent', self.store.read(name)['status'])
        self.assertEqual(before, core._read_events('test'))

    def test_uncertain_history_document_is_not_resent(self):
        self.select()
        name, record = self.export_history()
        for other_name, value in self.store.records('out-'):
            if other_name != name:
                self.store.write(other_name, {**value, 'status': 'sent'})
        self.api.error = TelegramError('Lost response', uncertain=True)
        self.controller.flush_outbox(now=100)
        from traodoi_telegram import TelegramController
        TelegramController(core, self.store, self.api).flush_outbox(now=102)
        self.assertEqual(1, len(self.api.calls))
        self.assertEqual('uncertain', self.store.read(name)['status'])

    def test_removed_project_cannot_deliver_pending_history_document(self):
        self.select()
        name, _ = self.export_history()
        cfg = self.store.settings()
        self.store.write('settings', {**cfg, 'projects': []})
        for other_name, value in self.store.records('out-'):
            if other_name != name:
                self.store.write(other_name, {**value, 'status': 'sent'})
        self.controller.flush_outbox(now=100)
        self.assertEqual([], self.api.calls)
        self.assertEqual('rejected', self.store.read(name)['status'])

    def test_saved_new_thread_receipt_refreshes_only_matching_session(self):
        from traodoi_telegram_ui import DesktopBridge
        selected = ['test']
        bridge = DesktopBridge(core, self.store, str(self.project), 'window', get_thread=lambda: selected[0],
            select_thread=lambda thread: selected.__setitem__(0, thread), launch_project=lambda _: None)
        bridge.publish(now=100)
        self.select()
        self.button('Việc mới')
        self.text('New task')
        self.button('Xem trước')
        self.button('Gửi')
        self.button('Xác nhận')
        job = self.jobs()[0]
        bridge.process_jobs(now=100)
        bridge.publish(now=100)  # Keep the fixture clock aligned after GUI selection.
        self.controller.sync_events(now=100)
        self.assertEqual(job['payload']['request']['thread'], self.store.read('session')['context']['thread'])
        self.text('Follow up')
        self.assertEqual(2, len(self.jobs()))
        current = self.store.read('session')['context']
        changed = {**current, 'selection': 'owner-switched-again'}
        self.store.mutate('session', lambda s: {**s, 'context': changed})
        receipt_name = 'result-' + job['id']
        self.store.mutate(receipt_name, lambda r: {**r, 'notified': False})
        self.controller.sync_events(now=100)
        self.assertEqual(changed, self.store.read('session')['context'])

    def test_applying_receipt_does_not_consume_terminal_notification(self):
        self.select()
        self.text('Queued')
        job = self.jobs()[0]
        name = 'result-' + job['id']
        self.store.write(name, {'id': job['id'], 'project': job['project'], 'status': 'applying', 'message': 'Working'})
        self.controller.sync_events(now=100)
        self.assertFalse(self.store.read(name).get('notified'))
        self.store.write(name, {'id': job['id'], 'project': job['project'], 'status': 'saved', 'message': 'Final receipt'})
        self.controller.sync_events(now=100)
        texts = [v['parameters'].get('text', '') for _, v in self.store.records('out-')]
        self.assertEqual(1, sum('Final receipt' in t for t in texts))

    def test_callback_answer_bypasses_throttled_text_without_replaying_action(self):
        self.select()
        self.store.write('throttle', {'9': 100})
        self.controller.flush_outbox(now=100)
        self.assertTrue(self.api.calls, 'Callback answer must bypass text throttle')
        self.assertEqual('answerCallbackQuery', self.api.calls[0][0])
        self.assertTrue(any(v['method'] == 'answerCallbackQuery' and v['status'] == 'sent' for _, v in self.store.records('out-')))
        self.button('Thảo luận')
        self.text('Scope')
        self.button('Xem trước')
        update = self.button('Xác nhận')
        update['update_id'] = 999
        update['callback_query']['id'] = '999'
        self.controller.handle_update(update, now=100)
        self.assertEqual(1, len(self.jobs()))

    def test_status_uses_readable_execution_review_and_complete(self):
        self.select()
        req = OwnerActions(core).prepare(str(self.project), 'test', 'decision', body='Do work')
        OwnerActions(core).execute(req, confirmation=req['confirmation'])
        def status():
            self.text('/status')
            return max((v for _, v in self.store.records('out-') if v['method'] == 'sendMessage'), key=lambda v: v['order'])['parameters']['text']
        self.assertIn('Chờ báo cáo thực hiện', status())
        body = 'KẾT QUẢ: Đã kiểm\nBẰNG CHỨNG: Kiểm thử\nCÒN VƯỚNG: Không'
        with redirect_stdout(io.StringIO()):
            self.evidence_report(argparse.Namespace(thread='test', sender='codex', status='done', decision_index=2,
                review=False, cycle=1, verdict=None, text=body, file=None))
        self.assertIn('Chờ review', status())
        with redirect_stdout(io.StringIO()):
            self.evidence_report(argparse.Namespace(thread='test', sender='claude', status='done', decision_index=2,
                review=True, cycle=1, verdict='pass', text=body, file=None))
        output = status()
        self.assertIn('Đã có đủ báo cáo thực hiện và review đạt', output)
        self.assertIn('Vòng: 1', output)
        self.assertNotIn('{', output)

    def test_real_desktop_consumes_controller_chat_and_chot(self):
        from traodoi_telegram_ui import DesktopBridge
        bridge = DesktopBridge(core, self.store, str(self.project), 'window', get_thread=lambda: 'test',
            select_thread=lambda _: None, launch_project=lambda _: None)
        bridge.publish(now=100)
        self.select()
        self.text('Desktop chat')
        bridge.process_jobs(now=100)
        self.assertEqual('Desktop chat', core._read_events('test')[-1]['text'])
        self.button('CHỐT')
        self.text('Desktop decision')
        self.button('Xem trước')
        self.button('Codex')
        self.button('Cả hai')
        self.button('Xác nhận CHỐT')
        bridge.process_jobs(now=100)
        self.assertEqual('decision', core._read_events('test')[-1]['kind'])
        self.assertEqual('both', core._read_events('test')[-1]['assignee'])

    def test_execution_and_review_report_mirror_once_with_cycle_verdict(self):
        self.select()
        req = OwnerActions(core).prepare(str(self.project), 'test', 'decision', body='Do work')
        self.assertEqual('saved', OwnerActions(core).execute(req, confirmation=req['confirmation'])['status'])
        self.controller.sync_events(now=100)
        body = 'KẾT QUẢ: Đã kiểm\nBẰNG CHỨNG: Kiểm thử\nCÒN VƯỚNG: Không'
        with redirect_stdout(io.StringIO()):
            for sender, review, verdict in [('codex', False, None), ('claude', True, 'pass')]:
                self.evidence_report(argparse.Namespace(thread='test', sender=sender, status='done',
                    decision_index=2, review=review, cycle=1, verdict=verdict, text=body, file=None))
        self.controller.sync_events(now=100)
        self.controller.sync_events(now=100)
        texts = [v['parameters'].get('text', '') for _, v in self.store.records('out-')]
        self.assertEqual(2, sum('| Báo cáo' in t for t in texts))
        self.assertEqual(1, sum('Đánh giá: đạt' in t for t in texts))

    def test_real_user_agent_and_report_events_name_the_sender_in_mirror_and_history(self):
        self.select()
        self.controller.sync_events(now=100)
        owner = OwnerActions(core)
        owner.execute(owner.prepare(str(self.project), 'test', 'chat', body='Lời của chủ'))
        through = len(core.fold(core._read_events('test'))['messages'])
        with redirect_stdout(io.StringIO()):
            core.cmd_post(core.build_parser().parse_args(session_args(self.home,
                ['post', 'test', '--from', 'codex', '--text', 'Lời của Codex', '--reply-through', str(through)])))
        owner.execute(owner.prepare(str(self.project), 'test', 'chat', body='Lời chủ tiếp'))
        through = len(core.fold(core._read_events('test'))['messages'])
        with redirect_stdout(io.StringIO()):
            core.cmd_post(core.build_parser().parse_args(session_args(self.home,
                ['post', 'test', '--from', 'claude', '--text', 'Lời của Claude', '--reply-through', str(through)])))
        decision = owner.prepare(str(self.project), 'test', 'decision', body='Kiểm tra việc')
        owner.execute(decision, confirmation=decision['confirmation'])
        decision_index = len(core.fold(core._read_events('test'))['messages'])
        body = 'KẾT QUẢ: Đã kiểm\nBẰNG CHỨNG: Sự kiện thật\nCÒN VƯỚNG: Không'
        with redirect_stdout(io.StringIO()):
            self.evidence_report(argparse.Namespace(thread='test', sender='codex', status='done',
                decision_index=decision_index, review=False, cycle=1, verdict=None,
                text='Codex report\n' + body, file=None))
            self.evidence_report(argparse.Namespace(thread='test', sender='claude', status='done',
                decision_index=decision_index, review=True, cycle=1, verdict='pass',
                text='Claude review\n' + body, file=None))
        self.controller.sync_events(now=100)
        mirror = [v['parameters']['text'] for _, v in self.store.records('out-')
                  if v['method'] == 'sendMessage']
        for sender, marker in [('Bạn', 'Lời của chủ'), ('Codex', 'Lời của Codex'),
                               ('Claude', 'Lời của Claude'), ('Codex', 'Codex report'),
                               ('Claude', 'Claude review')]:
            self.assertTrue(any(t.startswith(sender + ' |') and marker in t for t in mirror),
                            (sender, marker))
        self.text('/history')
        history = [v['parameters']['text'] for _, v in self.store.records('out-')
                   if v['method'] == 'sendMessage']
        self.assertTrue(any(t.startswith('Claude | Báo cáo') and 'Claude review' in t for t in history))

    def test_every_bubble_of_a_long_mirrored_event_repeats_its_sender(self):
        self.select()
        self.controller.sync_events(now=100)
        body = '🙂' * 5000
        owner = OwnerActions(core)
        owner.execute(owner.prepare(str(self.project), 'test', 'chat', body=body))
        index = len(core._read_events('test'))
        self.controller.sync_events(now=100)
        bubbles = [v['parameters']['text'] for _, v in self.store.records('out-')
                   if v['method'] == 'sendMessage' and f'| #{index}' in v['parameters']['text']]
        self.assertGreater(len(bubbles), 1)
        self.assertTrue(all(t.startswith('Bạn | Tin nhắn') for t in bubbles))

    def test_mirror_baseline_new_event_and_result_once(self):
        self.assertTrue(hasattr(self.controller, 'sync_events'), 'Mirror missing')
        self.select()
        self.controller.sync_events(now=100)
        self.text('Real event')
        job = self.jobs()[0]
        result = OwnerActions(core).execute(job['payload']['request'])
        self.store.write('result-' + job['id'], {**result, 'id': job['id'], 'project': job['project']})
        self.controller.sync_events(now=100)
        before = self.store.records('out-')
        self.controller.sync_events(now=100)
        self.assertEqual(before, self.store.records('out-'))
        texts = [v['parameters'].get('text', '') for _, v in before]
        self.assertEqual(1, sum('Real event' in t and '| #' in t for t in texts))
        self.assertTrue(any('Đã lưu' in t for t in texts))
    def test_long_unicode_exact_parts_and_throttle(self):
        self.assertTrue(hasattr(self.controller, 'flush_outbox'), 'Outbox missing')
        body = '🙂a\n' * 5000
        self.controller._emit(body, key='long')
        records = sorted((v for _, v in self.store.records('out-')), key=lambda v: v['order'])
        self.assertEqual(body, ''.join(v['parameters'].get('text', '').split('\n', 1)[1] for v in records))
        self.assertTrue(all(len(v['parameters'].get('text', '').encode('utf-16-le')) // 2 <= 4000 for v in records))
        self.controller.flush_outbox(now=100)
        self.controller.flush_outbox(now=100)
        self.assertEqual(1, len(self.api.calls))
    def test_uncertain_send_is_never_retried_after_restart(self):
        self.assertTrue(hasattr(self.controller, 'flush_outbox'), 'Outbox missing')
        self.controller._emit('Once')
        self.api.error = TelegramError('Network failed', uncertain=True)
        self.controller.flush_outbox(now=100)
        from traodoi_telegram import TelegramController
        restart = TelegramController(core, self.store, self.api)
        restart.flush_outbox(now=102)
        self.assertEqual(1, len(self.api.calls))
        self.assertEqual('uncertain', self.store.records('out-')[0][1]['status'])
    def test_suffix_revision_queue_has_no_direct_write(self):
        from traodoi_suffixes import load_setting, setting_revision
        self.select()
        self.text('Cấu hình')
        before = load_setting(core.BUS, 'decision', core.DISCUSSION_REQUIREMENTS)
        self.button('Hậu tố CHỐT')
        self.button('Sửa nội dung')
        self.text('New suffix')
        self.button('Lưu hậu tố')
        payload = self.jobs()[0]['payload']
        self.assertEqual(setting_revision(before), payload['expected'])
        self.assertEqual('New suffix', payload['value']['text'])
        self.assertEqual(before, load_setting(core.BUS, 'decision', core.DISCUSSION_REQUIREMENTS))

    def test_saved_draft_receipt_allows_next_plain_chat(self):
        self.select()
        self.button('Thảo luận')
        self.text('Scope')
        self.button('Xem trước')
        self.button('Xác nhận')
        job = self.jobs()[0]
        result = OwnerActions(core).execute(job['payload']['request'], confirmation=job['payload']['confirmation'])
        self.store.write('result-' + job['id'], {**result, 'id': job['id'], 'project': job['project']})
        self.controller.sync_events(now=100)
        self.text('Next chat')
        self.assertEqual(2, len(self.jobs()))
        self.assertTrue(any(j['payload']['request']['action'] == 'chat' for j in self.jobs()))

    def test_pending_output_cannot_cross_owner_or_bot_change(self):
        self.controller._emit('Private content')
        cfg = self.store.settings()
        self.store.write('settings', {**cfg, 'owner_user_id': 10, 'chat_id': 10})
        self.controller.flush_outbox(now=100)
        self.assertEqual([], self.api.calls)
