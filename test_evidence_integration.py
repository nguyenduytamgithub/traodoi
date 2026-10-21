import hashlib
import json
from pathlib import Path
import unittest
import traodoi
import test_iterative_review_commands as iterative
from test_iterative_review_commands import metadata, EVIDENCE
from test_reply_attribution import TraoDoiCliTestCase

REVIEW = EVIDENCE + '\nTỰ KIỂM: Tự chạy fixture, log đính kèm.\nPHẢN VÍ DỤ: Bên cùng đọc/ghi là peer; hợp đồng đích runtime chưa kiểm trong phép cô lập.\nCHƯA CHỨNG MINH: Ngoài phạm vi runtime; tiêu chí cô lập đã kiểm.'

class EvidenceIntegrationTests(TraoDoiCliTestCase):
    report = iterative.IterativeCommandTests.report
    flags = iterative.IterativeCommandTests.flags
    workflow = iterative.IterativeCommandTests.workflow
    generated = iterative.IterativeCommandTests.generated
    def enhanced(self, assignee='codex'):
        thread=self.new_thread('enhanced')
        self.run_cli('decide',thread,'--by','user','--assignee',assignee,'--review-until-done','--review-contract','evidence_v1','--text','Fixture source only')
        artifact=self.home/'artifact.txt'; artifact.write_text('actual fixture',encoding='utf-8')
        return thread, {'type':'files','files':[{'path':str(artifact.resolve()),'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}]}

    def enhanced_report(self,thread,agent,artifact,review=False,body=REVIEW,success=True,attach=True):
        submission=self.home/('submission-'+agent+'.json')
        submission.write_text(json.dumps({'artifacts':{'codex':artifact},'verification_level':'co_lap'}),encoding='utf-8')
        args=['report',thread,'--from',agent,'--decision-index','2','--cycle','1','--status','done','--text',body,'--submission-file',str(submission)]
        if review: args+=['--review','--verdict','pass']
        if attach:
            log=self.home/'self-check.log';log.write_text('actual run passed',encoding='utf-8');args+=['--attach',str(log)]
        return self.run_cli(*args,success=success)

    def test_new_contract_rejects_plain_old_report_without_event(self):
        thread,artifact=self.enhanced();before=self.events(thread)
        self.report(thread,'codex',success=False)
        self.assertEqual(before,self.events(thread))

    def test_enhanced_pass_needs_sections_attachment_level_and_current_bytes(self):
        thread,artifact=self.enhanced();self.enhanced_report(thread,'codex',artifact)
        before=self.events(thread)
        self.enhanced_report(thread,'claude',artifact,True,body=EVIDENCE,success=False)
        self.enhanced_report(thread,'claude',artifact,True,attach=False,success=False)
        self.assertEqual(before,self.events(thread))
        self.enhanced_report(thread,'claude',artifact,True)
        report=self.events(thread)[-1]
        self.assertEqual('co_lap',report['verification_level'])
        self.assertEqual('complete',self.workflow(thread)['phase'])
        self.assertIn('REVIEW ĐẠT — MỨC cô lập — XEM GIỚI HẠN',__import__('traodoi').work_item_mark(__import__('traodoi').fold(self.events(thread))))

    def test_generated_submission_and_complete_snapshot_are_frozen(self):
        thread,artifact=self.enhanced();flags=self.flags(thread)
        self.assertIn('TRAODOI_REPORT_SUBMISSION_FILE',flags)
        self.enhanced_report(thread,'codex',artifact)
        flags=self.flags(thread,'claude')
        self.assertIn('TRAODOI_REVIEW_ARTIFACT_DIGEST',flags)
        self.assertIn('TRAODOI_REVIEW_SUBMISSION_FILE',flags)
        Path(artifact['files'][0]['path']).write_text('changed',encoding='utf-8')
        self.enhanced_report(thread,'claude',artifact,True,success=False)

    def test_generated_command_consumes_submission_without_shell_edit(self):
        thread,artifact=self.enhanced()
        flags=self.flags(thread)
        Path(flags['TRAODOI_REPORT_SUBMISSION_FILE']).write_text(json.dumps({'artifacts':{'codex':artifact},'verification_level':'nguon'}),encoding='utf-8')
        self.generated(flags,'TRAODOI_REPORT_COMMAND')
        flags=self.flags(thread,'claude')
        evidence=self.home/'review-own.log';evidence.write_text('I independently ran the fixture check: actual result.',encoding='utf-8')
        Path(flags['TRAODOI_REVIEW_SUBMISSION_FILE']).write_text(json.dumps({'artifacts':json.loads(flags['TRAODOI_REVIEW_ARTIFACTS']),'verification_level':'co_lap','attach':[str(evidence)]}),encoding='utf-8')
        self.generated(flags,'TRAODOI_REVIEW_COMMAND',body=REVIEW)
        stored=self.events(thread)[-1]
        self.assertEqual(flags['TRAODOI_REVIEW_ARTIFACT_DIGEST'],stored['artifact_digest'])
        self.assertEqual(1,len(stored['attachments']))

    def test_both_executor_partial_map_and_wrong_level_reject_without_report(self):
        thread,artifact=self.enhanced('both')
        self.enhanced_report(thread,'codex',artifact)
        submission=self.home/'claude-execution.json'
        submission.write_text(json.dumps({'artifacts':{'claude':artifact}}),encoding='utf-8')
        self.run_cli('report',thread,'--from','claude','--decision-index','2','--cycle','1','--status','done','--text',EVIDENCE,'--submission-file',str(submission))
        before=self.events(thread)
        self.enhanced_report(thread,'codex',artifact,True,success=False)
        self.assertEqual(before,self.events(thread))
        flags=self.flags(thread,'codex')
        log=self.home/'own.log';log.write_text('Own check',encoding='utf-8')
        submission=Path(flags['TRAODOI_REVIEW_SUBMISSION_FILE'])
        submission.write_text(json.dumps({'artifacts':json.loads(flags['TRAODOI_REVIEW_ARTIFACTS']),'verification_level':'pretend','attach':[str(log)]}),encoding='utf-8')
        self.generated(flags,'TRAODOI_REVIEW_COMMAND',body=REVIEW,success=False)
        self.assertEqual(before,self.events(thread))

    def test_all_report_headings_are_boundaries_for_empty_required_sections(self):
        headings=('KẾT QUẢ','TỰ KIỂM','BẰNG CHỨNG','PHẢN VÍ DỤ','CÒN VƯỚNG','CHƯA CHỨNG MINH')
        for index,empty in enumerate(headings):
            with self.subTest(empty=empty):
                thread=self.new_thread('empty-'+str(index))
                self.run_cli('decide',thread,'--by','user','--assignee','codex','--review-until-done','--review-contract','evidence_v1','--text','Check sections')
                artifact_path=self.home/'section-artifact.txt';artifact_path.write_text('stable',encoding='utf-8')
                artifact={'type':'files','files':[{'path':str(artifact_path),'sha256':hashlib.sha256(artifact_path.read_bytes()).hexdigest()}]}
                self.enhanced_report(thread,'codex',artifact)
                before=self.events(thread)
                body='\n'.join(heading+(':' if heading==empty else ': own content') for heading in headings)
                self.enhanced_report(thread,'claude',artifact,True,body=body,success=False)
                self.assertEqual(before,self.events(thread))
                self.run_cli('close',thread,'--by','user')

    def test_valid_markdown_subsections_multiline_and_fenced_examples_remain_accepted(self):
        thread,artifact=self.enhanced();self.enhanced_report(thread,'codex',artifact)
        body=('## KẾT QUẢ\nReviewed actual fixture.\n### TỰ KIỂM\nRan own check\nwith multiple result lines.\n'
              '```text\nTỰ KIỂM: inert duplicate in example\n```\n## BẰNG CHỨNG\nStored check attached.\n'
              '### PHẢN VÍ DỤ\nPeer reads; target runtime is outside isolated scope.\n'
              '## CÒN VƯỚNG\nNone in scope.\n### CHƯA CHỨNG MINH\nRuntime not claimed.')
        self.enhanced_report(thread,'claude',artifact,True,body=body)
        self.assertEqual('complete',self.workflow(thread)['phase'])

    def attachment_manifest(self):
        return {str(path.relative_to(self.home)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (self.home/'attachments').rglob('*') if path.is_file()}

    def test_rejected_changed_artifact_leaves_existing_attachments_and_events_intact(self):
        thread,artifact=self.enhanced()
        self.enhanced_report(thread,'codex',artifact)
        before=self.attachment_manifest();events=self.events(thread)
        path=Path(artifact['files'][0]['path']);original=path.read_bytes()
        path.write_bytes(b'changed since execution')
        self.enhanced_report(thread,'claude',artifact,True,success=False)
        self.assertEqual(events,self.events(thread))
        self.assertEqual(before,self.attachment_manifest())
        path.write_bytes(original)
        self.enhanced_report(thread,'claude',artifact,True)
        self.assertEqual('complete',self.workflow(thread)['phase'])
        self.assertTrue(all(self.attachment_manifest()[key]==digest for key,digest in before.items()))

    def test_rejected_level_with_new_attachment_leaves_storage_unchanged(self):
        thread,artifact=self.enhanced()
        before=self.attachment_manifest();events=self.events(thread)
        source=self.home/'own-result.log';source.write_text('Real isolated result',encoding='utf-8')
        submission=self.home/'invalid-level.json'
        submission.write_text(json.dumps({'artifacts':{'codex':artifact},'verification_level':'pretend',
                                          'attach':[str(source)]}),encoding='utf-8')
        self.run_cli('report',thread,'--from','codex','--decision-index','2','--cycle','1',
                     '--status','done','--text',EVIDENCE,'--submission-file',str(submission),success=False)
        self.assertEqual(events,self.events(thread))
        self.assertEqual(before,self.attachment_manifest())

    def test_rejected_review_never_removes_previously_stored_records(self):
        thread,artifact=self.enhanced()
        self.enhanced_report(thread,'codex',artifact)
        events=self.events(thread);before=self.attachment_manifest()
        submission=self.home/'stored-records-review.json'
        submission.write_text(json.dumps({'artifacts':{'codex':artifact},'verification_level':'pretend'}),encoding='utf-8')
        args=traodoi.build_parser().parse_args(['report',thread,'--from','claude','--decision-index','2',
            '--cycle','1','--status','done','--review','--verdict','pass','--text',REVIEW,
            '--submission-file',str(submission)])
        args.attachments=events[-1]['attachments']
        with self.assertRaises(SystemExit):
            traodoi.cmd_report(args)
        self.assertEqual(events,self.events(thread))
        self.assertEqual(before,self.attachment_manifest())

if __name__=='__main__': unittest.main()
