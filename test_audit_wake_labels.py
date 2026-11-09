"""SPEC V6.5 F / NGHIỆM THU 2: a queued wake is not a read, and a read is not a report."""
import unittest

import test_audit_report as fixtures
import traodoi as core
from traodoi_audit import audit_state


class WakeLabelTests(unittest.TestCase):
    setUp = fixtures.AuditReportTests.setUp
    events = fixtures.AuditReportTests.events
    begin_round = fixtures.AuditReportTests.begin_round
    receive_packet = fixtures.AuditReportTests.receive_packet

    def labels(self):
        from traodoi_audit_ui import wake_stages
        return wake_stages(core, 'test', audit_state(self.events(), 'review'))

    def test_wake_queue_read_and_report_are_separate_labels(self):
        from traodoi_audit_ui import audit_progress
        self.assertEqual({'claude': 'chưa xếp đánh thức'}, self.labels())
        notify = core._audit_read_file('test', self.task).with_suffix('.notify.json')
        notify.parent.mkdir(parents=True, exist_ok=True)
        notify.write_text('{}', encoding='utf-8')
        self.assertEqual({'claude': 'đã xếp đánh thức, chờ Claude đọc gói'}, self.labels())
        text = audit_progress(audit_state(self.events(), 'review'), None, '', waits=self.labels())['text']
        self.assertIn('Claude: đã xếp đánh thức, chờ Claude đọc gói', text)
        self.assertNotIn('đã đọc gói', text)
        self.receive_packet()
        self.assertEqual({'claude': 'đã đọc gói, chờ báo cáo'}, self.labels())

    def test_a_receipt_for_another_task_is_not_a_read(self):
        from traodoi_bridge import write_mapping_atomic
        write_mapping_atomic(core._audit_read_file('test', self.task), {'task_key': 'other'})
        self.assertEqual({'claude': 'chưa xếp đánh thức'}, self.labels())


if __name__ == '__main__':
    unittest.main()
