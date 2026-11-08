"""Per-task audit wakes reuse the exclusive listener, never ordinary cursors."""
import argparse,base64,io,json,os,re,unittest
from pathlib import Path
from unittest.mock import patch
import test_audit_dispatch as fixtures
import test_launch_claude_wait as listeners
import traodoi as core
import traodoi_bridge as bridge


class AuditWakeTests(unittest.TestCase):
    setUp=fixtures.AuditDispatchTests.setUp
    events=fixtures.AuditDispatchTests.events
    begin_round=fixtures.AuditDispatchTests.begin_round
    stage=fixtures.AuditDispatchTests.stage
    ready=fixtures.AuditDispatchTests.ready
    stop=listeners.ClaudeLaunchWaitTests.stop
    later=listeners.ClaudeLaunchWaitTests.later

    def test_task_wake_is_typed_compact_private_and_once_across_restart(self):
        self.ready();wake=self.dispatch.take_wake(self.project,'claude','audit-claude-1')
        self.assertIsInstance(wake,bridge.AuditWake)
        self.assertLess(len(wake.bubble),600)
        self.assertIn('audit-read',wake.bubble)
        path=Path(json.loads(re.search(r'(".*")',wake.bubble)[1]))
        instructions=path.read_text(encoding='utf-8')
        self.assertIn('TRAODOI_AUDIT_READ_COMMAND=',instructions)
        if os.name=='nt':
            fields=dict(line.split('=',1) for line in instructions.splitlines() if line.startswith('TRAODOI_'))
            self.assertEqual(base64.b64decode(fields['TRAODOI_AUDIT_READ_COMMAND'].rsplit(' ',1)[-1]).decode('utf-16le'),
                fields['TRAODOI_AUDIT_READ_POWERSHELL_COMMAND'])
            self.assertIn('không Get-Content/Invoke-Expression',instructions)
            self.assertNotIn('Lấy nguyên dòng TRAODOI_AUDIT_READ_COMMAND',instructions)
            self.assertIn('TRAODOI_AUDIT_READ_POWERSHELL_COMMAND',instructions.splitlines()[1])
            self.assertLess(instructions.index('TRAODOI_AUDIT_READ_POWERSHELL_COMMAND='),
                instructions.index('TRAODOI_AUDIT_READ_COMMAND='))
        self.assertIn('không gõ lại',instructions)
        self.assertIn('chưa gọi audit-read',instructions)
        self.assertNotIn('TRAODOI_DECISION=',instructions)
        self.assertNotIn('Review exactly this file',instructions)
        from traodoi_audit_dispatch import AuditDispatcher
        self.assertIsNone(AuditDispatcher(self.paths,core=core).take_wake(self.project,'claude','audit-claude-1'))
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_already_read_packet_and_foreign_recipient_do_not_get_a_wake(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1')
        args=core.build_parser().parse_args(['audit-read','test','--as','claude','--project',str(self.project),
            '--session','audit-claude-1','--task-key',offer['task']['task_key']])
        core.cmd_audit_read(args,writer=lambda _:None)
        self.assertIsNone(self.dispatch.take_wake(self.project,'claude','audit-claude-1'))
        self.assertIsNone(self.dispatch.take_wake(self.project,'codex','audit-claude-1'))
        self.assertIsNone(self.dispatch.take_wake(self.project,'claude','primary-claude'))

    def test_instruction_storage_failure_precedes_notification_receipt(self):
        self.ready()
        with patch('traodoi_bridge.os.replace',side_effect=OSError('storage unavailable')):
            with self.assertRaises(OSError):self.dispatch.take_wake(self.project,'claude','audit-claude-1')
        self.assertFalse(list((self.home/'audit_receipts').glob('*.notify.json')))

    def test_exclusive_listener_can_return_typed_audit_without_changing_normal_ownership(self):
        self.ready()
        result=bridge.wait_for_unread(self.paths,self.project,'audit-claude-1',timeout=.1,interval=.01,
            exclusive=True,audit_pending=lambda:self.dispatch.take_wake(self.project,'claude','audit-claude-1'))
        self.assertIsInstance(result,bridge.AuditWake)
        self.assertIsNone(bridge.active_channel(self.paths,'claude',self.project,'audit-claude-1'))

    def test_second_listener_cannot_claim_or_notify_the_same_task(self):
        self.ready();holder=bridge.session_lock(self.paths,'audit-claude-1')
        self.assertIsNotNone(holder)
        try:
            result=bridge.wait_for_unread(self.paths,self.project,'audit-claude-1',timeout=.01,exclusive=True,
                audit_pending=lambda:(_ for _ in ()).throw(AssertionError('duplicate listener notified')))
            self.assertFalse(result)
        finally:holder.close()

    def test_actual_Stop_renders_only_the_scoped_compact_wake(self):
        self.ready();code,error=self.stop('audit-claude-1')
        self.assertEqual(2,code)
        self.assertIn('[TRAODOI_WAKE]',error)
        self.assertIn('audit-read',error)
        self.assertNotIn(' join --as claude',error)
        self.assertFalse(self.paths.claude_wake_file(self.project).exists())
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_child_listener_stays_until_late_native_collection_then_scoped_wakes(self):
        self.ready();record=self.dispatch.manager.read(self.project)
        item=record['agents']['claude']
        item.update(status='pending',session=None);item['dispatch'].pop('native_proof')
        self.dispatch.manager._save(self.project,record)
        timer=self.later(lambda:self.dispatch.collect(self.project,record['request_id']),delay=.15)
        code,error=self.stop('audit-claude-1');timer.join()
        self.assertEqual([],self.action_errors)
        self.assertEqual(2,code)
        self.assertIn('audit-read',error)
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_owner_Stop_keeps_assigned_round_and_prevents_new_scans(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1',freeze=True)
        self.dispatch.activate(self.project,'test',offer['task'])
        stop=self.owner.prepare(str(self.project),'test','audit_stop',audit_scope='review')
        self.assertEqual('saved',self.owner.execute(stop)['status'])
        self.assertIsNotNone(self.dispatch.take_wake(self.project,'claude','audit-claude-1'))
        args=core.build_parser().parse_args(['audit-read','test','--as','claude','--project',str(self.project),
            '--session','audit-claude-1','--task-key',offer['task']['task_key']])
        core.cmd_audit_read(args,writer=lambda _:None)
        import test_audit_report
        self.task=offer['task']
        test_audit_report.AuditReportTests.cli(self,test_audit_report.AuditReportTests.arguments(self))
        from traodoi_audit import audit_state
        state=audit_state(self.events(),'review')
        self.assertEqual(('stopped',1),(state['phase'],state['audit_round']))
        with self.assertRaises(ValueError):self.stage()

    def codex_ready(self):
        req=self.owner.prepare(str(self.project),'test','decision',body='Codex reviewer',assignee='Claude',audit_level=2)
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        index=len(core.fold(self.events())['messages'])
        core._append(core._thread_path('test'),dict(kind='report',**{'from':'claude'},decision_index=index,
            cycle=1,report_type='execution',status='done',artifacts={'claude':self.artifact}))
        record=self.stage()
        claim=self.dispatch.claim(self.project,record['request_id'],'codex',
            record['agents']['codex']['attempt_id'],'primary-codex')
        import test_launch_dispatch
        home=test_launch_dispatch.LaunchDispatchTests.native(self,claim,parent='primary-codex',session='audit-codex-1')
        self.enterContext(patch.dict('os.environ',{'CODEX_HOME':str(home)}))
        bridge.write_mapping_atomic(claim['ready_file'],{**claim['identity'],'session_id':'audit-codex-1','bootstrap_received':True})
        self.dispatch.collect(self.project,record['request_id'])

    def test_codex_queue_uses_exact_secondary_once_and_never_counts_delivery(self):
        self.codex_ready();calls=[]
        self.assertTrue(self.dispatch.queue_recipient(self.project,'audit-codex-1',executable='codex-fixture',
            runner=lambda args,**kwargs:calls.append(args)))
        self.assertEqual(['codex-fixture','queue','--thread','audit-codex-1'],calls[0][:4])
        self.assertLess(len(calls[0][-1]),600)
        self.assertFalse(self.dispatch.queue_recipient(self.project,'audit-codex-1',executable='codex-fixture',
            runner=lambda *args,**kwargs:(_ for _ in ()).throw(AssertionError('duplicate queue'))))
        from traodoi_audit import audit_state
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_uncertain_or_failed_queue_never_automatically_retries(self):
        self.codex_ready()
        def fail(*args,**kwargs):raise OSError('queue failed')
        self.assertFalse(self.dispatch.queue_recipient(self.project,'audit-codex-1',executable='codex-fixture',runner=fail))
        record=self.dispatch.manager.read(self.project)
        self.assertIn('audit_queue_error',record['agents']['codex']['dispatch'])
        from traodoi_audit_ui import AuditWorkflow,audit_snapshot
        flow=AuditWorkflow(core,parent_notifier=lambda _:False,recipient_notifier=lambda *args:False)
        self.assertEqual('notification_failed',flow.tick(self.project)['review']['status'])
        self.assertEqual('notification_failed',audit_snapshot(core,self.project,self.events())['review']['status'])
        self.assertFalse(self.dispatch.queue_recipient(self.project,'audit-codex-1',executable='codex-fixture',
            runner=lambda *args,**kwargs:(_ for _ in ()).throw(AssertionError('retry'))))

    def read_notified(self,agent,session):
        offer=self.dispatch.current_task(self.project,agent,session)
        args=core.build_parser().parse_args(['audit-read','test','--as',agent,'--project',str(self.project),
            '--session',session,'--task-key',offer['task']['task_key']])
        core.cmd_audit_read(args,writer=lambda _:None)
        from traodoi_audit import audit_state
        self.assertEqual(1,audit_state(self.events(),'review')['audit_round'])

    def test_codex_queued_native_software_input_does_not_invalidate_first_read(self):
        self.codex_ready();calls=[]
        self.dispatch.queue_recipient(self.project,'audit-codex-1',executable='fixture',
            runner=lambda args,**kwargs:calls.append(args))
        path=next((Path(self.temp.name)/'native/sessions').glob('*/*/*/*.jsonl'))
        row=dict(type='response_item',payload=dict(type='message',role='user',
            content=[dict(type='input_text',text=calls[0][-1])],
            internal_chat_message_metadata_passthrough=dict(content_item_kinds=['user.text'])))
        with path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row)+'\n')
        self.read_notified('codex','audit-codex-1')

    def test_claude_native_Stop_feedback_does_not_invalidate_first_read(self):
        self.ready();wake=self.dispatch.take_wake(self.project,'claude','audit-claude-1')
        row=json.loads(self.native_path.read_text(encoding='utf-8'))
        row.update(origin=dict(kind='task-notification',producer='session-task'),promptSource='system',
            turnOrigin='task_notification',queueSkipAttachments=True)
        row['message']['content']=('<task-notification>\n<summary>Stop hook feedback</summary>\n'
            '</task-notification>\n<system-reminder>\nStop hook blocking error from command "Stop": '
            +wake.bubble+'\r\n\n</system-reminder>')
        with self.native_path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row)+'\n')
        self.read_notified('claude','audit-claude-1')

    def test_modified_notification_receipt_cannot_allow_foreign_native_input(self):
        self.ready();wake=self.dispatch.take_wake(self.project,'claude','audit-claude-1')
        path=next((self.home/'audit_receipts').glob('*.notify.json'))
        value=bridge.read_mapping(path);value['bubble']=wake.bubble+' peer conclusion'
        bridge.write_mapping_atomic(path,value)
        with self.assertRaises(bridge.InvalidStateError):
            self.dispatch.collect(self.project,self.dispatch.manager.read(self.project)['request_id'])
        from traodoi_audit import audit_state
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def _cross_launcher_private_read(self,writer_name,reader_name):
        """A real persisted notification must survive the packaged GUI/CLI boundary."""
        self.ready()
        with patch.object(core.sys,'argv',[str(self.home/'runtime'/writer_name)]):
            wake=self.dispatch.take_wake(self.project,'claude','audit-claude-1')
        notification=next((self.home/'audit_receipts').glob('*.notify.json'))
        before=notification.read_bytes()
        row=json.loads(self.native_path.read_text(encoding='utf-8'))
        row.update(origin=dict(kind='task-notification',producer='session-task'),promptSource='system',
            turnOrigin='task_notification',queueSkipAttachments=True)
        row['message']['content']=('<task-notification>\n<summary>Stop hook feedback</summary>\n'
            '</task-notification>\n<system-reminder>\nStop hook blocking error from command "Stop": '
            +wake.bubble+'\r\n\n</system-reminder>')
        with self.native_path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row)+'\n')
        with patch.object(core.sys,'argv',[str(self.home/'runtime'/reader_name)]):
            self.read_notified('claude','audit-claude-1')
            self.assertIsNone(self.dispatch.take_wake(self.project,'claude','audit-claude-1'))
        self.assertEqual(before,notification.read_bytes())
        self.assertEqual(1,len(list((self.home/'audit_receipts').glob('*.read.json'))))
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_gui_notification_can_be_collected_and_privately_read_by_cli(self):
        self._cross_launcher_private_read('TraoDoi-GUI.exe','TraoDoi.exe')

    def test_cli_notification_can_be_collected_and_privately_read_by_gui(self):
        self._cross_launcher_private_read('TraoDoi.exe','TraoDoi-GUI.exe')
