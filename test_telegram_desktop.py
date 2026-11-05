"""The desktop queue boundary executes real owner commands in a temporary home."""
import argparse
from contextlib import redirect_stdout
import importlib.util
import io
from pathlib import Path
import tempfile
import time
import unittest

import traodoi as core
from traodoi_owner import OwnerActions
import telegram_test_secrets  # noqa: F401  (macOS: in-memory token store)
from traodoi_telegram_state import TelegramStore
from traodoi_suffixes import load_setting, save_setting, setting_revision


class DesktopTelegramTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_telegram_ui'), 'Chưa có cầu nối GUI')
        from traodoi_telegram_ui import DesktopBridge
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.project = Path(self.temp.name) / 'project'
        self.project.mkdir()
        old = core.BUS
        self.addCleanup(core._set_bus, old)
        core._set_bus(str(self.home))
        self.enterContext(redirect_stdout(io.StringIO()))
        core.cmd_new(argparse.Namespace(title='Thử', sender='user', id='test', max_rounds=3,
            decider='user', debate=False, text='Bắt đầu', file=None, project=str(self.project), from_gui=True))
        self.store = TelegramStore(self.home)
        self.store.set_token('123456:' + 'A' * 35)
        self.store.save_settings(dict(enabled=True, bot_id=123456, owner_user_id=111, chat_id=111,
                                      projects=[str(self.project)]))
        self.selected = 'test'
        self.launched = []
        self.bridge = DesktopBridge(core, self.store, str(self.project), 'window-one',
            get_thread=lambda: self.selected, select_thread=self.select, launch_project=self.launched.append)
        self.view = self.bridge.publish()

    def select(self, thread):
        self.selected = thread

    def job(self, op='owner', payload=None, ident='one'):
        return dict(id=ident, project=self.view['project'], bot_id=123456, user_id=111,
            chat_id=111, instance_id=self.view['instance_id'], selection=self.view['selection'],
            created_at=time.time(), op=op,
            payload=payload or {'request': OwnerActions(core).prepare(str(self.project), 'test', 'chat', body='Điện thoại')})

    def test_real_message_is_saved_once_and_receipt_is_persisted(self):
        job = self.job()
        self.store.write('job-one', job)
        self.bridge.process_jobs()
        first = self.store.read('result-one')
        self.assertEqual('saved', first['status'])
        self.assertEqual('Điện thoại', core._read_events('test')[-1]['text'])
        before = Path(core._thread_path('test')).read_bytes()
        self.bridge.process_jobs()
        self.assertEqual(before, Path(core._thread_path('test')).read_bytes())
        self.assertEqual(first, self.store.read('result-one'))

    def test_revoked_owner_cannot_execute_a_previously_queued_job(self):
        self.store.write('job-one', self.job())
        cfg = self.store.settings()
        cfg['enabled'] = False
        self.store.save_settings(cfg)
        self.bridge.process_jobs()
        self.assertEqual('rejected', self.store.read('result-one')['status'])
        self.assertEqual(2, len(core._read_events('test')))

    def test_switched_away_and_back_invalidates_old_window_selection(self):
        self.store.write('job-one', self.job())
        self.selected = None
        self.bridge.publish()
        self.selected = 'test'
        self.bridge.publish()
        self.bridge.process_jobs()
        self.assertEqual('rejected', self.store.read('result-one')['status'])
        self.assertEqual(2, len(core._read_events('test')))

    def test_wrong_ids_window_and_expired_jobs_cannot_write(self):
        for number, update in enumerate(({'bot_id': 999}, {'user_id': 999}, {'chat_id': 999},
            {'instance_id': 'stale'}, {'created_at': time.time() - 601})):
            job = self.job(ident=str(number))
            job.update(update)
            self.store.write('job-' + str(number), job)
        self.bridge.process_jobs()
        self.assertEqual(2, len(core._read_events('test')))
        for number in range(5):
            self.assertEqual('rejected', self.store.read('result-' + str(number))['status'])

    def test_payload_cannot_target_another_thread_than_the_confirmed_context(self):
        req = OwnerActions(core).prepare(str(self.project), None, 'new', body='Mới')
        wrong = self.job(payload={'request': req, 'confirmation': req['confirmation']})
        wrong['payload']['request']['project'] = str(Path(self.temp.name))
        self.store.write('job-one', wrong)
        self.bridge.process_jobs()
        self.assertEqual('rejected', self.store.read('result-one')['status'])
        self.assertEqual(1, len(list((self.home / 'threads').glob('*.jsonl'))))

    def test_suffix_job_obeys_compare_and_swap(self):
        value = {'enabled': True, 'text': 'Cũ'}
        save_setting(self.home, 'decision', value)
        job = self.job('suffix_save', dict(kind='decision', value={'enabled': False, 'text': 'Điện thoại'},
                                         expected=setting_revision(value)))
        save_setting(self.home, 'decision', {'enabled': True, 'text': 'Máy tính mới'})
        self.store.write('job-one', job)
        self.bridge.process_jobs()
        self.assertEqual('rejected', self.store.read('result-one')['status'])
        self.assertEqual('Máy tính mới', load_setting(self.home, 'decision', '')['text'])

    def test_select_is_observational_and_updates_selection_nonce(self):
        self.store.write('job-one', self.job('select', {'thread': 'test'}))
        before = Path(core._thread_path('test')).read_bytes()
        self.bridge.process_jobs()
        self.assertEqual('saved', self.store.read('result-one')['status'])
        self.assertEqual('test', self.selected)
        self.assertEqual(before, Path(core._thread_path('test')).read_bytes())

    def test_close_only_clears_its_own_view_record(self):
        name = self.bridge.view_name
        other = dict(self.view, instance_id='new-window')
        self.store.write(name, other)
        self.bridge.close()
        self.assertEqual(other, self.store.read(name))

    def test_consecutive_chats_use_enqueue_order_not_hash_filename_order(self):
        for ident, order, body in [('zz-first', 1, 'Thứ nhất'), ('aa-second', 2, 'Thứ hai')]:
            request = OwnerActions(core).prepare(str(self.project), 'test', 'chat', body=body)
            job = self.job(ident=ident, payload={'request': request})
            job['order'] = order
            self.store.write('job-' + ident, job)
        self.bridge.process_jobs()
        self.assertEqual(['Thứ nhất', 'Thứ hai'], [e['text'] for e in core._read_events('test')[-2:]])


if __name__ == '__main__':
    unittest.main()
