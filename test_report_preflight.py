"""Report checks validate frozen inputs without saving reports or evidence copies."""
import json
import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

import traodoi
import test_evidence_integration as evidence
from test_reply_attribution import TraoDoiCliTestCase


class ReportPreflightTests(TraoDoiCliTestCase):
    enhanced = evidence.EvidenceIntegrationTests.enhanced
    enhanced_report = evidence.EvidenceIntegrationTests.enhanced_report
    report = evidence.EvidenceIntegrationTests.report
    flags = evidence.EvidenceIntegrationTests.flags
    workflow = evidence.EvidenceIntegrationTests.workflow
    generated = evidence.EvidenceIntegrationTests.generated

    def prepared(self):
        thread, artifact = self.enhanced()
        self.enhanced_report(thread, 'codex', artifact)
        flags = self.flags(thread, 'claude')
        log = self.home / 'reviewer.log'; log.write_text('Reviewer actually checked fixture.', encoding='utf-8')
        Path(flags['TRAODOI_REVIEW_FILE']).write_text(evidence.REVIEW, encoding='utf-8')
        Path(flags['TRAODOI_REVIEW_SUBMISSION_FILE']).write_text(json.dumps({'artifacts': json.loads(flags['TRAODOI_REVIEW_ARTIFACTS']), 'verification_level': 'co_lap', 'attach': [str(log)]}), encoding='utf-8')
        return thread, flags

    def protected(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in self.home.rglob('*')
                if p.is_file() and p.suffix != '.lock'}

    def test_generated_check_reuses_exact_files_and_never_consumes_review_or_imports_attachments(self):
        thread, flags = self.prepared()
        self.assertIn('TRAODOI_REVIEW_CHECK_COMMAND', flags)
        before = self.protected()
        result = self.generated(flags, 'TRAODOI_REVIEW_CHECK_COMMAND', body=evidence.REVIEW)
        self.assertIn('TRAODOI_REPORT_CHECKED', result)
        self.assertNotIn('TRAODOI_REPORT_SAVED', result)
        self.assertEqual(before, self.protected())
        self.assertEqual('review', self.workflow(thread)['phase'])
        self.generated(flags, 'TRAODOI_REVIEW_COMMAND', body=evidence.REVIEW)
        self.assertEqual('complete', self.workflow(thread)['phase'])

    def test_empty_parent_is_rejected_before_save_with_explicit_not_saved_metadata(self):
        thread, flags = self.prepared()
        broken = ('KẾT QUẢ: Reviewed.\nBẰNG CHỨNG:\nTỰ KIỂM: Ran fixture.\n'
                  'PHẢN VÍ DỤ: Peer writes; runtime outside scope.\n'
                  'CHƯA CHỨNG MINH: Runtime.\nCÒN VƯỚNG: None.')
        self.assertIn('TRAODOI_REVIEW_CHECK_COMMAND', flags)
        Path(flags['TRAODOI_REVIEW_FILE']).write_text(broken, encoding='utf-8')
        before = self.protected()
        result = self.generated(flags, 'TRAODOI_REVIEW_CHECK_COMMAND', body=broken, success=False)
        text = result
        metadata = next(json.loads(line.split('=', 1)[1]) for line in text.splitlines() if line.startswith('TRAODOI_REPORT_REJECTED='))
        self.assertIs(metadata['saved'], False)
        self.assertEqual('body_validation', metadata['stage'])
        self.assertIn('BẰNG CHỨNG', text)
        self.assertEqual(before, self.protected())
        self.assertEqual('review', self.workflow(thread)['phase'])

    def test_changed_artifact_is_not_certified_by_preflight(self):
        thread, flags = self.prepared()
        self.assertIn('TRAODOI_REVIEW_CHECK_COMMAND', flags)
        artifacts = json.loads(flags['TRAODOI_REVIEW_ARTIFACTS'])
        Path(artifacts['codex']['files'][0]['path']).write_text('changed', encoding='utf-8')
        before = self.protected()
        self.generated(flags, 'TRAODOI_REVIEW_CHECK_COMMAND', body=evidence.REVIEW, success=False)
        self.assertEqual(before, self.protected())
        self.assertEqual('review', self.workflow(thread)['phase'])

    def test_failure_after_append_never_claims_definitely_not_saved(self):
        thread, flags = self.prepared()
        real_append = traodoi._append
        def append_then_lose_response(path, record):
            real_append(path, record)
            raise OSError('simulated response loss after persisted append')
        out, error = io.StringIO(), io.StringIO()
        with patch.object(traodoi, '_append', side_effect=append_then_lose_response), redirect_stdout(out), redirect_stderr(error):
            with self.assertRaises(OSError):
                traodoi.main(['--home', str(self.home), 'report', thread, '--from', 'claude',
                              '--decision-index', '2', '--cycle', '1', '--status', 'done',
                              '--review', '--verdict', 'pass', '--file', flags['TRAODOI_REVIEW_FILE'],
                              '--submission-file', flags['TRAODOI_REVIEW_SUBMISSION_FILE']])
        self.assertNotIn('TRAODOI_REPORT_REJECTED', out.getvalue() + error.getvalue())
        self.assertNotIn('TRAODOI_REPORT_SAVED', out.getvalue())
        self.assertEqual(1, sum(e.get('report_type') == 'review' for e in self.events(thread)))


if __name__ == '__main__':
    unittest.main()
