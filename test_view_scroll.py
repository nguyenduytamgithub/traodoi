"""GĐ2: reading position in the real project window (Tk)."""
import argparse
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import traodoi


class ViewScrollTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        previous_bus = traodoi.BUS
        self.addCleanup(traodoi._set_bus, previous_bus)
        traodoi._set_bus(self.home)
        self.project = self.home / 'du-an'
        self.project.mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            traodoi.cmd_new(argparse.Namespace(
                title='Đọc dài', sender='user', id='long-read', max_rounds=None, decider=None,
                debate=False, text='Bắt đầu', file=None, project=str(self.project), from_gui=True,
                discussion=False, attachments=[]), replacing=[])
        for number in range(1, 40):
            traodoi._append(traodoi._thread_path('long-read'), {
                'kind': 'message', 'from': ('claude', 'codex')[number % 2], 'round': number,
                'agree': False, 'at': f'2026-11-06T01:{number:02d}:00+07:00',
                'text': '\n'.join(f'Đoạn {number}.{line} có dấu tiếng Việt.' for line in range(6))})

    def open_window(self, first_action, delay):
        """Run cmd_view; first_action(root, reading_text) after `delay` ms; return its result."""
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        original_loop = root.mainloop
        result = {}

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        def reading_text():
            return next(w for w in widgets(root) if w.winfo_class() == 'Text'
                        and str(w.cget('state')) == 'disabled' and w.get('1.0', 'end').count('Đoạn') > 100)

        def act():
            try:
                result.update(first_action(root, reading_text()))
            finally:
                for pending in root.tk.splitlist(root.tk.call('after', 'info')):
                    root.after_cancel(pending)
                root.tk.call(root.protocol('WM_DELETE_WINDOW'))

        root.mainloop = lambda: (root.after(delay, act), original_loop())
        with patch('tkinter.Tk', return_value=root), \
                patch('traodoi_view_ui.system_prefers_dark', return_value=False):
            traodoi.cmd_view(argparse.Namespace(interval=1, project=str(self.project)))
        return result

    def test_window_opens_at_the_latest_message_after_layout_settles(self):
        result = self.open_window(lambda root, text: {'bottom': text.yview()[1]}, 900)
        self.assertGreaterEqual(result['bottom'], 0.999)

    def test_reader_who_scrolls_up_right_after_opening_is_not_pulled_to_the_end(self):
        # Review GĐ2 (Codex, e64bac9): a delayed "anchor to end" ignored a newer scroll.
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        original_loop = root.mainloop
        seen = {}

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        def reading_text():
            return next(w for w in widgets(root) if w.winfo_class() == 'Text'
                        and str(w.cget('state')) == 'disabled' and w.get('1.0', 'end').count('Đoạn') > 100)

        def scroll_up():
            text = reading_text()
            text.yview_moveto(0.0)
            seen['after_user_scroll'] = text.yview()[0]
            root.after(700, check)

        def check():
            seen['later'] = reading_text().yview()[0]
            for pending in root.tk.splitlist(root.tk.call('after', 'info')):
                root.after_cancel(pending)
            root.tk.call(root.protocol('WM_DELETE_WINDOW'))

        def loop():
            root.after(60, scroll_up)
            original_loop()

        root.mainloop = loop
        with patch('tkinter.Tk', return_value=root), \
                patch('traodoi_view_ui.system_prefers_dark', return_value=False):
            traodoi.cmd_view(argparse.Namespace(interval=1, project=str(self.project)))
        self.assertEqual(0.0, seen['after_user_scroll'])
        self.assertLess(seen['later'], 0.2, 'the reader was pulled back to the end')


if __name__ == '__main__':
    unittest.main()
