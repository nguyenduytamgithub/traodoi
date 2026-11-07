import tkinter as tk
import unittest

import traodoi_view_ui as view
from traodoi_conversation import ConversationView


def event(sender, text, *, round_no=1, at='2026-11-06T08:00:00+07:00', **extra):
    return {'from': sender, 'text': text, 'round': round_no, 'at': at, 'kind': 'message', **extra}


class ConversationViewTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.text = tk.Text(self.root, width=60, height=10)
        self.text.pack()
        self.fonts = view.make_fonts(self.root, {'read': 14, 'compose': 13, 'theme': 'light'})
        self.copied = []
        self.conv = ConversationView(self.text, self.fonts, view.palette('light'),
                                     copy=self.copied.append)

    def tearDown(self):
        self.root.destroy()

    def plain(self):
        return self.text.get('1.0', 'end-1c')

    def test_full_render_labels_roles_time_and_type(self):
        mode = self.conv.render('t1', ['Tiêu đề'], [event('claude', 'Chào chủ'),
                                                    event('user', 'Ok', round_no=2)], ['>>> chân <<<'])
        self.assertEqual('full', mode)
        body = self.plain()
        self.assertIn('Tiêu đề', body)
        self.assertIn('CLAUDE', body)
        self.assertIn('BẠN', body)
        self.assertIn('vòng 2', body)
        self.assertIn('Chào chủ', body)
        self.assertTrue(body.rstrip().endswith('>>> chân <<<'))
        self.assertEqual('disabled', str(self.text.cget('state')))

    def test_copy_links_copy_exact_message_and_block_text(self):
        message = 'SPEC:\n```text\nDòng 1 có dấu\n  thụt lề\n```\nHết.'
        self.conv.render('t1', ['T'], [event('codex', message)], [])
        self.conv.copy_message(0)
        self.conv.copy_block(0, 0)
        self.assertEqual([message, 'Dòng 1 có dấu\n  thụt lề'], self.copied)
        self.assertNotIn('```', self.plain())

    def test_unclosed_fence_block_copies_every_trailing_character(self):
        # Review GĐ2 (Codex, e64bac9): rstrip() before splitting lost the block's tail.
        message = '```text\n  tiếng Việt có dấu  \n\n'
        self.conv.render('t1', ['T'], [event('codex', message)], [])
        self.conv.copy_message(0)
        self.conv.copy_block(0, 0)
        self.assertEqual([message, '  tiếng Việt có dấu  \n\n'], self.copied)

    def test_closed_fence_block_keeps_inner_trailing_spaces_and_blank_line(self):
        message = 'Lệnh:\n```\n  a  \n\n```\n'
        self.conv.render('t1', ['T'], [event('codex', message)], [])
        self.conv.copy_block(0, 0)
        self.assertEqual(['  a  \n'], self.copied)

    def test_append_only_inserts_new_events_before_footer(self):
        self.conv.render('t1', ['T'], [event('claude', 'một')], ['chân cũ'])
        first_header = self.text.search('CLAUDE', '1.0')
        mode = self.conv.render('t1', ['T'], [event('claude', 'một'), event('codex', 'hai', round_no=2)], ['chân mới'])
        self.assertEqual('append', mode)
        self.assertEqual(first_header, self.text.search('CLAUDE', '1.0'))
        body = self.plain()
        self.assertLess(body.index('một'), body.index('hai'))
        self.assertLess(body.index('hai'), body.index('chân mới'))
        self.assertNotIn('chân cũ', body)

    def test_footer_rewrites_keep_each_message_on_its_own_lines(self):
        # Native R7 (kiem4, 17:18): Tk's delete(mark, 'end') also removed the newline just
        # before the footer, so the blank gap vanished and, after a footer-only render, the
        # next header ran into the previous body ("…khác.CODEX · 17:18:32").
        first = [event('user', 'một')]
        self.conv.render('t1', ['T'], first, ['a'])
        self.assertEqual('footer', self.conv.render('t1', ['T'], first, []))
        self.assertEqual('footer', self.conv.render('t1', ['T'], first, ['c', 'd']))
        self.conv.render('t1', ['T'], first + [event('codex', 'hai', round_no=2)], ['b'])
        lines = self.plain().split('\n')
        self.assertIn('một', lines, self.plain())
        one, two = lines.index('một'), lines.index('hai')
        self.assertEqual('', lines[one + 1])
        self.assertTrue(lines[one + 2].startswith('CODEX'), lines[one + 2])
        self.assertEqual(['', 'b'], lines[two + 1:two + 3])

    def test_unchanged_events_only_rewrite_footer_and_switch_is_full(self):
        events = [event('claude', 'một')]
        self.conv.render('t1', ['T'], events, ['a'])
        self.assertEqual('footer', self.conv.render('t1', ['T'], events, ['b']))
        self.assertEqual('full', self.conv.render('t2', ['T2'], events, ['b']))
        self.assertEqual('full', self.conv.render('t2', ['T2 đổi'], events, ['b']))

    def test_long_message_folds_and_toggles(self):
        long_text = '\n'.join(f'dòng {i}' for i in range(view.FOLD_OVER + 5))
        self.conv.render('t1', ['T'], [event('codex', long_text)], [])
        self.assertTrue(self.conv.is_folded(0))
        self.assertIn('Xem thêm', self.plain())
        self.conv.toggle_fold(0)
        self.assertFalse(self.conv.is_folded(0))
        self.conv.copy_message(0)
        self.assertEqual([long_text], self.copied)

    def test_append_keeps_reading_position(self):
        events = [event('claude', '\n'.join(f'đoạn {i}' for i in range(20)), round_no=i) for i in range(6)]
        self.conv.render('t1', ['T'], events, [])
        self.root.update()
        self.text.yview_moveto(0.0)
        self.root.update()
        top = self.text.index('@0,0')
        self.conv.render('t1', ['T'], events + [event('codex', 'tin mới', round_no=9)], [])
        self.root.update()
        self.assertEqual(top, self.text.index('@0,0'))


if __name__ == '__main__':
    unittest.main()
