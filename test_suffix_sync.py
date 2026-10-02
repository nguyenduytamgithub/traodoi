"""Settings changed on one surface cannot silently overwrite the other draft."""
import tempfile
import unittest
from pathlib import Path
import tkinter as tk
from tkinter import ttk

import traodoi_suffixes as suffix
from test_suffix_ui import children


class SuffixSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def test_stale_remote_editor_cannot_overwrite_saved_gui_text(self):
        self.assertTrue(hasattr(suffix, 'setting_revision'), 'Chưa có kiểm xung đột hậu tố')
        original = {'enabled': True, 'text': 'Cũ'}
        suffix.save_setting(self.home, 'decision', original)
        revision = suffix.setting_revision(original)
        suffix.save_setting(self.home, 'decision', {'enabled': True, 'text': 'Đã sửa trên app'})
        with self.assertRaises(ValueError):
            suffix.save_setting(self.home, 'decision', {'enabled': False, 'text': 'Bản Telegram cũ'},
                                expected=revision, default='')
        self.assertEqual('Đã sửa trên app', suffix.load_setting(self.home, 'decision', '')['text'])

    def test_gui_refresh_loads_remote_toggle_and_text(self):
        self.assertTrue(hasattr(suffix.SuffixControls, 'refresh'), 'GUI chưa đọc thay đổi từ xa')
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        control = suffix.SuffixControls(root, self.home, 'discussion', 'Mẫu')
        suffix.save_setting(self.home, 'discussion', {'enabled': False, 'text': 'Sửa từ điện thoại'})
        control.refresh()
        self.assertFalse(control.enabled.get())
        self.assertEqual('Sửa từ điện thoại', control.text)

    def test_open_gui_draft_survives_remote_edit_and_save_is_rejected(self):
        self.assertTrue(hasattr(suffix.SuffixControls, 'refresh'), 'GUI chưa có kiểm sửa đồng thời')
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        control = suffix.SuffixControls(root, self.home, 'decision', 'Mẫu')
        dialog = control.edit()
        dialog.withdraw()
        editor = next(w for w in children(dialog) if isinstance(w, tk.Text))
        editor.delete('1.0', 'end')
        editor.insert('1.0', 'Bản nháp đang gõ')
        suffix.save_setting(self.home, 'decision', {'enabled': True, 'text': 'Đã lưu từ xa'})
        control.refresh()
        next(w for w in children(dialog) if isinstance(w, ttk.Button) and w.cget('text') == 'Lưu').invoke()
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual('Bản nháp đang gõ', editor.get('1.0', 'end-1c'))
        self.assertEqual('Đã lưu từ xa', suffix.load_setting(self.home, 'decision', '')['text'])


if __name__ == '__main__':
    unittest.main()
