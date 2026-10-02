from test_telegram_actions import ControllerFixture, core, OwnerActions
from traodoi_telegram_api import TelegramError
import argparse
from contextlib import redirect_stdout
import io


class Sync(ControllerFixture):
    def test_execution_and_review_report_mirror_once_with_cycle_verdict(self):
        self.select()
        req = OwnerActions(core).prepare(str(self.project), 'test', 'decision', body='Do work')
        self.assertEqual('saved', OwnerActions(core).execute(req, confirmation=req['confirmation'])['status'])
        self.controller.sync_events(now=100)
        body = 'KẾT QUẢ: Đã kiểm\nBẰNG CHỨNG: Kiểm thử\nCÒN VƯỚNG: Không'
        with redirect_stdout(io.StringIO()):
            for sender, review, verdict in [('codex', False, None), ('claude', True, 'pass')]:
                core.cmd_report(argparse.Namespace(thread='test', sender=sender, status='done',
                    decision_index=2, review=review, cycle=1, verdict=verdict, text=body, file=None))
        self.controller.sync_events(now=100)
        self.controller.sync_events(now=100)
        texts = [v['parameters']['text'] for _, v in self.store.records('out-')]
        self.assertEqual(2, sum('| report |' in t for t in texts))
        self.assertEqual(1, sum('verdict=pass' in t for t in texts))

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
        texts = [v['parameters']['text'] for _, v in before]
        self.assertEqual(1, sum('Real event' in t and '| #' in t for t in texts))
        self.assertTrue(any('saved' in t for t in texts))
    def test_long_unicode_exact_parts_and_throttle(self):
        self.assertTrue(hasattr(self.controller, 'flush_outbox'), 'Outbox missing')
        body = '🙂a\n' * 5000
        self.controller._emit(body, key='long')
        records = sorted((v for _, v in self.store.records('out-')), key=lambda v: v['order'])
        self.assertEqual(body, ''.join(v['parameters']['text'].split('\n', 1)[1] for v in records))
        self.assertTrue(all(len(v['parameters']['text'].encode('utf-16-le')) // 2 <= 4000 for v in records))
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
