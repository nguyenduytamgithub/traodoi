import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


class Scheduler:
    def __init__(self):
        self.callbacks = {}
        self.sequence = 0
        self.bindings = {}

    def after(self, milliseconds, callback):
        self.sequence += 1
        self.callbacks[self.sequence] = (milliseconds, callback)
        return self.sequence

    def after_cancel(self, token):
        self.callbacks.pop(token, None)

    def bind(self, name, callback, add=None):
        self.bindings[name] = callback

    def tick(self):
        token = next(iter(self.callbacks))
        delay, callback = self.callbacks.pop(token)
        assert delay == 5000
        callback()


class GuiLicenseTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_gui_license'))
        from traodoi_gui_license import GuiLicenseSession
        self.Session = GuiLicenseSession
        self.root = Scheduler()
        self.runtime = Mock()
        self.value = dict(device_id='a' * 64, used_ms=1000, trial_expired=False,
                          activation_expires=None, activation_active=False, error=None)
        self.runtime.status.side_effect = lambda: dict(self.value)
        self.changed = Mock()

    def session(self, provider=None):
        return self.Session(self.root, provider or (lambda: self.runtime), self.changed)

    def test_open_immediately_and_checkpoint_every_five_seconds_without_second_lease(self):
        session = self.session()
        self.runtime.open.assert_called_once()
        self.assertTrue(session.active)
        self.root.tick()
        self.root.tick()
        self.assertEqual(3, self.runtime.status.call_count)
        self.runtime.open.assert_called_once()
        self.assertEqual(1, len(self.root.callbacks))

    def test_expiry_and_activation_change_ui_availability(self):
        session = self.session()
        self.value['trial_expired'] = True
        self.root.tick()
        self.assertFalse(session.active)
        self.value['activation_active'] = True
        session.refresh_status()
        self.assertTrue(session.active)
        self.assertEqual(1, len(self.root.callbacks))

    def test_open_failure_keeps_ui_unknown_and_retries_only_on_next_checkpoint(self):
        self.runtime.open.side_effect = [OSError('private detail'), None]
        session = self.session()
        self.assertFalse(session.active)
        self.assertIsNone(session.state['used_ms'])
        self.runtime.status.assert_not_called()
        self.root.tick()
        self.assertTrue(session.active)
        self.assertEqual(2, self.runtime.open.call_count)

    def test_factory_failure_does_not_break_history_window_and_later_recovers(self):
        provider = Mock(side_effect=[OSError('unavailable'), self.runtime])
        session = self.session(provider)
        self.assertFalse(session.active)
        self.root.tick()
        self.assertTrue(session.active)

    def test_status_failure_never_creates_another_lease_and_does_not_claim_fresh_trial(self):
        session = self.session()
        self.runtime.status.side_effect = OSError('private details')
        self.root.tick()
        self.assertFalse(session.active)
        self.assertIsNone(session.state['used_ms'])
        self.runtime.open.assert_called_once()
        self.assertNotIn('private', session.message)

    def test_only_root_destroy_closes_and_cancels_timer_once(self):
        session = self.session()
        self.root.bindings['<Destroy>'](SimpleNamespace(widget=object()))
        self.runtime.close.assert_not_called()
        self.root.bindings['<Destroy>'](SimpleNamespace(widget=self.root))
        session.close()
        self.runtime.close.assert_called_once()
        self.assertEqual({}, self.root.callbacks)
        self.assertFalse(session.active)

    def test_shutdown_checkpoint_failure_still_allows_window_to_close(self):
        session = self.session()
        self.runtime.close.side_effect = OSError('disk gone')
        session.close()
        self.assertEqual({}, self.root.callbacks)
        self.runtime.close.assert_called_once()

    def test_activation_uses_same_context_and_refreshes_without_timer_duplication(self):
        session = self.session()
        session.activate_key(b'public signed key')
        self.runtime.activate_key.assert_called_once_with(b'public signed key')
        self.assertEqual(1, len(self.root.callbacks))
        self.assertEqual(2, self.runtime.status.call_count)

    def test_history_render_failure_does_not_report_a_saved_activation_as_failed(self):
        session = self.session()
        self.changed.side_effect = OSError('history unavailable')
        session.activate_key(b'public signed key')
        self.runtime.activate_key.assert_called_once()
        self.root.tick()
        self.assertEqual(1, len(self.root.callbacks))

    def test_malformed_status_is_unavailable(self):
        for field, value in (('trial_expired', 1), ('activation_active', 'yes'),
                             ('used_ms', True), ('used_ms', None), ('error', 'pending')):
            with self.subTest(field=field):
                self.value = dict(device_id='a' * 64, used_ms=1000, trial_expired=False,
                                  activation_expires=None, activation_active=False, error=None)
                self.value[field] = value
                session = self.session()
                self.assertFalse(session.active)
                session.close()


class NativeViewLicenseTests(unittest.TestCase):
    def test_expired_view_keeps_history_help_activation_close_but_blocks_new_work(self):
        import argparse
        from contextlib import redirect_stdout
        import io
        from pathlib import Path
        import tempfile
        import tkinter as tk
        from unittest.mock import patch
        import traodoi
        from test_access_support import inject_test_access
        from traodoi_brand import DISPLAY_NAME

        with tempfile.TemporaryDirectory(prefix='traodoi-view-license-') as directory:
            previous_bus = traodoi.BUS
            traodoi._set_bus(directory)
            self.addCleanup(traodoi._set_bus, previous_bus)
            inject_test_access(self)
            project = Path(directory) / 'project'
            project.mkdir()
            with redirect_stdout(io.StringIO()):
                traodoi.cmd_new(argparse.Namespace(title='Fixture history', sender='user',
                    id='fixture', project=str(project), max_rounds=None, decider=None,
                    debate=False, text='preserved history', file=None, from_gui=True))
            runtime = Mock()
            runtime.status.return_value = dict(device_id='a' * 64, used_ms=172800000,
                trial_expired=True, activation_expires=None, activation_active=False, error=None)
            root = tk.Tk()
            root.withdraw()
            failures = []

            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)

            def inspect():
                try:
                    buttons = {str(item.cget('text')): item for item in descendants(root)
                               if isinstance(item, tk.Button)}
                    self.assertIn(DISPLAY_NAME, root.title())
                    for name in ('GỬI', 'THẢO LUẬN', 'Việc mới', 'CHỐT',
                                 'CHO HAI ĐỨA TRAO ĐỔI', 'CHO THÊM 3 LƯỢT', 'MỞ LẠI'):
                        self.assertEqual('disabled', str(buttons[name].cget('state')), name)
                    for name in ('HƯỚNG DẪN', 'GIỚI THIỆU / KÍCH HOẠT', 'ĐÓNG VIỆC'):
                        self.assertEqual('normal', str(buttons[name].cget('state')), name)
                    self.assertTrue(any('preserved history' in item.get('1.0', 'end')
                                        for item in descendants(root) if isinstance(item, tk.Text)))
                    before = Path(traodoi._thread_path('fixture')).read_bytes()
                    buttons['Việc mới'].invoke()
                    buttons['GỬI'].invoke()
                    self.assertEqual(before, Path(traodoi._thread_path('fixture')).read_bytes())
                except BaseException as error:
                    failures.append(error)
                finally:
                    root.tk.call(root.protocol('WM_DELETE_WINDOW'))

            root.after(0, inspect)
            with patch.object(tk, 'Tk', return_value=root), \
                    patch('traodoi_runtime.get_runtime', side_effect=AssertionError('production factory forbidden')):
                traodoi.cmd_view(argparse.Namespace(project=str(project), interval=2,
                                                    runtime_context=runtime))
            runtime.open.assert_called_once()
            runtime.close.assert_called_once()
            if failures:
                raise failures[0]


if __name__ == '__main__':
    unittest.main()
