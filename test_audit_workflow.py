"""Disposable owner events/native fixtures; no native send or installed proof."""
import json,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import test_audit_dispatch as fixtures
import test_audit_wake as wakes
import traodoi as core
from traodoi_audit import audit_state
from traodoi_bridge import read_mapping,write_mapping_atomic


class AuditWorkflowTests(unittest.TestCase):
    setUp=fixtures.AuditDispatchTests.setUp
    events=fixtures.AuditDispatchTests.events
    begin_round=fixtures.AuditDispatchTests.begin_round
    stage=fixtures.AuditDispatchTests.stage
    ready=fixtures.AuditDispatchTests.ready
    codex_ready=wakes.AuditWakeTests.codex_ready

    def flow(self):
        from traodoi_audit_ui import AuditWorkflow
        return AuditWorkflow(core,parent_notifier=lambda _:False,
            recipient_notifier=lambda project,session:False)

    def test_tick_reuses_one_preparation_without_count_or_binding_change(self):
        flow=self.flow();first=flow.tick(self.project)
        record=self.dispatch.manager.read(self.project)
        # SPEC V6.5 C: the label says what preparation waits for (parent has not claimed).
        self.assertEqual('awaiting_parent',first['review']['status'])
        self.assertEqual(0,first['review']['count'])
        self.assertEqual(record,self.dispatch.manager.read(self.project))
        self.assertEqual(first,flow.tick(self.project))
        self.assertEqual(record,self.dispatch.manager.read(self.project))
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_missing_primary_creates_no_deadline_or_reservation_then_can_prepare(self):
        app=read_mapping(self.paths.app_file(self.project));app['claude_session']=None
        write_mapping_atomic(self.paths.app_file(self.project),app)
        self.assertEqual('needs_connection',self.flow().tick(self.project)['review']['status'])
        self.assertFalse(self.dispatch.manager.read(self.project))
        self.paths.app_file(self.project).write_bytes(self.before[0])
        self.assertEqual('awaiting_parent',self.flow().tick(self.project)['review']['status'])

    def test_failed_preparation_stays_failed_across_restart_without_retry(self):
        self.flow().tick(self.project);record=self.dispatch.manager.read(self.project)
        self.dispatch.manager.fail(self.project,record['request_id'],'claude',record['agents']['claude']['attempt_id'],'No send')
        failed=self.dispatch.manager.read(self.project)
        self.assertEqual('failed',self.flow().tick(self.project)['review']['status'])
        self.assertEqual(failed,self.dispatch.manager.read(self.project))
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def uncertain_parent(self):
        record=self.stage();item=record['agents']['claude']
        claim=self.dispatch.claim(self.project,record['request_id'],'claude',
            item['attempt_id'],'primary-claude')
        write_mapping_atomic(claim['result_file'],dict(status='uncertain',session_id=None,
            message='Native card created; awaiting operator Start'))
        self.dispatch.finish(self.project,record['request_id'],'claude',
            item['attempt_id'],'primary-claude')
        return self.dispatch.manager.read(self.project),claim

    def late_native_ready(self,claim):
        # Disposable native-format bytes, not a real Desktop/runtime receipt.
        session='audit-claude-late'
        write_mapping_atomic(claim['ready_file'],dict(claim['identity'],
            session_id=session,bootstrap_received=True))
        native=Path(self.temp.name)/'late-native'
        path=native/'projects/fixture'/(session+'.jsonl');path.parent.mkdir(parents=True)
        row=dict(type='user',sessionId=session,cwd=str(self.project),entrypoint='claude-desktop',
            clientPlatform='desktop_app',timestamp=datetime.now(timezone.utc).isoformat(),
            message=dict(role='user',content=read_mapping(claim['bootstrap_file'])['text']))
        path.write_text(json.dumps(row)+'\n',encoding='utf-8')
        self.enterContext(patch.dict('os.environ',{'CLAUDE_CONFIG_DIR':str(native)}))
        return path,row

    def test_tick_accepts_late_native_READY_after_uncertain_parent_without_resend(self):
        record,claim=self.uncertain_parent()
        # SPEC V6.5 C: a created card awaiting Start is not shown as "unclear".
        self.assertEqual('awaiting_start',self.flow().tick(self.project)['review']['status'])
        self.assertEqual(record,self.dispatch.manager.read(self.project))
        path,row=self.late_native_ready(claim)
        wrong_project=Path(self.temp.name)/'wrong-project';wrong_project.mkdir()
        path.write_text(json.dumps(dict(row,cwd=str(wrong_project)))+'\n',encoding='utf-8')
        answer=self.flow().tick(self.project)['review']
        # SPEC V6.5 I: the verifier reason is kept and shown; nothing else changes.
        self.assertEqual('verifying',answer['status'])
        self.assertIn('Chưa xác minh được phiên Claude: Transcript có nguồn phiên/app/dự án khác.',answer['message'])
        rejected=self.dispatch.manager.read(self.project)
        verify=rejected['agents']['claude']['dispatch'].pop('verify')
        rejected['agents']['claude']['dispatch'].pop('verify_log')
        self.assertEqual('verifier',verify['kind'])
        self.assertEqual(record,rejected)
        path.write_text(json.dumps(row)+'\n',encoding='utf-8')
        answer=self.flow().tick(self.project)['review']
        self.assertEqual(('ready',0),(answer['status'],answer['count']))
        collected=self.dispatch.manager.read(self.project)
        self.assertEqual('audit-claude-late',collected['agents']['claude']['session'])
        self.assertTrue(collected['agents']['claude']['dispatch']['native_proof'])
        for key in ('request_id','created_at','deadline','binding_revision','audit_scope'):
            self.assertEqual(record[key],collected[key])
        before=record['agents']['claude'];after=collected['agents']['claude']
        self.assertEqual(before['attempt_id'],after['attempt_id'])
        for key in ('claimed_at','parent_session','bootstrap_sha256','state'):
            self.assertEqual(before['dispatch'][key],after['dispatch'][key])
        self.assertEqual('uncertain',after['dispatch']['state'])
        self.assertIsNone(self.dispatch.offer(self.project,'claude','primary-claude'))
        self.assertIsNotNone(self.dispatch.prepared(self.project,'test','claude','audit-claude-late'))
        self.assertEqual(answer,self.flow().tick(self.project)['review'])
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_tick_does_not_accept_late_READY_after_uncertain_request_deadline(self):
        record,claim=self.uncertain_parent();self.late_native_ready(claim)
        with patch('traodoi_audit_ui._app_live',return_value=True), \
                patch('traodoi_audit_ui.time.time',return_value=record['deadline']+1), \
                patch('traodoi_launch._clock',side_effect=lambda now=None:record['deadline']+1 if now is None else now):
            self.assertEqual('expired',self.flow().tick(self.project)['review']['status'])
        # SPEC V6.5 C: expiry is persisted (no longer blocks new work) and the late READY is not taken.
        after=self.dispatch.manager.read(self.project)
        self.assertEqual('expired',after['status'])
        self.assertEqual(record['agents'],after['agents'])
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_Stop_cancels_only_unissued_preparation_not_an_assigned_round(self):
        record=self.ready();req=self.owner.prepare(str(self.project),'test','audit_stop',audit_scope='review')
        self.owner.execute(req)
        self.assertEqual('stopped',self.flow().tick(self.project)['review']['status'])
        self.assertEqual('cancelled',self.dispatch.manager.read(self.project)['status'])

    def test_Stop_preserves_already_issued_round_and_secondary_tasks(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1',freeze=True)
        self.dispatch.activate(self.project,'test',offer['task'])
        req=self.owner.prepare(str(self.project),'test','audit_stop',audit_scope='review');self.owner.execute(req)
        self.assertEqual('stopped',self.flow().tick(self.project)['review']['status'])
        self.assertEqual('activated',self.dispatch.manager.read(self.project)['status'])
        self.assertIsNotNone(self.dispatch.current_task(self.project,'claude','audit-claude-1'))

    def test_ready_is_waiting_for_private_read_not_a_counted_scan(self):
        self.codex_ready();flow=self.flow();calls=[]
        flow.recipient_notifier=lambda project,session:calls.append(session)
        answer=flow.tick(self.project)['review']
        self.assertEqual(('ready',0),(answer['status'],answer['count']))
        self.assertEqual(['audit-codex-1'],calls)

    def test_new_work_preparation_is_never_cancelled_by_audit_tick(self):
        self.dispatch.manager.prepare(self.project,'other-new-work','later',['codex'],owner_action_hash='a'*64)
        before=self.dispatch.manager.read(self.project)
        self.assertEqual('busy',self.flow().tick(self.project)['review']['status'])
        self.assertEqual(before,self.dispatch.manager.read(self.project))

    def test_viewing_another_thread_does_not_cancel_the_original_owner_scope(self):
        from traodoi_bridge import touch_app
        self.ready();before=self.dispatch.manager.read(self.project)
        touch_app(self.paths,self.project,'history-view')
        self.assertEqual({},self.flow().tick(self.project))
        self.assertEqual(before,self.dispatch.manager.read(self.project))

    def test_replaced_scope_cancels_unissued_children_before_new_preparation(self):
        old=self.ready()
        req=self.owner.prepare(str(self.project),'test','decision',body='New scope',assignee='Codex',audit_level=2)
        self.owner.execute(req,confirmation=req['confirmation'])
        result=self.flow().tick(self.project)
        self.assertEqual('execution',result['review']['status'])
        self.assertEqual('cancelled',self.dispatch.manager.read(self.project,old['request_id'])['status'])

    def test_completed_review_is_withdrawn_when_its_actual_file_changes_after_restart(self):
        import test_audit_report
        for _ in range(2):
            test_audit_report.AuditReportTests.begin_round(self)
            state=audit_state(self.events(),'review')
            core._append(core._thread_path('test'),dict(kind='audit_report',**{'from':'claude'},
                origin=state['origin'],audit_round=state['audit_round'],attempt_id=state['attempt_id'],
                cycle=state['cycle'],input_digest=state['input_digest'],session_id='claude-round-'+str(state['audit_round']),
                verdict='pass',text='Fixture PASS of exact file'))
        self.assertEqual('complete',self.flow().tick(self.project)['review']['status'])
        self.file.write_bytes(b'changed after accepted source checks')
        self.assertEqual('artifact_changed',self.flow().tick(self.project)['review']['status'])
        state=audit_state(self.events(),'review')
        self.assertEqual(0,state['pass_streak'])
        self.assertEqual(1,len([event for event in self.events() if event.get('kind')=='audit_invalidate']))
