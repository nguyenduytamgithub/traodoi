"""Submission commands survive a head+tail truncated audit-read packet (native finding 2026-11-09 00:15).

Codex Desktop keeps only the head and tail of a long tool output. A CHỐT with the usual long
requirement suffix made the locked package so large that the PASS submission lines, printed after
it, fell into the dropped middle. File paths, the artifact map and the commands of the primary
transport precede the package. Windows EncodedCommand fallbacks can follow the package.
"""
import io
import os
import shlex
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout, redirect_stderr

import traodoi as core
import test_audit_discussion as discussion
import test_audit_report as review

PACKAGE = 'GÓI ĐẦU VÀO ĐÃ KHÓA'


def posix_command(words):
    return shlex.join(map(str, words))


def positions(output):
    lines = output.splitlines()
    package = next(i for i, line in enumerate(lines) if line.startswith(PACKAGE))
    keyed = {line.split('=', 1)[0]: i for i, line in enumerate(lines) if line.startswith('TRAODOI_') and '=' in line}
    return package, keyed


class OrderMixin:
    def assert_essentials_first(self, output, prefixes, *, native=os.name == 'nt'):
        package, keyed = positions(output)
        suffixes = ('_POWERSHELL_COMMAND', '_CHECK_POWERSHELL_COMMAND') if native else ('_COMMAND', '_CHECK_COMMAND')
        essentials = [prefix + suffix for prefix in prefixes
                      for suffix in ('_FILE', '_CHECK_FILE', '_SUBMISSION_FILE', *suffixes)]
        if 'TRAODOI_REVIEW_ARTIFACTS' in keyed:
            essentials.append('TRAODOI_REVIEW_ARTIFACTS')
        for key in essentials:
            self.assertIn(key, keyed)
            self.assertLess(keyed[key], package, key + ' follows the long locked package')
        if native:
            for prefix in prefixes:
                self.assertLess(keyed[prefix+'_POWERSHELL_COMMAND'], keyed[prefix+'_COMMAND'])
                self.assertLess(keyed[prefix+'_CHECK_POWERSHELL_COMMAND'], keyed[prefix+'_CHECK_COMMAND'])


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


    def test_review_packet_keeps_primary_commands_first_without_native_powershell(self):
        out = io.StringIO()
        args = core.build_parser().parse_args(['audit-read', 'test', '--as', 'claude', '--project', str(self.project),
            '--session', self.task['session_id'], '--task-key', self.task['task_key']])
        with patch.object(core, '_powershell_command', return_value=None), \
                patch.object(core, '_shell_command', side_effect=posix_command), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            core.cmd_audit_read(args, writer=out.write)
        self.assert_essentials_first(out.getvalue(), ('TRAODOI_REVIEW', 'TRAODOI_REVIEW_CHANGES',
                                    'TRAODOI_REVIEW_NEEDS_USER'), native=False)


class DiscussionReadOrderTests(OrderMixin, unittest.TestCase):
    setUp = discussion.AuditDiscussionTests.setUp
    start = discussion.AuditDiscussionTests.start
    events = discussion.AuditDiscussionTests.events
    cli = discussion.AuditDiscussionTests.cli
    packet = discussion.AuditDiscussionTests.packet

    def test_discussion_packet_prints_every_submission_essential_before_the_package(self):
        _, _, output = self.packet('claude')
        self.assert_essentials_first(output, ('TRAODOI_AUDIT_FINDINGS_CLEAN', 'TRAODOI_AUDIT_FINDINGS_ISSUES', 'TRAODOI_AUDIT_FINDINGS_NEEDS_USER'))


    def test_discussion_packet_keeps_primary_commands_first_without_native_powershell(self):
        with patch.object(core, '_powershell_command', return_value=None), \
                patch.object(core, '_shell_command', side_effect=posix_command):
            _, _, output = self.packet('claude')
        self.assert_essentials_first(output, ('TRAODOI_AUDIT_FINDINGS_CLEAN', 'TRAODOI_AUDIT_FINDINGS_ISSUES',
                                    'TRAODOI_AUDIT_FINDINGS_NEEDS_USER'), native=False)


if __name__ == '__main__':
    unittest.main()
