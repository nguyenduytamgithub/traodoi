"""Real Tk widgets and disposable storage; no real clipboard writes or network."""
import base64
import importlib
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch


PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z/l8AAAAASUVORK5CYII=')


class AttachmentControlsTests(unittest.TestCase):
    def setUp(self):
        try:
            module = importlib.import_module('traodoi_attachment_ui')
        except ModuleNotFoundError as exc:
            self.fail(f'AttachmentControls implementation is missing: {exc}')
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.temp = tempfile.TemporaryDirectory(prefix='traodoi-attachment-ui-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.text = tk.Text(self.root)
        self.errors = []
        self.controls = module.AttachmentControls(
            self.root, self.text, self.home, on_error=self.errors.append)

    def source(self, name, data=b'example'):
        path = Path(self.temp.name) / name
        path.write_bytes(data)
        return path

    def dropdown(self, controls=None):
        controls = controls or self.controls
        return next(widget for widget in controls.frame.winfo_children()
                    if isinstance(widget, ttk.Combobox))

    def test_file_batch_is_visible_in_single_compact_row(self):
        self.controls.add_files([self.source('ghi-chu.txt'), self.source('photo.png')])
        combo = self.dropdown()
        self.assertEqual(str(combo.cget('state')), 'readonly')
        self.assertEqual(len(combo.cget('values')), 2)
        self.assertIn('ghi-chu.txt', combo.cget('values')[0])
        self.assertIn('photo.png', combo.cget('values')[1])
        self.assertIn('2', combo.get())
        self.controls.frame.pack(fill='x')
        self.root.update_idletasks()
        self.assertLessEqual(self.controls.frame.winfo_reqheight(), 40)
        self.assertFalse(self.errors)

    def test_remove_selected_does_not_delete_saved_copy(self):
        from traodoi_attachments import resolve_attachment
        self.controls.add_files([self.source('one.txt'), self.source('two.txt')])
        saved = self.controls.records()
        self.dropdown().current(0)
        self.controls.remove_selected()
        self.assertEqual([r['name'] for r in self.controls.records()], ['two.txt'])
        self.assertIn('two.txt', self.dropdown().get())
        self.assertEqual(resolve_attachment(self.home, saved[0]).read_bytes(), b'example')

    def test_restore_and_records_are_isolated_and_do_not_read_storage(self):
        from traodoi_attachments import resolve_attachment
        self.controls.add_files([self.source('draft.txt')])
        saved = self.controls.records()
        resolve_attachment(self.home, saved[0]).unlink()
        self.controls.clear()
        self.controls.restore(saved)
        saved[0]['name'] = 'outside mutation.txt'
        returned = self.controls.records()
        returned[0]['name'] = 'second outside mutation.txt'
        self.assertEqual(self.controls.records()[0]['name'], 'draft.txt')
        self.assertIn('draft.txt', self.dropdown().get())
        self.assertFalse(self.errors)

    def test_disabled_controls_cannot_import_or_remove_files(self):
        self.controls.add_files([self.source('first.txt')])
        before = self.controls.records()
        self.controls.set_enabled(False)
        self.controls.add_files([self.source('second.txt')])
        self.controls.remove_selected()
        self.assertEqual(self.controls.records(), before)
        for widget in self.controls.frame.winfo_children():
            self.assertEqual(str(widget.cget('state')), 'disabled')
        self.controls.set_enabled(True)
        self.controls.add_files([self.source('third.txt')])
        self.assertEqual(len(self.controls.records()), 2)
        self.assertEqual(str(self.dropdown().cget('state')), 'readonly')

    def test_error_keeps_existing_batch_and_reports_reason(self):
        self.controls.add_files([self.source('first.txt')])
        before = self.controls.records()
        self.controls.add_files([Path(self.temp.name) / 'missing.txt'])
        self.assertEqual(self.controls.records(), before)
        self.assertTrue(self.errors)
        self.assertIn('first.txt', self.dropdown().get())

    def test_merged_batch_limit_does_not_partially_update_ui(self):
        self.controls.add_files([self.source(f'{i}.txt') for i in range(9)])
        before = self.controls.records()
        self.controls.add_files([self.source('a.txt'), self.source('b.txt')])
        self.assertEqual(self.controls.records(), before)
        self.assertEqual(len(self.dropdown().cget('values')), 9)
        self.assertTrue(self.errors)

    def test_two_composers_keep_separate_attachment_drafts(self):
        from traodoi_attachment_ui import AttachmentControls
        decision_text = tk.Text(self.root)
        decision = AttachmentControls(
            self.root, decision_text, self.home, on_error=self.errors.append)
        self.controls.add_files([self.source('chat.txt')])
        decision.add_files([self.source('decision.txt')])
        self.controls.clear()
        self.assertEqual(self.controls.records(), [])
        self.assertEqual(self.dropdown().cget('values'), '')
        self.assertEqual([r['name'] for r in decision.records()], ['decision.txt'])

    def test_image_paste_saves_png_and_blocks_default_text_paste(self):
        from traodoi_attachments import resolve_attachment
        self.text.insert('1.0', 'giữ nguyên chữ')
        with patch('traodoi_clipboard.clipboard_payload', return_value=('image', PNG)):
            result = self.controls.paste_button.invoke()
        self.assertEqual(result, 'break')
        self.assertEqual(self.text.get('1.0', 'end-1c'), 'giữ nguyên chữ')
        record, = self.controls.records()
        self.assertTrue(record['name'].endswith('.png'))
        self.assertEqual(record['media_type'], 'image/png')
        self.assertEqual(resolve_attachment(self.home, record).read_bytes(), PNG)

    def test_plain_text_paste_returns_none_for_tk_default(self):
        with patch('traodoi_clipboard.clipboard_payload', return_value=None):
            self.assertIsNone(self.controls.paste())
        self.assertEqual(self.controls.records(), [])
        self.assertFalse(self.home.exists())

    def test_files_paste_keeps_readable_copy_after_source_deleted(self):
        from traodoi_attachments import resolve_attachment
        source = self.source('tệp.txt', b'saved bytes')
        with patch('traodoi_clipboard.clipboard_payload', return_value=('files', [str(source)])):
            self.assertEqual(self.controls.paste(), 'break')
        source.unlink()
        record, = self.controls.records()
        self.assertEqual(resolve_attachment(self.home, record).read_bytes(), b'saved bytes')

    def test_clipboard_error_blocks_default_and_keeps_pending_draft(self):
        from traodoi_clipboard import ClipboardError
        self.controls.add_files([self.source('first.txt')])
        before = self.controls.records()
        with patch('traodoi_clipboard.clipboard_payload', side_effect=ClipboardError('Clipboard busy')):
            self.assertEqual(self.controls.paste(), 'break')
        self.assertEqual(self.controls.records(), before)
        self.assertEqual(self.errors, ['Clipboard busy'])

    def test_image_paste_limit_error_preserves_full_existing_batch(self):
        self.controls.add_files([self.source(f'{i}.txt') for i in range(10)])
        before = self.controls.records()
        with patch('traodoi_clipboard.clipboard_payload', return_value=('image', PNG)):
            self.assertEqual(self.controls.paste(), 'break')
        self.assertEqual(self.controls.records(), before)
        self.assertEqual(len(self.dropdown().cget('values')), 10)
        self.assertTrue(self.errors)

    def test_disabled_paste_does_not_access_platform_clipboard(self):
        self.controls.set_enabled(False)
        def forbidden_read(*args, **kwargs):
            raise AssertionError('Disabled controls read the platform clipboard')
        with patch('traodoi_clipboard.clipboard_payload', side_effect=forbidden_read):
            self.assertEqual(self.controls.paste(), 'break')
        self.assertEqual(self.controls.records(), [])
        self.assertFalse(self.home.exists())

    def test_virtual_paste_imports_image_once_and_prevents_class_paste(self):
        self.text.insert('1.0', 'draft')
        self.assertTrue(self.text.bind('<<Paste>>'))
        # Tk maps the platform paste key to <<Paste>>: Command+V on macOS.
        physical = '<Mod1-Key-v>' if sys.platform == 'darwin' else '<Control-Key-v>'
        self.assertIn(physical, self.text.event_info('<<Paste>>'))
        # A single virtual binding handles physical Ctrl+V and context-menu paste.
        self.assertFalse(self.text.bind('<Control-v>'))
        with patch('traodoi_clipboard.clipboard_payload', return_value=('image', PNG)):
            self.text.event_generate('<<Paste>>')
        self.assertEqual(len(self.controls.records()), 1)
        self.assertEqual(self.text.get('1.0', 'end-1c'), 'draft')

    def test_file_dialog_adds_real_copies_and_cancel_preserves_draft(self):
        source = self.source('chosen.txt')
        with patch('traodoi_attachment_ui.filedialog.askopenfilenames', return_value=(str(source),)):
            self.controls.choose_button.invoke()
        self.assertEqual([r['name'] for r in self.controls.records()], ['chosen.txt'])
        with patch('traodoi_attachment_ui.filedialog.askopenfilenames', return_value=()):
            self.controls.choose_button.invoke()
        self.assertEqual(len(self.controls.records()), 1)


if __name__ == '__main__':
    unittest.main()
