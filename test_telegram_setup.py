import argparse
import tempfile
import shutil
import subprocess
import sys
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import Mock
from unittest.mock import patch

import telegram_test_secrets  # noqa: F401  (macOS: in-memory token store)
import traodoi as core
import traodoi_telegram_ui as ui
from traodoi_telegram_state import TelegramStore

TOKEN = '123456:' + 'A' * 35


class TelegramSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = TelegramStore(Path(self.temp.name) / 'home')
        self.project = Path(self.temp.name) / 'project'
        self.project.mkdir()
        old = core.BUS
        self.addCleanup(core._set_bus, old)
        core._set_bus(str(self.store.home))

    def actions(self, webhook=''):
        self.assertTrue(hasattr(ui, 'SetupActions'), 'Chưa có thiết lập Telegram')
        self.api = Mock()
        self.api.request.side_effect = [{'id': 123456, 'is_bot': True, 'username': 'fixture_bot'}, {'url': webhook}]
        return ui.SetupActions(self.store, self.project, api_factory=lambda token: self.api)

    def test_token_verification_does_not_enable_or_pair_first_sender(self):
        setup = self.actions()
        self.assertEqual('fixture_bot', setup.verify_token(TOKEN))
        self.assertEqual(TOKEN, self.store.get_token())
        self.assertFalse(self.store.settings()['enabled'])
        self.assertIsNone(self.store.settings()['owner_user_id'])
        code = setup.begin_pairing()
        self.assertTrue(self.store.offer_pairing(code, 8, 8))
        self.assertFalse(self.store.settings()['enabled'])
        setup.confirm_pairing(8, 8)
        self.assertTrue(self.store.settings()['enabled'])
        self.assertEqual([core.canonical_project(self.project)], self.store.settings()['projects'])

    def test_existing_webhook_is_refused_without_overwriting_saved_token(self):
        setup = self.actions('https://example.invalid/existing')
        with self.assertRaises(ValueError):
            setup.verify_token(TOKEN)
        self.assertIsNone(self.store.get_token())
        self.assertEqual(['getMe', 'getWebhookInfo'], [c.args[0] for c in self.api.request.call_args_list])

    def test_changing_bot_revokes_old_owner_and_cancel_does_not_enable(self):
        setup = self.actions()
        setup.verify_token(TOKEN)
        code = setup.begin_pairing()
        self.store.offer_pairing(code, 8, 8)
        setup.confirm_pairing(8, 8)
        self.api.request.side_effect = [{'id': 654321, 'is_bot': True, 'username': 'second'}, {'url': ''}]
        setup.verify_token('654321:' + 'B' * 35)
        self.assertFalse(self.store.settings()['enabled'])
        self.assertIsNone(self.store.settings()['owner_user_id'])
        setup.begin_pairing()
        setup.disable()
        self.assertFalse(self.store.settings()['enabled'])
        self.assertFalse(self.store.read('pairing'))

    def test_hidden_worker_is_opt_in_and_bounded_without_system_changes(self):
        self.assertTrue(hasattr(ui, 'ensure_worker'), 'Chưa có vòng đời worker')
        spawn = Mock()
        ui.ensure_worker(core, self.store, spawn=spawn, now=100)
        spawn.assert_not_called()
        setup = self.actions()
        setup.verify_token(TOKEN)
        setup.begin_pairing()
        ui.ensure_worker(core, self.store, spawn=spawn, now=100)
        self.assertEqual(1, spawn.call_count)
        self.assertEqual('telegram-worker', spawn.call_args.args[0][-1])
        if sys.platform == 'win32':
            self.assertTrue(spawn.call_args.kwargs['creationflags'] & 0x08000000)
        else:
            # POSIX: no console to hide; detach from the launcher's session so
            # closing a Terminal (SIGHUP) cannot stop the worker.
            self.assertTrue(spawn.call_args.kwargs['start_new_session'])
        for now in (101, 102, 110):
            ui.ensure_worker(core, self.store, spawn=spawn, now=now)
        self.assertEqual(1, spawn.call_count)
        for now in (170, 240, 310, 500):
            ui.ensure_worker(core, self.store, spawn=spawn, now=now)
        self.assertEqual(3, spawn.call_count)
        self.assertNotIn(TOKEN, repr(spawn.call_args_list))

    def test_successful_worker_heartbeat_resets_exhausted_launch_budget(self):
        setup = self.actions()
        setup.verify_token(TOKEN)
        setup.begin_pairing()
        self.store.write('worker-launch', {'at': 100, 'attempts': 3})
        self.store.write('worker-status', {'at': 120, 'state': 'running', 'pid': 123})
        spawn = Mock()
        self.assertFalse(ui.ensure_worker(core, self.store, spawn=spawn, now=130))
        self.assertEqual({'at': 100, 'attempts': 0}, self.store.read('worker-launch'))
        spawn.assert_not_called()
        self.assertTrue(ui.ensure_worker(core, self.store, spawn=spawn, now=200))
        self.assertEqual(1, spawn.call_count)
        self.assertEqual({'at': 200, 'attempts': 1}, self.store.read('worker-launch'))
        self.assertNotIn(TOKEN, repr(spawn.call_args_list))

    def test_three_failed_launches_remain_capped_and_force_starts_new_budget(self):
        setup = self.actions()
        setup.verify_token(TOKEN)
        setup.begin_pairing()
        self.store.write('worker-launch', {'at': 100, 'attempts': 3})
        self.store.write('worker-status', {'at': 120, 'state': 'connecting', 'pid': 123})
        spawn = Mock()
        self.assertFalse(ui.ensure_worker(core, self.store, spawn=spawn, now=200))
        spawn.assert_not_called()
        self.assertEqual({'at': 100, 'attempts': 3}, self.store.read('worker-launch'))
        self.assertTrue(ui.ensure_worker(core, self.store, force=True, spawn=spawn, now=200))
        self.assertEqual(1, spawn.call_count)
        self.assertEqual({'at': 200, 'attempts': 1}, self.store.read('worker-launch'))

    def test_exhausted_launch_budget_expires_after_cooldown_without_running_worker(self):
        # Sự cố 20/10: mạng chập rồi máy khởi động lại, bộ đếm kẹt ở 3 với trạng thái
        # 'error'; mười ngày sau GUI vẫn không bao giờ dựng lại worker.
        setup = self.actions()
        setup.verify_token(TOKEN)
        setup.begin_pairing()
        self.store.write('worker-launch', {'at': 100, 'attempts': 3})
        self.store.write('worker-status', {'at': 101, 'state': 'error', 'pid': 72936})
        spawn = Mock()
        later = 100 + 10 * 86400
        self.assertTrue(ui.ensure_worker(core, self.store, spawn=spawn, now=later))
        self.assertEqual(1, spawn.call_count)
        self.assertEqual({'at': later, 'attempts': 1}, self.store.read('worker-launch'))
        self.assertNotIn(TOKEN, repr(spawn.call_args_list))

    def test_cooldown_restart_keeps_three_launch_cap_per_window(self):
        setup = self.actions()
        setup.verify_token(TOKEN)
        setup.begin_pairing()
        self.store.write('worker-launch', {'at': 100, 'attempts': 3})
        self.store.write('worker-status', {'at': 101, 'state': 'error', 'pid': 72936})
        spawn = Mock()
        cooldown = ui.WORKER_BUDGET_COOLDOWN
        self.assertGreaterEqual(cooldown, 60)
        self.assertFalse(ui.ensure_worker(core, self.store, spawn=spawn, now=100 + cooldown - 1))
        start = 100 + cooldown
        for now in (start, start + 60, start + 120):
            self.assertTrue(ui.ensure_worker(core, self.store, spawn=spawn, now=now))
        self.assertEqual(3, spawn.call_count)
        self.assertEqual({'at': start + 120, 'attempts': 3}, self.store.read('worker-launch'))
        for now in (start + 180, start + 120 + cooldown - 1):
            self.assertFalse(ui.ensure_worker(core, self.store, spawn=spawn, now=now))
        self.assertEqual(3, spawn.call_count)
        self.assertTrue(ui.ensure_worker(core, self.store, spawn=spawn, now=start + 120 + cooldown))
        self.assertEqual(4, spawn.call_count)
        self.assertEqual({'at': start + 120 + cooldown, 'attempts': 1}, self.store.read('worker-launch'))

    def test_worker_cli_is_explicit_and_uses_selected_home(self):
        args = core.build_parser().parse_args(['--home', str(self.store.home), 'telegram-worker'])
        self.assertEqual('telegram-worker', args.cmd)
        self.assertTrue(callable(args.func))

    def test_nuitka_launchers_do_not_append_a_missing_python_script(self):
        setup = self.actions()
        setup.verify_token(TOKEN)
        setup.begin_pairing()
        spawn = Mock()
        with patch.object(core, '__compiled__', object(), create=True), \
                patch.object(sys, 'frozen', False, create=True), \
                patch.object(sys, 'executable', 'C:/Runtime/python.exe'), \
                patch.object(sys, 'argv', ['C:/Runtime/TraoDoi-GUI.exe']):
            ui.ensure_worker(core, self.store, spawn=spawn, now=100)
            view = core.project_view_command(self.project)
        launcher = str(Path('C:/Runtime/TraoDoi-GUI.exe').resolve())
        self.assertEqual(launcher, view[0])
        self.assertEqual(launcher, spawn.call_args.args[0][0])
        self.assertEqual('--home', view[1])
        self.assertEqual('--home', spawn.call_args.args[0][1])
        self.assertFalse(any(str(item).endswith('.py') for item in spawn.call_args.args[0]))

    def test_source_installer_bundle_can_start_optional_worker_without_token(self):
        import install
        app = Path(self.temp.name) / 'installed-source'
        app.mkdir()
        for name in install.RUNTIME_FILES:
            (app / name).parent.mkdir(parents=True, exist_ok=True)  # vendor/tkdnd/...
            shutil.copy2(Path(core.__file__).parent / name, app / name)
        result = subprocess.run([sys.executable, '-B', str(app / 'traodoi.py'),
            '--home', str(self.store.home), 'telegram-worker'], cwd=app,
            capture_output=True, text=True, timeout=15)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertFalse(self.store.settings()['enabled'])

    def test_drafts_survive_switch_away_and_back_without_cross_thread_send(self):
        self.assertTrue(hasattr(ui, 'DraftBook'), 'Chưa giữ bản nháp theo việc')
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        chat, decision = tk.Text(root), tk.Text(root)
        plan, doer = tk.StringVar(root, 'Claude'), tk.StringVar(root, 'Codex')
        book = ui.DraftBook(chat, decision, plan, doer, 'first')
        chat.insert('1.0', 'Chưa gửi của A')
        decision.insert('1.0', 'SPEC đang viết')
        book.switch('second')
        self.assertEqual('', chat.get('1.0', 'end-1c'))
        self.assertEqual('', decision.get('1.0', 'end-1c'))
        chat.insert('1.0', 'Chưa gửi của B')
        book.switch('first')
        self.assertEqual('Chưa gửi của A', chat.get('1.0', 'end-1c'))
        self.assertEqual('SPEC đang viết', decision.get('1.0', 'end-1c'))
        self.assertEqual('Claude', plan.get())
        book.switch('second')
        self.assertEqual('Chưa gửi của B', chat.get('1.0', 'end-1c'))

    def test_settings_dialog_masks_token_and_requires_confirming_exact_pending_account(self):
        self.assertTrue(hasattr(ui, 'TelegramSettings'), 'Chưa có cửa sổ cấu hình')
        setup = self.actions()
        setup.verify_token(TOKEN)
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        dialog = ui.TelegramSettings(root, core, self.store, self.project, restart=lambda: None)
        dialog.window.withdraw()
        self.assertEqual('*', dialog.token_entry.cget('show'))
        self.assertEqual('', dialog.token.get())
        dialog.start_pairing()
        code = dialog.code.get().split()[-1]
        self.assertTrue(self.store.offer_pairing(code, 9, 9))
        dialog.refresh()
        self.assertIn('9', dialog.pending_text.get())
        self.assertFalse(self.store.settings()['enabled'])
        dialog.confirm_pending()
        self.assertTrue(self.store.settings()['enabled'])
        self.assertEqual(9, self.store.settings()['owner_user_id'])
        dialog.close()


if __name__ == '__main__':
    unittest.main()
