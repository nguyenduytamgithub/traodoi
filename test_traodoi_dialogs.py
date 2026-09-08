"""Native withdrawn-Tk checks; callbacks and selected files are test fixtures."""
import importlib
import importlib.util
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import Mock, patch


DEVICE = 'a' * 64


class DialogTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_dialogs'), 'E dialogs are missing')
        self.dialogs = importlib.import_module('traodoi_dialogs')
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.status = dict(device_id=DEVICE, used_ms=3_600_000, trial_expired=False,
                           activation_expires=None, activation_active=False, error=None)
        self.provider = Mock(side_effect=lambda: dict(self.status))
        self.activate = Mock()

    def about(self):
        with patch.object(tk.Misc, 'mainloop', side_effect=AssertionError('second mainloop')):
            result = self.dialogs.show_about(self.root, version='fixture',
                status_provider=self.provider, activate_key=self.activate)
        result.withdraw()
        self.root.update_idletasks()
        return result

    def widget(self, parent, name):
        if parent.winfo_name() == name:
            return parent
        for child in parent.winfo_children():
            found = self.widget(child, name)
            if found is not None:
                return found
        return None

    def text(self, dialog, name):
        widget = self.widget(dialog, name)
        if isinstance(widget, tk.Text):
            return widget.get('1.0', 'end-1c')
        return str(widget.cget('text'))

    def test_help_is_scrollable_readonly_and_closing_preserves_parent(self):
        with patch.object(tk.Misc, 'mainloop', side_effect=AssertionError('second mainloop')):
            dialog = self.dialogs.show_help(self.root)
        dialog.withdraw()
        body = self.widget(dialog, 'help_text')
        self.assertEqual('disabled', str(body.cget('state')))
        self.assertEqual('word', body.cget('wrap'))
        self.assertTrue(body.cget('yscrollcommand'))
        self.assertGreater(len(body.get('1.0', 'end')), 1000)
        self.widget(dialog, 'close').invoke()
        self.assertTrue(self.root.winfo_exists())
        self.assertFalse(dialog.winfo_exists())

    def test_about_reads_status_without_activation_and_window_close_keeps_parent(self):
        dialog = self.about()
        self.provider.assert_called_once_with()
        self.activate.assert_not_called()
        self.assertIn('47', self.text(dialog, 'usage'))
        dialog.tk.call(dialog.protocol('WM_DELETE_WINDOW'))
        self.assertTrue(self.root.winfo_exists())

    def test_unknown_or_malformed_usage_is_not_replaced_by_fresh_trial(self):
        for used in (None, True, -1, 172800001, '0'):
            with self.subTest(used=used):
                self.status['used_ms'] = used
                dialog = self.about()
                self.assertIn('Chưa xác minh', self.text(dialog, 'usage'))
                self.assertNotIn('48', self.text(dialog, 'usage'))
                dialog.destroy()

    def test_provider_failure_has_safe_feedback_and_does_not_disable_key_entry(self):
        self.provider.side_effect = OSError('raw_internal_storage_code')
        dialog = self.about()
        self.assertNotIn('raw_internal_storage_code', self.text(dialog, 'license_status'))
        self.assertTrue(self.text(dialog, 'license_status'))
        self.assertEqual('disabled', str(self.widget(dialog, 'copy_device').cget('state')))
        self.assertEqual('normal', str(self.widget(dialog, 'activate').cget('state')))

    def test_verified_active_key_is_explicit_even_after_trial_expires(self):
        self.status.update(used_ms=172800000, trial_expired=True, activation_active=True,
                           activation_expires='2027-09-08')
        dialog = self.about()
        message = self.text(dialog, 'license_status')
        self.assertIn('Đã kích hoạt', message)
        self.assertNotIn('dùng thử đã hết', message)
        self.assertIn('2027-09-08', message)

    def test_stored_expiry_does_not_hide_expired_trial_when_key_is_inactive(self):
        self.status.update(used_ms=172800000, trial_expired=True, activation_active=False,
                           activation_expires='2025-09-08')
        dialog = self.about()
        message = self.text(dialog, 'license_status')
        self.assertIn('liên hệ', message)
        self.assertNotIn('Đã kích hoạt', message)
        self.assertIn('2025-09-08', message)

    def test_unknown_activation_stays_unknown_even_when_an_expiry_is_stored(self):
        for active in (None, 1, 'true'):
            with self.subTest(active=active):
                self.status.update(activation_active=active, activation_expires='2027-09-08')
                dialog = self.about()
                self.assertIn('Chưa xác minh', self.text(dialog, 'license_status'))
                self.assertNotIn('Đã kích hoạt', self.text(dialog, 'license_status'))
                dialog.destroy()

    def test_inactive_key_keeps_known_trial_usage_available(self):
        self.status.update(activation_active=False, activation_expires='2025-09-08')
        dialog = self.about()
        self.assertIn('47', self.text(dialog, 'usage'))
        self.assertNotIn('Đã kích hoạt', self.text(dialog, 'license_status'))

    def test_heading_wraps_to_resized_content_width(self):
        dialog = self.about()
        heading = self.widget(dialog, 'heading')
        self.assertIsNotNone(heading)
        heading.master.event_generate('<Configure>', width=490, height=620)
        self.assertGreater(int(heading.cget('wraplength')), 0)
        self.assertLessEqual(int(heading.cget('wraplength')), 490)

    def test_only_valid_provided_device_can_be_copied(self):
        dialog = self.about()
        with patch.object(dialog, 'clipboard_clear') as clear, patch.object(dialog, 'clipboard_append') as append:
            self.widget(dialog, 'copy_device').invoke()
            clear.assert_called_once_with()
            append.assert_called_once_with(DEVICE)
        self.status['device_id'] = '../invalid'
        self.widget(dialog, 'refresh').invoke()
        with patch.object(dialog, 'clipboard_clear') as clear:
            self.widget(dialog, 'copy_device').invoke()
            clear.assert_not_called()

    def test_paste_activation_is_explicit_passes_utf8_once_and_refreshes(self):
        dialog = self.about()
        body = '{"fixture": "cấp phép"}'
        self.widget(dialog, 'key_text').insert('1.0', body)
        self.activate.assert_not_called()
        self.widget(dialog, 'activate').invoke()
        self.activate.assert_called_once_with(body.encode('utf-8'))
        self.assertEqual(2, self.provider.call_count)
        self.assertTrue(self.text(dialog, 'feedback'))

    def test_activation_failure_is_shown_without_raw_code_and_can_be_retried_explicitly(self):
        self.activate.side_effect = ValueError('invalid_signature_internal')
        dialog = self.about()
        self.widget(dialog, 'key_text').insert('1.0', '{}')
        self.widget(dialog, 'activate').invoke()
        self.assertEqual(1, self.activate.call_count)
        self.assertNotIn('invalid_signature_internal', self.text(dialog, 'feedback'))
        self.assertIn('Không', self.text(dialog, 'feedback'))
        self.assertEqual('normal', str(self.widget(dialog, 'activate').cget('state')))
        self.assertTrue(self.root.winfo_exists())

    def test_empty_and_oversize_paste_never_reach_callback(self):
        dialog = self.about()
        body = self.widget(dialog, 'key_text')
        for value in ('', ' \n ', 'a' * 16385, 'é' * 8193):
            with self.subTest(length=len(value)):
                body.delete('1.0', 'end')
                body.insert('1.0', value)
                self.widget(dialog, 'activate').invoke()
                self.activate.assert_not_called()

    def test_exact_16_kib_payload_is_delivered_without_tk_synthetic_newline(self):
        dialog = self.about()
        payload = 'a' * 16384
        self.widget(dialog, 'key_text').insert('1.0', payload)
        self.widget(dialog, 'activate').invoke()
        self.activate.assert_called_once_with(payload.encode())

    def test_selected_utf8_file_only_loads_until_explicit_activation(self):
        dialog = self.about()
        with tempfile.TemporaryDirectory(prefix='traodoi-dialog-test-') as directory:
            path = Path(directory) / 'public-key.json'
            payload = b'{"fixture":true}'
            path.write_bytes(payload)
            with patch.object(self.dialogs.filedialog, 'askopenfilename', return_value=str(path)):
                self.widget(dialog, 'load_file').invoke()
            self.activate.assert_not_called()
            self.assertEqual(payload.decode(), self.text(dialog, 'key_text'))
            self.widget(dialog, 'activate').invoke()
            self.activate.assert_called_once_with(payload)

    def test_file_size_utf8_and_read_failures_preserve_paste_without_activation(self):
        dialog = self.about()
        self.widget(dialog, 'key_text').insert('1.0', 'preserve')
        with tempfile.TemporaryDirectory(prefix='traodoi-dialog-test-') as directory:
            path = Path(directory) / 'public-key.json'
            for payload in (b'x' * 16385, b'\xff', b''):
                with self.subTest(payload_length=len(payload)):
                    path.write_bytes(payload)
                    with patch.object(self.dialogs.filedialog, 'askopenfilename', return_value=str(path)):
                        self.widget(dialog, 'load_file').invoke()
                    self.assertEqual('preserve', self.text(dialog, 'key_text'))
            path.unlink()
            with patch.object(self.dialogs.filedialog, 'askopenfilename', return_value=str(path)):
                self.widget(dialog, 'load_file').invoke()
        self.activate.assert_not_called()
        self.assertEqual('preserve', self.text(dialog, 'key_text'))

    def test_contact_never_opens_automatically_and_opens_only_configured_url(self):
        with patch.object(self.dialogs.webbrowser, 'open', return_value=True) as open_url:
            dialog = self.about()
            open_url.assert_not_called()
            self.widget(dialog, 'contact').invoke()
            open_url.assert_called_once_with(self.dialogs.CONTACT_URL)


if __name__ == '__main__':
    unittest.main()
