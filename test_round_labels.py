"""SPEC 4.0.5 V2 C.3: a per-sender message count is shown as "lượt", never as a round."""
import argparse
import contextlib
import io
import unittest
from unittest import mock

import traodoi


class SenderTurnLabelTests(unittest.TestCase):
    def test_cli_message_header_calls_the_count_a_turn(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            traodoi._print_message(dict(kind='message', **{'from': 'claude'},
                                        at='2026-11-12T09:00:00+07:00', round=3, text='Hi'))
        self.assertIn('| lượt 3 ---', out.getvalue())
        self.assertNotIn('vong', out.getvalue())

    def test_cli_thread_list_header_calls_the_counts_turns(self):
        out = io.StringIO()
        with mock.patch.object(traodoi, 'thread_ids_for_project', return_value=['t1']), \
                mock.patch.object(traodoi, '_read_events', return_value=[]), \
                contextlib.redirect_stdout(out):
            traodoi.cmd_list(argparse.Namespace(project='p', open_only=False))
        self.assertIn('LƯỢT (claude/codex)', out.getvalue())
        self.assertNotIn('VONG', out.getvalue())


if __name__ == '__main__':
    unittest.main()
