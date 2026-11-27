"""Actual disposable files/native-format fixtures; not real Desktop proof."""
import argparse,copy,hashlib,io,json,os,subprocess,sys,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import test_audit_report as fixtures
from test_launch_dispatch import assert_no_notification_after_deadline
import traodoi as core
import traodoi_bridge as bridge
from traodoi_audit import audit_state


class AuditDispatchTests(unittest.TestCase):
    events=fixtures.AuditReportTests.events
    cli=fixtures.AuditReportTests.cli
    begin_round=lambda self:None
    def setUp(self):
        fixtures.AuditReportTests.setUp(self)
        from traodoi_audit_dispatch import AuditDispatcher
        self.paths=bridge.RuntimePaths(self.home)
        bridge.touch_app(self.paths,self.project,'test')
        for agent in ('claude','codex'):bridge.bind_session(self.paths,agent,self.project,'primary-'+agent)
        self.before=self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()
        self.dispatch=AuditDispatcher(self.paths,core=core)

    def stage(self):return self.dispatch.prepare(self.project,'test','review')

    def ready(self):
        record=self.stage()
        claim=self.dispatch.claim(self.project,record['request_id'],'claude',
            record['agents']['claude']['attempt_id'],'primary-claude')
        session='audit-claude-1'
        bridge.write_mapping_atomic(claim['ready_file'],{**claim['identity'],'session_id':session,'bootstrap_received':True})
        self.native=Path(self.temp.name)/'claude-native'
        path=self.native/'projects/fixture'/(session+'.jsonl');path.parent.mkdir(parents=True)
        row=dict(type='user',sessionId=session,cwd=str(self.project),entrypoint='claude-desktop',
            clientPlatform='desktop_app',timestamp=datetime.now(timezone.utc).isoformat(),
            message=dict(role='user',content=bridge.read_mapping(claim['bootstrap_file'])['text']))
        path.write_text(json.dumps(row)+'\n',encoding='utf-8')
        self.native_path=path
        self.enterContext(patch.dict('os.environ',{'CLAUDE_CONFIG_DIR':str(self.native)}))
        self.dispatch.collect(self.project,record['request_id'],claude_home=self.native)
        return record

    def test_expiry_while_validating_audit_does_not_wake_or_stop_parent(self):
        assert_no_notification_after_deadline(self, self.stage(), 'primary-claude')

    def test_prepare_is_one_durable_original_scope_without_round_or_binding_change(self):
        record=self.stage()
        self.assertEqual('audit',record['purpose'])
        self.assertEqual({'claude'},set(record['agents']))
        self.assertEqual(record,self.stage())
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))
        self.assertIsNone(self.dispatch.offer(self.project,'claude','foreign-primary'))

    def test_status_chat_keeps_review_scope_but_a_new_decision_invalidates_old_claim(self):
        record=self.stage()
        chat=self.owner.prepare(str(self.project),'test','chat',body='Hỏi để biết tiến độ')
        self.assertEqual('saved',self.owner.execute(chat)['status'])
        self.assertIsNotNone(self.dispatch.offer(self.project,'claude','primary-claude'))
        req=self.owner.prepare(str(self.project),'test','decision',body='Thay phạm vi',assignee='Codex',audit_level=2)
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        self.assertIsNone(self.dispatch.offer(self.project,'claude','primary-claude'))
        with self.assertRaises(ValueError):self.dispatch.claim(self.project,record['request_id'],'claude',
            record['agents']['claude']['attempt_id'],'primary-claude')

    def test_failed_or_cancelled_preparation_does_not_automatically_create_an_attempt(self):
        record=self.stage();attempt=record['agents']['claude']['attempt_id']
        self.dispatch.manager.fail(self.project,record['request_id'],'claude',attempt,'No native send')
        self.assertEqual('failed',self.stage()['status'])
        self.dispatch.manager.cancel(self.project,record['request_id'])
        self.assertEqual('cancelled',self.stage()['status'])
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_read_offer_requires_native_READY_and_contains_no_old_peer_conclusions(self):
        record=self.stage()
        self.assertIsNone(self.dispatch.prepared(self.project,'test','claude','audit-claude-1'))
        record=self.ready()
        core._append(core._thread_path('test'),dict(kind='message',**{'from':'codex'},text='SECRET_PEER_CONCLUSION'))
        offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        self.assertIsNotNone(offer)
        self.assertNotIn('SECRET_PEER_CONCLUSION',json.dumps(offer))
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_private_output_failure_does_not_count_and_success_commits_once(self):
        record=self.ready()
        offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        arguments=core.build_parser().parse_args(['audit-read','test','--as','claude',
            '--project',str(self.project),'--session','audit-claude-1','--task-key',offer['task']['task_key']])
        with patch.dict('os.environ',{'CLAUDE_CONFIG_DIR':str(self.native)}):
            with self.assertRaises(BrokenPipeError):
                core.cmd_audit_read(arguments,writer=lambda _:(_ for _ in ()).throw(BrokenPipeError()))
            self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])
            self.assertFalse((self.home/'audit_receipts').exists())
            core.cmd_audit_read(arguments,writer=lambda _:None)
            self.assertEqual(1,audit_state(self.events(),'review')['audit_round'])
            self.assertEqual('activated',self.dispatch.manager.read(self.project)['status'])
            core.cmd_audit_read(arguments,writer=lambda _:None)
        self.assertEqual(1,len([e for e in self.events() if e.get('kind')=='audit_round']))
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_stop_replacement_or_changed_artifact_rejects_original_offer(self):
        record=self.stage()
        self.file.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.dispatch.claim(self.project,record['request_id'],'claude',
            record['agents']['claude']['attempt_id'],'primary-claude')
        self.file.write_bytes(b'fixture bytes')
        current=audit_state(self.events(),'review')
        req=self.owner.prepare(str(self.project),'test','audit_stop',audit_scope='review')
        self.assertEqual('saved',self.owner.execute(req)['status'])
        self.assertIsNone(self.dispatch.offer(self.project,'claude','primary-claude'))
        with self.assertRaises(ValueError):self.stage()

    def test_failed_private_output_keeps_frozen_proof_while_native_transcript_grows(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        args=core.build_parser().parse_args(['audit-read','test','--as','claude','--project',str(self.project),
            '--session','audit-claude-1','--task-key',offer['task']['task_key']])
        with self.assertRaises(BrokenPipeError):core.cmd_audit_read(args,writer=lambda _:(_ for _ in ()).throw(BrokenPipeError()))
        frozen=self.dispatch._round_file(offer['task']['attempt_id']).read_bytes()
        row=dict(type='assistant',sessionId='audit-claude-1',cwd=str(self.project),entrypoint='claude-desktop',
            message=dict(role='assistant',content='The scoped read output failed.'))
        with self.native_path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row)+'\n')
        core.cmd_audit_read(args,writer=lambda _:None)
        self.assertEqual(1,audit_state(self.events(),'review')['audit_round'])
        self.assertEqual(frozen,self.dispatch._round_file(offer['task']['attempt_id']).read_bytes())

    def test_frozen_snapshot_never_hides_later_foreign_user_input(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        args=core.build_parser().parse_args(['audit-read','test','--as','claude','--project',str(self.project),
            '--session','audit-claude-1','--task-key',offer['task']['task_key']])
        with self.assertRaises(BrokenPipeError):core.cmd_audit_read(args,writer=lambda _:(_ for _ in ()).throw(BrokenPipeError()))
        row=dict(type='user',sessionId='audit-claude-1',cwd=str(self.project),entrypoint='claude-desktop',
            message=dict(role='user',content='Foreign peer conclusion'))
        with self.native_path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row)+'\n')
        with self.assertRaises(SystemExit):core.cmd_audit_read(args,writer=lambda _:None)
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_crash_after_round_append_reconciles_marker_without_resend_or_freshness_replay(self):
        record=self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1',freeze=True)
        with patch.object(self.dispatch.manager,'_save',side_effect=OSError('crash after append')):
            with self.assertRaises(OSError):self.dispatch.activate(self.project,'test',offer['task'])
        self.assertEqual(1,audit_state(self.events(),'review')['audit_round'])
        self.native_path.write_text(self.native_path.read_text()+'{"type":"user","message":{"content":"intentional audit input"}}\n')
        self.dispatch.activate(self.project,'test',offer['task'])
        self.assertEqual('activated',self.dispatch.manager.read(self.project)['status'])
        self.assertEqual(1,len([e for e in self.events() if e.get('kind')=='audit_round']))

    def test_new_native_input_before_first_private_read_rejects_stale_READY(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        with self.native_path.open('a',encoding='utf-8') as handle:
            handle.write(json.dumps(dict(type='user',message=dict(role='user',content='unrelated input')))+'\n')
        arguments=core.build_parser().parse_args(['audit-read','test','--as','claude',
            '--project',str(self.project),'--session','audit-claude-1','--task-key',offer['task']['task_key']])
        output=[]
        with self.assertRaises(SystemExit):core.cmd_audit_read(arguments,writer=output.append)
        self.assertEqual([],output)
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_forged_recipient_cannot_activate_a_prepared_real_native_context(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1',freeze=True)
        wrong=copy.deepcopy(offer['task']);wrong['session_id']='foreign-session'
        with self.assertRaises(ValueError):self.dispatch.activate(self.project,'test',wrong)
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_corrupt_descriptor_never_falls_back_to_new_work(self):
        record=self.stage();path=self.dispatch.descriptor_file(record['request_id'])
        value=bridge.read_mapping(path);value['package']['spec']='different'
        bridge.write_mapping_atomic(path,value)
        with self.assertRaises((ValueError,bridge.InvalidStateError)):self.dispatch.claim(self.project,record['request_id'],'claude',
            record['agents']['claude']['attempt_id'],'primary-claude')
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def join_text(self,agent='claude'):
        output=[]
        self.assertEqual(0,core.main(['--home',str(self.home),'join','--as',agent,'--project',str(self.project),
            '--session','primary-'+agent],output_writer=output.append))
        return ''.join(output)

    def status_lines(self,text):
        return [line.split('=',1)[1] for line in text.splitlines() if line.startswith('TRAODOI_AUDIT_STATUS=')]

    def test_join_shows_current_audit_status_then_expiry(self):
        # 4.0.7 P3: every reader sees the real audit state, not only the GUI.
        record=self.stage()
        lines=self.status_lines(self.join_text())
        self.assertEqual(1,len(lines),lines)
        self.assertIn('Rà CHỐT · mức N',lines[0])
        self.assertIn('đạt liên tiếp 0/2',lines[0])
        self.assertIn('Chờ phiên chính nhận yêu cầu mở phiên',lines[0])
        record['deadline']=record['created_at']+0.001
        bridge.write_mapping_atomic(self.dispatch.manager.request_file(self.project,record['request_id']),record)
        lines=self.status_lines(self.join_text())
        self.assertEqual(1,len(lines),lines)
        self.assertIn('Hết hạn chuẩn bị; chưa rà',lines[0])
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_a_replaced_decision_stops_peek_and_reminder_before_tick_cleans_it(self):
        # Codex 09:03 #1: offer() refused the superseded scope but peek_due still answered.
        self.stage()
        req=self.owner.prepare(str(self.project),'test','decision',body='Thay phạm vi',assignee='Codex',audit_level=2)
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        self.assertIsNone(self.dispatch.offer(self.project,'claude','primary-claude'))
        self.assertIsNone(self.dispatch.peek_due(self.project,'claude','primary-claude'))
        self.assertIsNone(self.dispatch.peek_offer(self.project,'claude','primary-claude'))
        payload=dict(hook_event_name='PreToolUse',cwd=str(self.project),session_id='primary-claude',
                     tool_name='Bash',tool_input={'command':'echo busy'})
        out=io.StringIO()
        with patch.object(core.sys,'stdin',io.StringIO(json.dumps(payload))),patch('sys.stdout',out):
            self.assertEqual(0,core.cmd_hook(argparse.Namespace(timeout=60,listen=False)))
        self.assertEqual('',out.getvalue())

    def test_preparing_status_names_which_agent_is_still_awaited(self):
        # Codex 08:46 #3: #286 showed one label while only Claude was missing.
        req=self.owner.prepare(str(self.project),'test','discussion',body='Rà phạm vi vá',audit_level=2)
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        record=self.dispatch.prepare(self.project,'test','discussion')
        self.assertEqual({'claude','codex'},set(record['agents']))
        path=self.dispatch.manager.request_file(self.project,record['request_id'])
        for ready,waiting in (('codex','claude'),('claude','codex')):
            with self.subTest(ready=ready):
                value=bridge.read_mapping(path)
                value['agents'][ready].update(status='ready',session='audit-'+ready+'-1')
                value['agents'][waiting].update(status='pending',session=None)
                value['status']='pending'
                bridge.write_mapping_atomic(path,value)
                line=next(text for text in self.status_lines(self.join_text()) if 'Thảo luận' in text)
                self.assertIn(waiting.title()+': Chờ phiên chính nhận yêu cầu mở phiên',line)
                self.assertIn(ready.title()+': đã READY',line)

    def test_consensus_before_any_audit_round_warns_after_the_saved_receipt(self):
        # 4.0.7 P3: #286 consensus looked final while its level-2 audit had 0 rounds.
        req=self.owner.prepare(str(self.project),'test','discussion',body='Rà phạm vi vá',audit_level=2)
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        through=len(core.fold(self.events())['messages'])
        self.cli(['post','test','--from','claude','--reply-through',str(through),'--session','primary-claude',
            '--text','Phân tích độc lập trước đồng thuận.'])
        through=len(core.fold(self.events())['messages'])
        text=('[ĐỒNG THUẬN]\nCHỐT: Giữ phạm vi.\nBẰNG CHỨNG: Đã đọc mã.\nĐÃ LOẠI: Không.\n'
              'CHƯA CHẮC: Không.\nCHỦ DỰ ÁN CẦN LÀM: Duyệt.\n')
        output=self.cli(['post','test','--from','codex','--reply-through',str(through),'--agree',
            '--session','primary-codex','--text',text])
        self.assertIn('TRAODOI_POST_SAVED',output)
        warning=[line for line in output.splitlines() if line.startswith('TRAODOI_AUDIT_WARNING=')]
        self.assertEqual(1,len(warning),output)
        self.assertIn('mức 2',warning[0])
        self.assertIn('0/2',warning[0])
        self.assertLess(output.index('TRAODOI_POST_SAVED'),output.index('TRAODOI_AUDIT_WARNING='))

    def test_core_parent_offer_and_claim_route_typed_audit_without_publishing(self):
        record=self.stage()
        args=argparse.Namespace(agent='claude',session='primary-claude',project=str(self.project))
        output=core._desktop_launch_offer(args,str(self.project))
        self.assertIn('TRAODOI_DESKTOP_LAUNCH_PURPOSE=audit',output)
        output=self.cli(['desktop-claim','--as','claude','--project',str(self.project),'--session','primary-claude',
            '--request-id',record['request_id'],'--attempt-id',record['agents']['claude']['attempt_id']])
        self.assertIn('TRAODOI_DESKTOP_LAUNCH_CLAIMED=',output)
        bootstrap=bridge.read_mapping(self.dispatch._files(self.project,record['request_id'],'claude',
            record['agents']['claude']['attempt_id'])['bootstrap_file'])['text']
        self.assertIn('audit-read',bootstrap)
        self.assertNotIn('TRAODOI_DECISION=',bootstrap)
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_generated_private_read_then_check_and_report_use_actual_temp_storage(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        args=argparse.Namespace(agent='claude',session='audit-claude-1',project=str(self.project),
            command_prefix=[sys.executable,str(Path(core.__file__).resolve())])
        command=core._audit_read_command(args,'test',offer['task'])
        result=subprocess.run(command,shell=os.name!='nt',capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(0,result.returncode,result.stdout+result.stderr)
        fields=dict(line.split('=',1) for line in result.stdout.splitlines() if line.startswith('TRAODOI_'))
        self.assertIn('TRAODOI_AUDIT_READ_SAVED',fields)
        Path(fields['TRAODOI_REVIEW_FILE']).write_text(fixtures.BODY,encoding='utf-8')
        Path(fields['TRAODOI_REVIEW_SUBMISSION_FILE']).write_bytes(self.submission.read_bytes())
        for name,receipt in (('TRAODOI_REVIEW_CHECK_COMMAND','TRAODOI_REPORT_CHECKED'),
                ('TRAODOI_REVIEW_COMMAND','TRAODOI_REPORT_SAVED')):
            checked=subprocess.run(fields[name],shell=os.name!='nt',capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(0,checked.returncode,checked.stdout+checked.stderr)
            self.assertIn(receipt,checked.stdout)
        self.assertEqual('preparing',audit_state(self.events(),'review')['phase'])
        self.assertEqual(1,audit_state(self.events(),'review')['audit_round'])

    def test_wrong_private_key_cannot_freeze_a_prepared_packet(self):
        record=self.ready()
        arguments=core.build_parser().parse_args(['audit-read','test','--as','claude',
            '--project',str(self.project),'--session','audit-claude-1','--task-key','d'*64])
        with self.assertRaises(SystemExit):core.cmd_audit_read(arguments,writer=lambda _:None)
        self.assertFalse(self.dispatch._round_file(record['request_id']).exists())

    def test_both_recipients_read_one_counted_round_with_private_first_findings(self):
        req=self.owner.prepare(str(self.project),'test','decision',body='Review common map',assignee='Cả hai',audit_level=2)
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        index=len(core.fold(self.events())['messages'])
        for who in ('claude','codex'):
            core._append(core._thread_path('test'),dict(kind='report',**{'from':who},decision_index=index,
                cycle=1,report_type='execution',status='done',artifacts={who:self.artifact}))
        record=self.ready()
        self.assertIsNone(self.dispatch.prepared(self.project,'test','claude','audit-claude-1'))
        claim=self.dispatch.claim(self.project,record['request_id'],'codex',
            record['agents']['codex']['attempt_id'],'primary-codex')
        import test_launch_dispatch
        home=test_launch_dispatch.LaunchDispatchTests.native(self,claim,parent='primary-codex',session='audit-codex-1')
        self.enterContext(patch.dict('os.environ',{'CODEX_HOME':str(home)}))
        bridge.write_mapping_atomic(claim['ready_file'],{**claim['identity'],'session_id':'audit-codex-1','bootstrap_received':True})
        self.dispatch.collect(self.project,record['request_id'])
        for who in ('claude','codex'):
            if who=='claude':task=self.dispatch.prepared(self.project,'test',who,'audit-'+who+'-1')['task']
            else:
                from traodoi_audit import audit_task
                task=audit_task(audit_state(self.events(),'review'),who,'audit-'+who+'-1')
            arguments=core.build_parser().parse_args(['audit-read','test','--as',who,'--project',str(self.project),
                '--session',task['session_id'],'--task-key',task['task_key']])
            output=[];core.cmd_audit_read(arguments,writer=output.append)
            self.assertNotIn('PRIVATE_FIRST_FINDING',output[0])
            if who=='claude':
                core._append(core._thread_path('test'),dict(kind='audit_report',**{'from':'claude'},origin=task['origin'],
                    audit_round=1,attempt_id=task['attempt_id'],cycle=1,session_id=task['session_id'],
                    input_digest=task['input_digest'],verdict='pass',text='PRIVATE_FIRST_FINDING'))
        self.assertEqual(1,len([e for e in self.events() if e.get('kind')=='audit_round']))
