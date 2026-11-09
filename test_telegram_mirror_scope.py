"""SPEC V6.5 D / NGHIỆM THU 2,4: scoped outbox, seeded tails, no implicit history."""
import threading
import time
import unittest
from unittest.mock import patch

import telegram_test_secrets  # noqa: F401  (macOS: in-memory token store)
from test_telegram_actions import ControllerFixture, core, OwnerActions
from traodoi_bridge import canonical_project
from traodoi_telegram import TelegramController, _id, project_key
import traodoi_telegram_ui as ui

TOKEN = '123456:' + 'A' * 35


class MirrorScopeTests(ControllerFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(self.store, 'get_token', return_value=TOKEN))
        self.setup = ui.SetupActions(self.store, self.project, core=core)

    def outputs(self):
        return sorted((v for _, v in self.store.records('out-') if v['method'] == 'sendMessage'),
                      key=lambda r: r['order'])

    def texts(self):
        return '\n'.join(r['parameters']['text'] for r in self.outputs())

    def post(self, body):
        request = OwnerActions(core).prepare(str(self.project), 'test', 'chat', body=body)
        self.assertEqual('saved', OwnerActions(core).execute(request)['status'])

    def checkpoint(self):
        return self.store.read('mirror-' + _id(self.controller.identity, project_key(str(self.project))))

    def test_every_chunk_of_a_mirrored_event_carries_its_project_and_thread(self):
        self.controller.sync_events(now=100)
        self.post('Dài ' + 'x' * 8000)
        self.controller.sync_events(now=100)
        chunks = [r for r in self.outputs() if 'Dài ' in r['parameters']['text'] or 'xxxx' in r['parameters']['text']]
        self.assertGreaterEqual(len(chunks), 3)
        for record in chunks:
            self.assertEqual((canonical_project(self.project), 'test'), (record['project'], record['thread']))

    def test_job_result_notice_carries_its_project(self):
        self.controller.sync_events(now=100)
        self.store.write('job-j1', dict(id='j1', op='select', project=canonical_project(self.project),
            bot_id=12345, user_id=9, chat_id=9, payload={'thread': 'test'}))
        self.store.write('result-j1', dict(id='j1', project=canonical_project(self.project), thread='test',
            status='rejected', message='Không lưu thử'))
        self.controller.sync_events(now=100)
        notice = [r for r in self.outputs() if 'Không lưu thử' in r['parameters']['text']]
        self.assertEqual(1, len(notice))
        self.assertEqual(canonical_project(self.project), notice[0]['project'])

    def test_pending_text_of_a_removed_project_is_not_sent(self):
        self.controller.sync_events(now=100)
        self.post('Không gửi sau khi gỡ')
        self.controller.sync_events(now=100)
        pending = [name for name, r in self.store.records('out-')
                   if 'Không gửi sau khi gỡ' in r.get('parameters', {}).get('text', '')]
        self.assertTrue(pending)
        ui.remove_project(self.store, self.project)
        while self.controller.flush_outbox(now=200):
            pass
        sent = [p.get('text', '') for m, p in self.api.calls if m == 'sendMessage']
        self.assertFalse(any('Không gửi sau khi gỡ' in text for text in sent))
        self.assertTrue(all(self.store.read(name)['status'] == 'rejected' for name in pending))

    def test_reallowing_a_project_does_not_replay_its_backlog(self):
        self.controller.sync_events(now=100)
        ui.remove_project(self.store, self.project)
        self.controller.sync_events(now=100)
        self.post('Tin lúc dự án bị gỡ')
        ui.allow_project(core, self.store, self.project)
        self.controller.sync_events(now=100)
        self.assertNotIn('Tin lúc dự án bị gỡ', self.texts())
        self.post('Tin sau khi cho phép lại')
        self.controller.sync_events(now=100)
        self.assertIn('Tin sau khi cho phép lại', self.texts())

    def test_global_off_then_on_does_not_replay_but_explicit_history_shows_it(self):
        self.controller.sync_events(now=100)
        self.setup.disable()
        self.post('Tin lúc tắt Telegram')
        self.setup.enable()
        self.controller.sync_events(now=100)
        self.assertNotIn('Tin lúc tắt Telegram', self.texts())
        self.text('Xem tin nhắn')
        self.assertIn('Tin lúc tắt Telegram', self.texts())

    def test_failed_seed_never_leaves_mirroring_enabled_on_the_old_checkpoint(self):
        # Codex review r2 P2: seed first, commit the enabling settings only after it.
        import traodoi_telegram
        self.controller.sync_events(now=100)
        self.setup.disable()
        self.post('Tin lúc tắt khi seed lỗi')
        with patch.object(traodoi_telegram, 'seed_mirror', side_effect=OSError('seed failed')):
            with self.assertRaises(OSError):
                self.setup.enable()
        self.assertFalse(self.store.settings()['enabled'])
        self.controller.sync_events(now=100)
        self.assertNotIn('Tin lúc tắt khi seed lỗi', self.texts())
        self.setup.enable()  # A later successful enable recovers safely.
        ui.remove_project(self.store, self.project)
        self.post('Tin lúc gỡ dự án khi seed lỗi')
        with patch.object(traodoi_telegram, 'seed_mirror', side_effect=OSError('seed failed')):
            with self.assertRaises(OSError):
                ui.allow_project(core, self.store, self.project)
        self.assertNotIn(canonical_project(self.project), self.store.settings()['projects'])
        ui.allow_project(core, self.store, self.project)
        self.controller.sync_events(now=100)
        self.assertNotIn('Tin lúc tắt khi seed lỗi', self.texts())
        self.assertNotIn('Tin lúc gỡ dự án khi seed lỗi', self.texts())

    def test_repairing_the_same_identity_does_not_replay_backlog(self):
        self.controller.sync_events(now=100)
        code = self.setup.begin_pairing()
        self.post('Tin lúc ghép lại')
        self.assertTrue(self.store.offer_pairing(code, 9, 9))
        self.setup.confirm_pairing(9, 9)
        TelegramController(core, self.store, self.api).sync_events(now=100)
        self.assertNotIn('Tin lúc ghép lại', self.texts())

    def test_first_panel_upgrade_and_pc_change_never_emit_history_implicitly(self):
        self.post('Tin cũ trong việc')
        close = OwnerActions(core).prepare(str(self.project), 'test', 'close')
        self.assertEqual('saved', OwnerActions(core).execute(close, confirmation=close['confirmation'])['status'])
        with __import__('contextlib').redirect_stdout(__import__('io').StringIO()):
            core.cmd_new(__import__('argparse').Namespace(title='Khác', sender='user', id='other', max_rounds=3,
                decider='user', debate=False, text='Việc khác', file=None, project=str(self.project), from_gui=True))
        self.controller.sync_events(now=100)  # First panel (ui_ready false).
        self.assertNotIn('Tin cũ trong việc', self.texts())
        session = self.store.read('session')
        self.store.write('session', {**session, 'ui_ready': False})
        self.controller.sync_events(now=100)  # Upgrade UI.
        self.assertNotIn('Tin cũ trong việc', self.texts())
        self.store.write(self.view_name, {**self.view, 'thread': 'other', 'selection': 'two'})
        self.controller.sync_events(now=100)  # PC changed work.
        self.assertNotIn('Việc khác', self.texts())
        self.assertNotIn('Lịch sử gần nhất', self.texts())
        self.text('Xem tin nhắn')
        self.assertIn('Việc khác', self.texts())

    def settings_window(self):
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        def cleanup():
            # Destroy and collect Tk objects on the main thread; a later threaded test must
            # never finalize them (Tcl_AsyncDelete).
            import gc
            root.destroy()
            gc.collect()
        self.addCleanup(cleanup)
        with patch.object(ui.TelegramSettings, 'refresh', lambda self: None):
            return ui.TelegramSettings(root, core, self.store, self.project, restart=lambda: None)

    @staticmethod
    def button(widget, text):
        for child in widget.winfo_children():
            try:
                if child.cget('text') == text:
                    return child
            except Exception:
                pass
            found = MirrorScopeTests.button(child, text)
            if found is not None:
                return found
        return None

    def test_settings_window_buttons_remove_and_allow_projects(self):
        # Codex review r2 P2: the real button callbacks, not only the helpers.
        window = self.settings_window()
        window.projects.selection_set(0)
        self.button(window.window, 'Bỏ dự án đã chọn').invoke()
        self.assertNotIn(canonical_project(self.project), self.store.settings()['projects'])
        with patch('tkinter.filedialog.askdirectory', return_value=str(self.project)):
            self.button(window.window, 'Thêm dự án…').invoke()
        self.assertIn(canonical_project(self.project), self.store.settings()['projects'])

    def test_legacy_pending_text_without_scope_is_held_with_a_migration_receipt(self):
        self.store.write('out-legacy1', dict(method='sendMessage', status='pending', order=1, created_at=1,
            identity=self.controller.identity, parameters={'chat_id': 9, 'text': 'Tin cũ không rõ dự án'}))
        self.store.write('out-legacy2', dict(method='answerCallbackQuery', status='pending', order=2,
            created_at=1, identity=self.controller.identity, parameters={'callback_query_id': 'c'}))
        while self.controller.flush_outbox(now=200):
            pass
        sent = [m for m, _ in self.api.calls]
        self.assertNotIn('sendMessage', sent)
        self.assertIn('answerCallbackQuery', sent)
        self.assertEqual('held', self.store.read('out-legacy1')['status'])
        self.assertIn('out-legacy1', self.store.read('migration-scope')['held'])

    def test_worker_and_gui_serialise_on_the_mirror_lock_without_backlog(self):
        self.controller.sync_events(now=100)
        reading, release = threading.Event(), threading.Event()
        original = core._read_events
        def slow(thread, *args, **kwargs):
            if threading.current_thread().name == 'worker':
                reading.set()
                release.wait(2)
            return original(thread, *args, **kwargs)
        self.post('Tin trước khi tắt')
        worker = threading.Thread(target=lambda: self.controller.sync_events(now=100), name='worker')
        with patch.object(core, '_read_events', side_effect=slow):
            worker.start()
            self.assertTrue(reading.wait(2))
            gui = threading.Thread(target=lambda: (self.setup.disable(), self.post('Tin lúc tắt'),
                                                   self.setup.enable()), name='gui')
            gui.start()
            time.sleep(0.2)
            self.assertTrue(gui.is_alive())  # The GUI waits for the worker's mirror section.
            release.set()
            worker.join(5)
            gui.join(5)
        self.assertFalse(worker.is_alive() or gui.is_alive())
        self.controller.sync_events(now=100)
        self.assertNotIn('Tin lúc tắt', self.texts())
        self.assertEqual(len(core._read_events('test')), self.checkpoint()['tails']['test'])

    def test_worker_skips_the_tick_when_the_mirror_lock_times_out(self):
        self.controller.sync_events(now=100)
        before = self.checkpoint()
        self.post('Tin khi khóa bận')
        held, done = threading.Event(), threading.Event()
        def hold():
            with self.store._locked('mirror'):
                held.set()
                done.wait(5)
        holder = threading.Thread(target=hold)
        holder.start()
        self.assertTrue(held.wait(2))
        try:
            self.controller.sync_events(now=100)
        finally:
            done.set()
            holder.join(5)
        self.assertEqual(before, self.checkpoint())
        self.assertNotIn('Tin khi khóa bận', self.texts())
        self.controller.sync_events(now=100)
        self.assertIn('Tin khi khóa bận', self.texts())


if __name__ == '__main__':
    unittest.main()
