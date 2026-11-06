import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

import traodoi_view_ui as view


class MessageBlocksTests(unittest.TestCase):
    def test_plain_text_is_one_text_block(self):
        self.assertEqual([('text', 'Chào nhé\nDòng hai')], view.split_message_blocks('Chào nhé\nDòng hai'))

    def test_fenced_code_is_its_own_block_without_fence_lines(self):
        text = 'Lệnh:\n```powershell\n& "C:\\a b\\x.exe" --flag\nGet-Item .\n```\nXong.'
        self.assertEqual([
            ('text', 'Lệnh:'),
            ('code', '& "C:\\a b\\x.exe" --flag\nGet-Item .'),
            ('text', 'Xong.'),
        ], view.split_message_blocks(text))

    def test_unclosed_fence_keeps_rest_as_code(self):
        self.assertEqual([('text', 'A'), ('code', 'x = 1\ny = 2')],
                         view.split_message_blocks('A\n```\nx = 1\ny = 2'))

    def test_whitespace_only_text_between_blocks_is_dropped_but_code_kept_verbatim(self):
        text = '```\n  thụt lề  \n\n```\n\n```text\nSPEC: tiếng Việt có dấu\n```'
        self.assertEqual([('code', '  thụt lề  \n'), ('code', 'SPEC: tiếng Việt có dấu')],
                         view.split_message_blocks(text))


class FoldTests(unittest.TestCase):
    def test_short_message_is_not_folded(self):
        self.assertIsNone(view.fold_point('\n'.join(['x'] * view.FOLD_OVER)))

    def test_long_message_folds_after_kept_lines(self):
        text = '\n'.join(f'dòng {i}' for i in range(view.FOLD_OVER + 1))
        self.assertEqual((view.FOLD_KEEP, view.FOLD_OVER + 1), view.fold_point(text))


class HeaderTests(unittest.TestCase):
    now = datetime(2026, 11, 6, 9, 0, tzinfo=timezone(timedelta(hours=7)))

    def test_role_label_and_same_day_time(self):
        event = {'from': 'claude', 'at': '2026-11-06T00:22:09+07:00', 'kind': 'message', 'round': 15}
        self.assertEqual(('claude', 'CLAUDE', '00:22:09', 'vòng 15'), view.header_parts(event, now=self.now))

    def test_owner_label_other_day_and_decision(self):
        event = {'from': 'user', 'at': '2026-11-05T22:54:42+07:00', 'kind': 'decision'}
        self.assertEqual(('user', 'BẠN', '05/11 22:54', 'CHỐT'), view.header_parts(event, now=self.now))

    def test_agree_and_unknown_sender(self):
        event = {'from': 'bot', 'at': 'không phải giờ', 'agree': True}
        self.assertEqual(('other', 'BOT', 'không phải giờ', 'ĐỒNG Ý'), view.header_parts(event, now=self.now))

    def test_report_type_label_uses_caller_label(self):
        event = {'from': 'codex', 'at': '2026-11-06T08:00:00+07:00', 'kind': 'report',
                 'report_type': 'review', 'decision_index': 29, 'cycle': 1}
        role, label, when, kind = view.header_parts(event, now=self.now, report_label=lambda e: 'PASS')
        self.assertEqual(('codex', 'CODEX', '08:00:00', 'REVIEW PASS · CHỐT #29 · VÒNG 1'), (role, label, when, kind))


class PrefsTests(unittest.TestCase):
    def test_defaults_when_missing_or_corrupt(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual({'read': 14, 'compose': 13, 'theme': 'system'}, view.load_view_prefs(home))
            path = Path(home) / 'preferences' / 'view.json'
            path.parent.mkdir()
            path.write_text('{hỏng', encoding='utf-8')
            self.assertEqual({'read': 14, 'compose': 13, 'theme': 'system'}, view.load_view_prefs(home))

    def test_save_round_trip_and_clamp(self):
        with tempfile.TemporaryDirectory() as home:
            view.save_view_prefs(home, {'read': 40, 'compose': 3, 'theme': 'dark'})
            self.assertEqual({'read': 28, 'compose': 10, 'theme': 'dark'}, view.load_view_prefs(home))
            stored = json.loads((Path(home) / 'preferences' / 'view.json').read_text(encoding='utf-8'))
            self.assertEqual({'read': 28, 'compose': 10, 'theme': 'dark'}, stored)

    def test_zoom_steps_by_one_within_bounds_and_resets(self):
        prefs = {'read': 14, 'compose': 13, 'theme': 'light'}
        self.assertEqual({'read': 15, 'compose': 14, 'theme': 'light'}, view.zoomed(prefs, +1))
        self.assertEqual({'read': 28, 'compose': 27, 'theme': 'light'}, view.zoomed({**prefs, 'read': 28, 'compose': 27}, +1))
        self.assertEqual({'read': 10, 'compose': 10, 'theme': 'light'}, view.zoomed({**prefs, 'read': 10, 'compose': 10}, -1))
        self.assertEqual({'read': 14, 'compose': 13, 'theme': 'light'}, view.zoomed({**prefs, 'read': 20, 'compose': 19}, 0))


class InitialGeometryTests(unittest.TestCase):
    @staticmethod
    def previous_formula(scr_w, scr_h):
        min_w, min_h = min(900, scr_w - 20), min(600, scr_h - 60)
        win_w = min(1280, max(min_w, scr_w - 80))
        win_h = min(900, max(min_h, scr_h - 120))
        return win_w, win_h, max(0, (scr_w - win_w) // 2), 0 if scr_h < 700 else 20, min_w, min_h

    def test_without_work_area_keeps_previous_formula(self):
        for screen in ((1920, 1080), (1366, 768), (1093, 614), (911, 512), (1280, 720), (1440, 900)):
            with self.subTest(screen=screen):
                self.assertEqual(self.previous_formula(*screen), view.initial_geometry(*screen))

    def test_window_with_frame_stays_inside_the_work_area(self):
        # Logical (DPI-unaware) work areas measured on Windows: taskbar excluded.
        cases = {
            '1366x768@100%': ((1366, 768), (0, 0, 1366, 728)),
            '1366x768@125%': ((1093, 614), (0, 0, 1093, 574)),
            '1920x1080@150%': ((1280, 720), (0, 0, 1280, 680)),
            '1920x1080@100%': ((1920, 1080), (0, 0, 1920, 1040)),
            'taskbar on top': ((1366, 768), (0, 40, 1366, 768)),
        }
        frame_h = 39
        for name, (screen, area) in cases.items():
            with self.subTest(name):
                win_w, win_h, x, y, min_w, min_h = view.initial_geometry(
                    *screen, work_area=area, frame_h=frame_h)
                left, top, right, bottom = area
                self.assertGreaterEqual(x, left)
                self.assertGreaterEqual(y, top)
                self.assertLessEqual(x + win_w, right)
                self.assertLessEqual(y + win_h + frame_h, bottom)
                self.assertLessEqual(min_h, win_h)
                self.assertLessEqual(min_w, win_w)

    def test_large_work_area_keeps_the_usual_size(self):
        self.assertEqual((1280, 900), view.initial_geometry(
            1920, 1080, work_area=(0, 0, 1920, 1040), frame_h=39)[:2])


class PaletteTests(unittest.TestCase):
    def test_theme_resolution(self):
        self.assertEqual('dark', view.resolve_theme('system', system_dark=True))
        self.assertEqual('light', view.resolve_theme('system', system_dark=False))
        self.assertEqual('light', view.resolve_theme('light', system_dark=True))
        self.assertEqual('dark', view.resolve_theme('dark', system_dark=False))

    def test_palettes_cover_same_roles_and_differ(self):
        light, dark = view.palette('light'), view.palette('dark')
        self.assertEqual(set(light), set(dark))
        for role in ('bg', 'fg', 'claude', 'codex', 'user', 'warn', 'code_bg', 'link'):
            self.assertIn(role, light)
        self.assertNotEqual(light['bg'], dark['bg'])


class TkBindingTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def test_ctrl_wheel_zooms_without_scrolling_and_keys_are_bound(self):
        text = self.tk.Text(self.root)
        text.pack()
        text.insert('1.0', '\n'.join(str(i) for i in range(200)))
        self.root.update()
        steps = []
        view.bind_zoom(self.root, [text], steps.append)
        top = text.index('@0,0')
        text.event_generate('<Control-MouseWheel>', delta=120)
        text.event_generate('<Control-MouseWheel>', delta=-120)
        self.root.update()
        self.assertEqual([1, -1], steps)
        self.assertEqual(top, text.index('@0,0'))
        for sequence in ('<Control-equal>', '<Control-plus>', '<Control-minus>', '<Control-Key-0>'):
            self.assertTrue(self.root.bind_all(sequence), sequence)

    def test_dark_theme_recolors_classic_widgets(self):
        from tkinter import ttk
        frame = self.tk.Frame(self.root)
        label = self.tk.Label(frame, text='x')
        text = self.tk.Text(frame)
        listbox = self.tk.Listbox(frame)
        for widget in (frame, label, text, listbox):
            widget.pack()
        base = ttk.Style(self.root).theme_use()
        colors = view.palette('dark')
        view.apply_theme(self.root, colors, ttk_base=base, dark=True)
        self.assertEqual(colors['panel'], str(frame.cget('background')))
        self.assertEqual(colors['fg'], str(label.cget('foreground')))
        self.assertEqual(colors['bg'], str(text.cget('background')))
        self.assertEqual(colors['bg'], str(listbox.cget('background')))
        self.assertEqual('clam', ttk.Style(self.root).theme_use())
        view.apply_theme(self.root, view.palette('light'), ttk_base=base, dark=False)
        self.assertEqual(base, ttk.Style(self.root).theme_use())


if __name__ == '__main__':
    unittest.main()
