import os
import unittest
import traodoi


class ConsensusHelpTests(unittest.TestCase):
    def assert_help(self, text):
        for heading in traodoi.CONSENSUS_SECTIONS:
            self.assertIn(heading + ': nội dung', text)
        for rule in ('không thụt lề', 'không trích dẫn', 'không fence'):
            self.assertIn(rule, text)

    def test_missing_and_duplicate_errors_show_complete_usable_format(self):
        for body in ('CHỐT thêm lời dẫn', 'CHỐT: một\nCHỐT: hai'):
            with self.subTest(body=body), self.assertRaises(SystemExit) as error:
                traodoi._validate_consensus(body)
            self.assert_help(str(error.exception))

    def test_banner_explains_shell_and_consensus_format(self):
        banner = traodoi.context_banner(traodoi.fold([]))
        self.assertIn('EncodedCommand' if os.name == 'nt' else 'POSIX shell', banner)
        self.assertIn('không tự đổi cú pháp', banner)
        self.assert_help(banner)

    def test_existing_heading_forms_are_preserved(self):
        for template in ('{}: nội dung', '{}\nnội dung', '## {}\nnội dung'):
            traodoi._validate_consensus('\n'.join(template.format(s) for s in traodoi.CONSENSUS_SECTIONS))
