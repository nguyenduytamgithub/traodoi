"""Trial UI consumes snapshots only; it cannot start or reset the meter."""
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import traodoi_version_ui as ui
from traodoi_version import DISPLAY_VERSION
from traodoi_brand import CONTACT_URL


def snapshot(mode='active', remaining_ms=172800000, error_code=None):
    return SimpleNamespace(mode=mode, edition='demo:0.0.4',
                           used_ms=172800000-remaining_ms,
                           remaining_ms=remaining_ms, device_code='abcdef012345',
                           has_gui=True, error_code=error_code)


class BannerTextTests(unittest.TestCase):
    def test_time_rounding_warning_and_expired_are_distinct(self):
        cases = [(172800000, '48 giờ 0 phút', '#157a3a'),
                 (116100000, '32 giờ 15 phút', '#157a3a'),
                 (7200000, '2 giờ 0 phút', '#157a3a'),
                 (7199000, '2 giờ 0 phút', '#8a5a00'),
                 (1, 'dưới 1 phút', '#8a5a00')]
        for remaining, text, color in cases:
            with self.subTest(remaining=remaining):
                actual, actual_color = ui.trial_banner_text(snapshot(remaining_ms=remaining))
                self.assertIn(text, actual)
                self.assertIn(DISPLAY_VERSION, actual)
                self.assertEqual(color, actual_color)
        text, color = ui.trial_banner_text(snapshot('expired', 0))
        self.assertIn('Đã hết thời gian', text)
        self.assertEqual('#b00020', color)
        text, _ = ui.trial_banner_text(snapshot('unavailable', error_code='registry_read'))
        self.assertIn('Không đọc hoặc lưu', text)
        self.assertNotIn('Đã hết', text)

    def test_support_copy_contains_only_intended_fields(self):
        info = {'build_id': 'testbuild', 'runtime_path': 'SECRET_PATH', 'username': 'SECRET_USER'}
        with patch.object(ui, 'release_info', return_value=info):
            text = ui.trial_support_text(snapshot('unavailable', error_code='registry_read'))
        for value in ('demo:0.0.4', 'testbuild', 'abcdef012345', 'registry_read'):
            self.assertIn(value, text)
        self.assertNotIn('SECRET_', text)


@unittest.skipUnless(sys.platform == 'win32', 'Native Tk with synthetic status only')
class NativeBannerTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.root = tk.Tk()
        self.root.geometry('900x600')
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)

    def tearDown(self):
        self.root.destroy()

    def test_header_updates_in_place_without_timer_or_popup(self):
        from test_community_brand import descendants
        before = self.root.tk.call('after', 'info')
        actions = ui.add_version_header(self.root, trial_status_provider=snapshot)
        for status in (snapshot(), snapshot('expired', 0), snapshot('unavailable')):
            actions.update_trial_banner(status)
            self.root.update()
            labels = [w for w in descendants(self.root) if 'text' in w.keys()]
            texts = [str(w.cget('text')) for w in labels]
            self.assertIn(ui.trial_banner_text(status)[0], texts)
            self.assertFalse(any(w.winfo_class() == 'Toplevel' for w in descendants(self.root)))
            for widget in labels:
                if widget.winfo_ismapped():
                    self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                                         self.root.winfo_rootx()+900)
        self.assertEqual(before, self.root.tk.call('after', 'info'))
        self.assertFalse(self.errors)

    def test_expired_dialog_contact_copy_and_history_are_nonmodal(self):
        from test_community_brand import descendants
        with patch('webbrowser.open', return_value=True) as browser:
            dialog = ui.show_trial_expired(self.root, snapshot('expired', 0))
            self.root.update()
            self.assertIsNone(self.root.grab_current())
            browser.assert_not_called()
            buttons = {str(w.cget('text')):w for w in descendants(dialog)
                       if 'text' in w.keys() and hasattr(w, 'invoke')}
            self.assertEqual({'Liên hệ NDT', 'Sao chép mã hỗ trợ', 'Xem lịch sử'}, set(buttons))
            buttons['Liên hệ NDT'].invoke()
            browser.assert_called_once_with(CONTACT_URL)
            with patch.object(ui, 'copy_support_info') as copy:
                buttons['Sao chép mã hỗ trợ'].invoke()
                self.assertIn('abcdef012345', copy.call_args.args[1])
            buttons['Xem lịch sử'].invoke()
            self.assertFalse(dialog.winfo_exists())
        self.assertTrue(self.root.winfo_exists())
        self.assertFalse(self.errors)

    def test_browser_failure_keeps_visible_contact_details(self):
        from test_community_brand import descendants
        dialog = ui.show_trial_expired(self.root, snapshot('expired', 0))
        button = next(w for w in descendants(dialog)
                      if 'text' in w.keys() and str(w.cget('text')) == 'Liên hệ NDT')
        with patch('webbrowser.open', side_effect=OSError('offline')):
            button.invoke()
        self.root.update()
        labels = [str(w.cget('text')) for w in descendants(dialog) if 'text' in w.keys()]
        self.assertTrue(any('Facebook:' in text for text in labels))
        self.assertFalse(self.errors)


if __name__ == '__main__':
    unittest.main()
