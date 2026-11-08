"""Submission commands survive a head+tail truncated audit-read packet (native finding 2026-11-09 00:15).

Codex Desktop keeps only the head and tail of a long tool output. A CHỐT with the usual long
requirement suffix made the locked package so large that the PASS submission lines, printed after
it, fell into the dropped middle. Every file path, the artifact map and every PowerShell command must
therefore precede the locked package; the EncodedCommand fallbacks may follow it.
"""
import io
import unittest
from contextlib import redirect_stdout, redirect_stderr

import traodoi as core
import test_audit_discussion as discussion
import test_audit_report as review

PACKAGE = 'GÓI ĐẦU VÀO ĐÃ KHÓA'


def positions(output):
    lines = output.splitlines()
    package = next(i for i, line in enumerate(lines) if line.startswith(PACKAGE))
    keyed = {line.split('=', 1)[0]: i for i, line in enumerate(lines) if line.startswith('TRAODOI_') and '=' in line}
    return package, keyed


class OrderMixin:
    def assert_essentials_first(self, output, prefixes):
        package, keyed = positions(output)
        essential = [k for k in keyed if k.endswith(('_POWERSHELL_COMMAND', '_FILE')) or k == 'TRAODOI_REVIEW_ARTIFACTS']
        self.assertTrue(essential)
        for prefix in prefixes:
            for suffix in ('_FILE', '_SUBMISSION_FILE', '_POWERSHELL_COMMAND', '_CHECK_POWERSHELL_COMMAND'):
                self.assertIn(prefix + suffix, keyed, prefix + suffix)
        late = [k for k in essential if keyed[k] > package]
        self.assertEqual([], late, 'submission essentials printed after the long locked package')
        for key, index in keyed.items():
            if key.endswith('_COMMAND') and not key.endswith('POWERSHELL_COMMAND') and key != 'TRAODOI_AUDIT_READ_COMMAND':
                native = key[:-len('_COMMAND')] + '_POWERSHELL_COMMAND'
                if native in keyed: self.assertLess(keyed[native], index)


class ReviewReadOrderTests(OrderMixin, unittest.TestCase):
    setUp = review.AuditReportTests.setUp
    begin_round = review.AuditReportTests.begin_round
    events = review.AuditReportTests.events

    def test_review_packet_prints_every_submission_essential_before_the_package(self):
        out = io.StringIO()
        args = core.build_parser().parse_args(['audit-read', 'test', '--as', 'claude', '--project', str(self.project),
            '--session', self.task['session_id'], '--task-key', self.task['task_key']])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            core.cmd_audit_read(args, writer=out.write)
        self.assert_essentials_first(out.getvalue(), ('TRAODOI_REVIEW', 'TRAODOI_REVIEW_CHANGES', 'TRAODOI_REVIEW_NEEDS_USER'))


class DiscussionReadOrderTests(OrderMixin, unittest.TestCase):
    setUp = discussion.AuditDiscussionTests.setUp
    start = discussion.AuditDiscussionTests.start
    events = discussion.AuditDiscussionTests.events
    cli = discussion.AuditDiscussionTests.cli
    packet = discussion.AuditDiscussionTests.packet

    def test_discussion_packet_prints_every_submission_essential_before_the_package(self):
        _, _, output = self.packet('claude')
        self.assert_essentials_first(output, ('TRAODOI_AUDIT_FINDINGS_CLEAN', 'TRAODOI_AUDIT_FINDINGS_ISSUES', 'TRAODOI_AUDIT_FINDINGS_NEEDS_USER'))


if __name__ == '__main__':
    unittest.main()
