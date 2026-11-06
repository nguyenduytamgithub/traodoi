"""Discussion read/findings/candidate/confirm commands in disposable storage."""
import argparse,copy,hashlib,io,json,os,subprocess,sys,unittest
from contextlib import redirect_stdout
from pathlib import Path
import test_owner_actions as owners
import test_audit_report as cli_fixtures
import traodoi as core
from traodoi_audit import audit_state,audit_task,package_digest

BODY='KẾT QUẢ: Nhận xét độc lập.\nBẰNG CHỨNG: Đọc gói fixture đúng digest.\nCÒN VƯỚNG: Không có trong phạm vi cô lập.\n'


class AuditDiscussionTests(unittest.TestCase):
    events=owners.OwnerActionTests.events
    cli=cli_fixtures.AuditReportTests.cli

    def setUp(self):
        owners.OwnerActionTests.setUp(self)
        req=self.owner.prepare(str(self.project),'test','discussion',body='Inspect original proposal',audit_level='N')
        self.assertEqual('saved',self.owner.execute(req)['status'])
        self.start()

    def start(self):
        state=audit_state(self.events(),'discussion');n=state['audit_round']+1
        package=state.get('candidate') or dict(request=state['request'],spec=state['request'],artifacts={})
        core._append(core._thread_path('test'),dict(kind='audit_round',**{'from':'app'},origin=state['origin'],
            audit_round=n,attempt_id='discussion-round-'+str(n),cycle=1,package=package,input_digest=package_digest(package),
            contexts={who:dict(session_id=who+'-discussion-'+str(n),bootstrap_sha256='a'*64,
                native_transcript_sha256='b'*64) for who in ('claude','codex')}))

    def packet(self,agent='claude'):
        state=audit_state(self.events(),'discussion')
        task=audit_task(state,agent,agent+'-discussion-'+str(state['audit_round']))
        output=self.cli(['audit-read','test','--scope','discussion','--as',agent,'--project',str(self.project),
            '--session',task['session_id'],'--task-key',task['task_key']])
        fields=dict(line.split('=',1) for line in output.splitlines() if line.startswith('TRAODOI_'))
        return task,fields,output

    def submit(self,fields,prefix,*,body=BODY,attach=()):
        Path(fields[prefix+'_FILE']).parent.mkdir(parents=True,exist_ok=True)
        Path(fields[prefix+'_FILE']).write_text(body,encoding='utf-8')
        if prefix+'_SUBMISSION_FILE' in fields:
            Path(fields[prefix+'_SUBMISSION_FILE']).write_text(json.dumps({'attach':list(attach)}),encoding='utf-8')
        before=len(self.events())
        for check in (True,False):
            command=fields[prefix+('_CHECK_COMMAND' if check else '_COMMAND')]
            result=subprocess.run(command,shell=os.name!='nt',capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(0,result.returncode,result.stdout+result.stderr)
            self.assertIn('TRAODOI_AUDIT_CHECKED=' if check else 'TRAODOI_AUDIT_SAVED=',result.stdout)
            self.assertEqual(before if check else before+1,len(self.events()))

    def findings(self,agent,verdict='clean',*,body=BODY):
        task,fields,output=self.packet(agent)
        self.submit(fields,'TRAODOI_AUDIT_FINDINGS_'+verdict.upper(),body=body)
        return task,fields,output

    def test_first_packet_is_private_and_no_legacy_review_or_execution_is_granted(self):
        self.findings('claude',body=BODY+'PRIVATE_CLAUDE_FINDING\n')
        task,fields,output=self.packet('codex')
        self.assertNotIn('PRIVATE_CLAUDE_FINDING',output)
        self.assertNotIn('TRAODOI_REVIEW_PENDING=',output)
        self.assertNotIn('TRAODOI_DECISION=',output)
        self.assertNotIn('TRAODOI_REWORK=',output)
        self.assertEqual('first',task['role'])
        self.assertIn('CHECK_COMMAND chỉ kiểm đầu vào, không lưu',output)
        self.assertIn('được sửa tệp và chạy lại CHECK_COMMAND',output)
        self.assertIn('COMMAND nộp chỉ một lần',output)

    def test_comparison_unlocks_only_after_both_first_findings_and_needs_two_same_digest_confirmations(self):
        self.findings('claude');self.findings('codex')
        for agent in ('claude','codex'):
            task,fields,output=self.packet(agent)
            self.assertEqual('compare',task['role'])
            self.assertIn('peer_findings',output)
            self.submit(fields,'TRAODOI_AUDIT_CONFIRM_ACCEPTED')
        state=audit_state(self.events(),'discussion')
        self.assertEqual(('preparing',1),(state['phase'],state['audit_round']))
        self.start()
        self.findings('claude');self.findings('codex')
        for agent in ('claude','codex'):
            task,fields,output=self.packet(agent)
            self.submit(fields,'TRAODOI_AUDIT_CONFIRM_ACCEPTED')
        self.assertEqual('complete',audit_state(self.events(),'discussion')['phase'])
        self.owner.execute(self.owner.prepare(str(self.project),'test','allow',on=False))
        self.assertEqual('complete',audit_state(self.events(),'discussion')['phase'])

    def test_candidate_change_invalidates_old_confirmation_and_reopens_both_comparison_keys(self):
        self.findings('claude');self.findings('codex')
        old_task,old_fields,_=self.packet('claude')
        self.submit(old_fields,'TRAODOI_AUDIT_CONFIRM_ACCEPTED')
        task,fields,_=self.packet('codex')
        package=copy.deepcopy(audit_state(self.events(),'discussion')['candidate']);package['spec']='Revised candidate'
        Path(fields['TRAODOI_AUDIT_PROPOSAL_CANDIDATE_FILE']).write_text(json.dumps(package),encoding='utf-8')
        self.submit(fields,'TRAODOI_AUDIT_PROPOSAL')
        state=audit_state(self.events(),'discussion')
        self.assertEqual({},state['confirmations'])
        new_task,new_fields,_=self.packet('claude')
        self.assertNotEqual(old_task['task_key'],new_task['task_key'])
        stale=subprocess.run(old_fields['TRAODOI_AUDIT_CONFIRM_ACCEPTED_COMMAND'],shell=os.name!='nt',
            capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertNotEqual(0,stale.returncode)
        self.assertEqual({},audit_state(self.events(),'discussion')['confirmations'])

    def test_unread_or_wrong_role_cannot_submit_even_with_known_command(self):
        task,fields,_=self.packet('claude')
        core._audit_read_file('test',task).unlink()
        prefix='TRAODOI_AUDIT_FINDINGS_CLEAN'
        Path(fields[prefix+'_FILE']).parent.mkdir(parents=True,exist_ok=True)
        Path(fields[prefix+'_FILE']).write_text(BODY,encoding='utf-8')
        Path(fields[prefix+'_SUBMISSION_FILE']).write_text('{"attach":[]}',encoding='utf-8')
        before=copy.deepcopy(self.events())
        result=subprocess.run(fields[prefix+'_CHECK_COMMAND'],shell=os.name!='nt',capture_output=True,
            text=True,encoding='utf-8',timeout=30)
        self.assertNotEqual(0,result.returncode)
        self.assertEqual(before,self.events())
        self.packet('claude')
        with self.assertRaises(SystemExit):self.cli(['audit-discussion','test','--as','claude',
            '--project',str(self.project),'--session',task['session_id'],'--task-key',task['task_key'],
            '--operation','confirm','--choice','accepted','--file',fields[prefix+'_FILE'],
            '--submission-file',fields[prefix+'_SUBMISSION_FILE']])
        self.assertEqual(before,self.events())

    def test_changed_declared_artifact_or_changed_original_request_cannot_be_proposed(self):
        self.findings('claude');self.findings('codex')
        task,fields,_=self.packet('claude')
        prefix='TRAODOI_AUDIT_PROPOSAL'
        artifact=Path(self.temp.name)/'candidate-artifact';artifact.write_bytes(b'current')
        package=copy.deepcopy(audit_state(self.events(),'discussion')['candidate'])
        package['spec']='A new proposed SPEC'
        package['artifacts']={'codex':{'type':'files','files':[dict(path=str(artifact.resolve()),sha256='a'*64)]}}
        Path(fields[prefix+'_FILE']).write_text(BODY,encoding='utf-8')
        Path(fields[prefix+'_SUBMISSION_FILE']).write_text('{"attach":[]}',encoding='utf-8')
        before=copy.deepcopy(self.events())
        wrong_request=copy.deepcopy(package);wrong_request['request']='Substituted owner request'
        wrong_request['artifacts']['codex']['files'][0]['sha256']=hashlib.sha256(artifact.read_bytes()).hexdigest()
        for value in (package,wrong_request):
            Path(fields[prefix+'_CANDIDATE_FILE']).write_text(json.dumps(value),encoding='utf-8')
            # Each CHECK is read-only and never consumes the proposal.
            result=subprocess.run(fields[prefix+'_CHECK_COMMAND'],shell=os.name!='nt',capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(0,result.returncode)
            self.assertEqual(before,self.events())

    def test_findings_and_confirmations_are_visible_as_discussion_without_message_cursor_changes(self):
        before=len(core.fold(self.events())['messages'])
        self.findings('claude');self.findings('codex')
        for agent in ('claude','codex'):
            _,fields,_=self.packet(agent)
            self.submit(fields,'TRAODOI_AUDIT_CONFIRM_ACCEPTED')
        state=core.fold(self.events())
        self.assertEqual(before,len(state['messages']))
        self.assertEqual(2,sum(event['kind']=='audit_confirm' for event in state['timeline']))
        output=io.StringIO()
        with redirect_stdout(output):core.cmd_show(argparse.Namespace(thread='test'))
        self.assertIn('THẢO LUẬN ĐỘC LẬP',output.getvalue())
        self.assertNotIn('(CHỐT #None',output.getvalue())

    def test_legacy_message_origin_values_still_render_without_audit_labels(self):
        for origin in (None,'telegram',[]):
            output=io.StringIO()
            with redirect_stdout(output):core._print_message(dict(kind='message',**{'from':'user'},
                origin=origin,text='Legacy data',round=1))
            self.assertIn('Legacy data',output.getvalue())
            self.assertNotIn('THẢO LUẬN ĐỘC LẬP',output.getvalue())

    def test_partial_or_corrupt_private_read_receipt_cannot_authorize_findings(self):
        task,fields,_=self.packet('claude')
        from traodoi_bridge import write_mapping_atomic
        write_mapping_atomic(core._audit_read_file('test',task),{key:task[key] for key in
            ('task_key','session_id','role','input_digest')})
        prefix='TRAODOI_AUDIT_FINDINGS_CLEAN'
        Path(fields[prefix+'_FILE']).parent.mkdir(parents=True,exist_ok=True)
        Path(fields[prefix+'_FILE']).write_text(BODY,encoding='utf-8')
        Path(fields[prefix+'_SUBMISSION_FILE']).write_text('{"attach":[]}',encoding='utf-8')
        result=subprocess.run(fields[prefix+'_CHECK_COMMAND'],shell=os.name!='nt',capture_output=True,
            text=True,encoding='utf-8',timeout=30)
        self.assertNotEqual(0,result.returncode)

    def test_check_then_save_stores_real_evidence_bytes_and_hash(self):
        _,fields,_=self.packet('claude')
        log=Path(self.temp.name)/'Nhận xét có dấu.log';log.write_bytes(b'actual isolated check output')
        digest=hashlib.sha256(log.read_bytes()).hexdigest()
        self.submit(fields,'TRAODOI_AUDIT_FINDINGS_CLEAN',attach=[str(log)])
        record=audit_state(self.events(),'discussion')['findings']['claude']['attachments'][0]
        self.assertEqual(digest,record['sha256'])
        from traodoi_attachments import resolve_attachment
        log.write_bytes(b'changed original after submission')
        self.assertEqual(b'actual isolated check output',resolve_attachment(self.home,record).read_bytes())

    def test_candidate_artifact_changed_after_proposal_cannot_be_accepted(self):
        self.findings('claude');self.findings('codex')
        _,fields,_=self.packet('claude')
        artifact=Path(self.temp.name)/'candidate-reference';artifact.write_bytes(b'locked candidate')
        package=copy.deepcopy(audit_state(self.events(),'discussion')['candidate'])
        package['spec']='Candidate with a checked artifact'
        package['artifacts']={'codex':{'type':'files','files':[dict(path=str(artifact.resolve()),
            sha256=hashlib.sha256(artifact.read_bytes()).hexdigest())]}}
        Path(fields['TRAODOI_AUDIT_PROPOSAL_CANDIDATE_FILE']).write_text(json.dumps(package),encoding='utf-8')
        self.submit(fields,'TRAODOI_AUDIT_PROPOSAL')
        artifact.write_bytes(b'changed after proposal')
        _,fields,_=self.packet('codex')
        prefix='TRAODOI_AUDIT_CONFIRM_ACCEPTED'
        Path(fields[prefix+'_FILE']).write_text(BODY,encoding='utf-8')
        Path(fields[prefix+'_SUBMISSION_FILE']).write_text('{"attach":[]}',encoding='utf-8')
        result=subprocess.run(fields[prefix+'_CHECK_COMMAND'],shell=os.name!='nt',capture_output=True,
            text=True,encoding='utf-8',timeout=30)
        self.assertNotEqual(0,result.returncode)
        self.assertEqual({},audit_state(self.events(),'discussion')['confirmations'])

    def test_comparison_external_blocker_stays_needs_user_without_fake_acceptance_or_extra_round(self):
        self.findings('claude');self.findings('codex')
        _,fields,_=self.packet('claude')
        self.submit(fields,'TRAODOI_AUDIT_CONFIRM_NEEDS_USER',
            body='KẾT QUẢ: Cần dữ liệu gốc từ chủ.\nBẰNG CHỨNG: Nguồn bắt buộc chưa được cung cấp.\nCÒN VƯỚNG: Chủ cung cấp dữ liệu A để đối chiếu.\n')
        state=audit_state(self.events(),'discussion')
        self.assertEqual(('needs_user',1),(state['phase'],state['audit_round']))
        self.assertIsNone(state['accepted_digest'])
