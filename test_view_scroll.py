"""GĐ2: reading position in the real project window (Tk)."""
import argparse
import contextlib
import gc
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import traodoi


class ViewScrollTests(unittest.TestCase):
    def setUp(self):
        # Free each test's Tk interpreter here, not by a later garbage collection that can
        # land inside the next window's Tcl call and crash the process (seen on 3.14).
        self.addCleanup(gc.collect)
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

    def open_window(self, first_action, delay, configure_root=None):
        """Run cmd_view; first_action(root, reading_text) after `delay` ms; return its result."""
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        if configure_root is not None:
            configure_root(root)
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

    @unittest.skipUnless(__import__('sys').platform == 'win32', 'Windows work area')
    def test_initial_window_fits_work_area_at_1366_768_125_percent(self):
        # Actual R2 at 1366x768/125% opened 741px high over a 718px
        # work area. Model the same DPI-virtualized desktop/taskbar boundary;
        # physical packaged acceptance remains a separate required check.
        import ctypes
        from ctypes import wintypes

        def work_area(action, param, rectangle, flags):
            self.assertEqual(0x0030, action)  # SPI_GETWORKAREA, read only
            area = ctypes.cast(rectangle, ctypes.POINTER(wintypes.RECT)).contents
            area.left, area.top, area.right, area.bottom = 0, 0, 1092, 574
            return 1

        def scaled_desktop(root):
            root.winfo_screenwidth = lambda: 1092
            root.winfo_screenheight = lambda: 614

        with patch.object(ctypes.windll.user32, 'SystemParametersInfoW', work_area):
            result = self.open_window(lambda root, text: {
                'client_bottom': root.winfo_rooty() + root.winfo_height(),
                'min_height': root.minsize()[1],
            }, 900, configure_root=scaled_desktop)
        self.assertLessEqual(result['client_bottom'], 574, result)
        self.assertLessEqual(result['min_height'] + 31, 574, result)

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
            # A reader can only scroll a reading area that is on screen: wait for that
            # (macOS maps the window later than Windows), then scroll at once.
            text = reading_text()
            if not (text.winfo_viewable() and text.winfo_height() > 100):
                if time.monotonic() - started > 5:
                    seen['error'] = 'reading area never became visible'
                    return check()
                return root.after(10, scroll_up)
            seen['scrolled_after_ms'] = round((time.monotonic() - started) * 1000)
            text.yview_moveto(0.0)
            seen['after_user_scroll'] = text.yview()[0]
            root.after(700, check)

        def check():
            seen['later'] = reading_text().yview()[0]
            for pending in root.tk.splitlist(root.tk.call('after', 'info')):
                root.after_cancel(pending)
            root.tk.call(root.protocol('WM_DELETE_WINDOW'))

        def loop():
            root.after(10, scroll_up)
            original_loop()

        started = time.monotonic()
        root.mainloop = loop
        with patch('tkinter.Tk', return_value=root), \
                patch('traodoi_view_ui.system_prefers_dark', return_value=False):
            traodoi.cmd_view(argparse.Namespace(interval=1, project=str(self.project)))
        self.assertNotIn('error', seen)
        self.assertEqual(0.0, seen['after_user_scroll'])
        self.assertLess(seen['later'], 0.2, 'the reader was pulled back to the end')

    def drive(self, steps):
        """Run cmd_view; each (delay_ms, step(root, reading_text)) runs after the previous."""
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

        def run(index):
            try:
                seen.update(steps[index][1](root, reading_text()) or {})
                if index + 1 < len(steps):
                    root.after(steps[index + 1][0], run, index + 1)
                    return
            except Exception as error:  # surface in the test, never hang the loop
                seen['error'] = repr(error)
            for pending in root.tk.splitlist(root.tk.call('after', 'info')):
                root.after_cancel(pending)
            root.tk.call(root.protocol('WM_DELETE_WINDOW'))

        root.mainloop = lambda: (root.after(steps[0][0], run, 0), original_loop())
        with patch('tkinter.Tk', return_value=root), \
                patch('traodoi_view_ui.system_prefers_dark', return_value=False):
            traodoi.cmd_view(argparse.Namespace(interval=1, project=str(self.project)))
        self.assertNotIn('error', seen)
        return seen

    def test_resize_after_an_unreported_scroll_does_not_pull_the_reader(self):
        # Review GĐ2 (Codex, b13ba17 on macOS): <Configure> arrived after the reader had
        # scrolled up but before yscrollcommand reported it; the queued see("end") still ran.
        def scroll_then_resize(_root, text):
            text.yview_moveto(0.0)            # reported to yscrollcommand only when idle
            text.master.event_generate('<Configure>')
            return {'after_user_scroll': text.yview()[0]}

        seen = self.drive([
            (900, lambda _root, text: {'settled': text.yview()[1]}),
            (0, scroll_then_resize),
            (400, lambda _root, text: {'later': text.yview()[0]}),
        ])
        self.assertGreaterEqual(seen['settled'], 0.999)
        self.assertEqual(0.0, seen['after_user_scroll'])
        self.assertLess(seen['later'], 0.2, 'the reader was pulled back to the end')

    def test_view_pushed_off_the_end_before_the_resize_handler_returns_to_the_end(self):
        # The macOS order: Tk reports "not at the end any more" before the deferred resize
        # handler runs, though the reader did not scroll; the view must return to the end.
        # Tk re-lays out a view that is at the end (resize, pady, font) by keeping the end,
        # or (pady on Tk 9) exactly where see("end") would put it, so that cannot set this
        # up everywhere. Lines inserted below the view do: Tk never follows inserted text.
        def push_off_end(root, text):
            text.configure(state='normal')
            text.insert('conv_footer', ''.join(f'Dòng thêm {line}\n' for line in range(20)))
            text.configure(state='disabled')
            root.update_idletasks()           # yscrollcommand now reports "not at the end"
            pushed = text.yview()[1]
            text.master.event_generate('<Configure>')
            return {'pushed': pushed}

        def look(root, text):
            later = text.yview()
            text.see('end')
            root.update_idletasks()
            return {'later': later, 'see_end': text.yview()}

        seen = self.drive([
            (900, lambda _root, text: {'settled': text.yview()[1]}),
            (0, push_off_end),
            (400, look),
        ])
        self.assertGreaterEqual(seen['settled'], 0.999)
        self.assertLess(seen['pushed'], seen['see_end'][1] - 0.001, 'setup did not move the view off the end')
        for got, end in zip(seen['later'], seen['see_end']):
            self.assertAlmostEqual(got, end, delta=0.001, msg='a reader at the end lost the latest message')

    def test_window_resize_at_the_end_keeps_the_latest_message(self):
        def shrink_window(root, _text):
            root.geometry(f'{root.winfo_width()}x{max(400, root.winfo_height() - 160)}')

        seen = self.drive([
            (900, lambda _root, text: {'settled': text.yview()[1]}),
            (0, shrink_window),
            (500, lambda _root, text: {'later': text.yview()[1]}),
        ])
        self.assertGreaterEqual(seen['settled'], 0.999)
        self.assertGreaterEqual(seen['later'], 0.999)

    def test_reader_who_scrolled_up_stays_put_when_the_window_resizes(self):
        def scroll_up(_root, text):
            text.yview_moveto(0.0)

        def shrink_window(root, _text):
            root.geometry(f'{root.winfo_width()}x{max(400, root.winfo_height() - 160)}')

        seen = self.drive([
            (900, scroll_up),
            (200, shrink_window),
            (500, lambda _root, text: {'later': text.yview()[0]}),
        ])
        self.assertLess(seen['later'], 0.2)


if __name__ == '__main__':
    unittest.main()
