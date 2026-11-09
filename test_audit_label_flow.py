"""SPEC V6.5 I/C through the real GUI tick and the read-only Telegram snapshot."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_audit_workflow as workflow
import traodoi as core
from traodoi_audit_ui import audit_snapshot


class AuditLabelFlowTests(unittest.TestCase):
    setUp = workflow.AuditWorkflowTests.setUp
    events = workflow.AuditWorkflowTests.events
    begin_round = workflow.AuditWorkflowTests.begin_round
    stage = workflow.AuditWorkflowTests.stage
    ready = workflow.AuditWorkflowTests.ready
    flow = workflow.AuditWorkflowTests.flow
    uncertain_parent = workflow.AuditWorkflowTests.uncertain_parent
    late_native_ready = workflow.AuditWorkflowTests.late_native_ready

    def telegram(self):
        return audit_snapshot(core, self.project, self.events())['review']

    def wrong_background(self, path, row):
        text = row['message']['content'].replace('<task-notification>', '<\\~task-notification>')
        path.write_text(json.dumps(dict(row, message=dict(role='user', content='Background (from the '
            'session that started this one):\nNền khác\n\nTask:\n'+text)))+'\n', encoding='utf-8')

    def test_wrong_background_reason_is_shown_until_expiry_on_gui_and_telegram(self):
        record, claim = self.uncertain_parent()
        path, row = self.late_native_ready(claim)
        self.wrong_background(path, row)
        reason = 'Lượt đầu không phải bootstrap Desktop đúng yêu cầu.'
        answer = self.flow().tick(self.project)['review']
        self.assertEqual('verifying', answer['status'])
        self.assertIn('Chưa xác minh được phiên Claude: '+reason+'; app đang kiểm lại', answer['message'])
        self.assertIn('Chưa xác minh được phiên Claude: '+reason, self.telegram()['text'])
        late = record['deadline']+1
        with patch('traodoi_audit_ui._app_live', return_value=True), \
                patch('traodoi_audit_ui.time.time', return_value=late), \
                patch('traodoi_launch._clock', side_effect=lambda now=None: late if now is None else now):
            answer = self.flow().tick(self.project)['review']
            telegram = self.telegram()
        self.assertEqual('verify_expired', answer['status'])
        self.assertIn('Hết hạn xác minh phiên Claude: '+reason, answer['text'])
        self.assertIn('Hết hạn xác minh phiên Claude: '+reason, telegram['text'])
        self.assertEqual('expired', self.dispatch.manager.read(self.project)['status'])

    def test_transient_rejection_then_valid_ready_clears_the_shown_reason(self):
        record, claim = self.uncertain_parent()
        path, row = self.late_native_ready(claim)
        path.write_text(json.dumps(dict(row, cwd=str(Path(self.temp.name))))+'\n', encoding='utf-8')
        self.assertEqual('verifying', self.flow().tick(self.project)['review']['status'])
        path.write_text(json.dumps(row)+'\n', encoding='utf-8')
        answer = self.flow().tick(self.project)['review']
        self.assertEqual(('ready', ''), (answer['status'], answer['message']))
        dispatch = self.dispatch.manager.read(self.project)['agents']['claude']['dispatch']
        self.assertNotIn('verify', dispatch)
        self.assertEqual(['verifier'], [entry['kind'] for entry in dispatch['verify_log']])

    def test_missing_transcript_until_deadline_is_expiry_with_the_missing_data_reason(self):
        record, claim = self.uncertain_parent()
        path, _ = self.late_native_ready(claim)
        path.unlink()
        self.assertEqual('verifying', self.flow().tick(self.project)['review']['status'])
        late = record['deadline']+1
        with patch('traodoi_audit_ui._app_live', return_value=True), \
                patch('traodoi_audit_ui.time.time', return_value=late), \
                patch('traodoi_launch._clock', side_effect=lambda now=None: late if now is None else now):
            answer = self.flow().tick(self.project)['review']
        self.assertEqual('verify_expired', answer['status'])
        self.assertIn('Hết hạn xác minh phiên Claude: Chưa xác định được duy nhất transcript native Claude mới.',
            answer['text'])


if __name__ == '__main__':
    unittest.main()
