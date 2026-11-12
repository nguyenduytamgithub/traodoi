"""V5 finite-result export regressions. Synthetic events, no native proof."""
import argparse,contextlib,copy,hashlib,io,tempfile,unittest
from pathlib import Path
import traodoi as core
import traodoi_audit_ui as ui
from traodoi_audit import audit_state,package_digest
from traodoi_owner import OwnerActions


class AuditResultTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name);self.project=self.home/'project';self.project.mkdir()
        old=core.BUS;self.addCleanup(core._set_bus,old);core._set_bus(self.home/'bus')
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        core.cmd_new(argparse.Namespace(title='Isolated result test',sender='user',id='test',max_rounds=None,
            decider=None,debate=False,text='Fixture only',file=None,project=str(self.project),from_gui=True,discussion=False))
        self.owner=OwnerActions(core)
        self.owner.execute(self.owner.prepare(self.project,'test','discussion',body='Original requirement',audit_level=2))
        self.file=self.home/'candidate.txt';self.file.write_bytes(b'candidate bytes')
        self.artifact=dict(type='files',files=[dict(path=str(self.file),sha256=hashlib.sha256(self.file.read_bytes()).hexdigest())])

    def events(self):return core._read_events('test')

    def round(self,number,*,accepted=False):
        state=audit_state(self.events(),'discussion')
        package=dict(request=state['request'],spec='Exact candidate SPEC',artifacts={'codex':self.artifact})
        identity=dict(origin=state['origin'],audit_round=number,attempt_id='fixture-'+str(number),cycle=1)
        core._append(core._thread_path('test'),dict(kind='audit_round',**{'from':'app'},**identity,package=package,
            input_digest=package_digest(package),contexts={agent:dict(session_id=agent+str(number),
                bootstrap_sha256='a'*64,native_transcript_sha256='b'*64) for agent in ('claude','codex')}))
        for agent in ('claude','codex'):
            core._append(core._thread_path('test'),dict(kind='audit_report',**{'from':agent},**identity,session_id=agent+str(number),
                input_digest=package_digest(package),verdict='clean' if accepted else 'issues',text='Unresolved finding '+str(number)))
        exchange=audit_state(self.events(),'discussion').get('policy')=='exchange_v1'
        for agent in ('claude','codex'):
            core._append(core._thread_path('test'),dict(kind='audit_confirm',**{'from':agent},**identity,session_id=agent+str(number),
                **({'exchange_revision':audit_state(self.events(),'discussion')['exchange_revision']} if exchange else {}),
                candidate_digest=package_digest(package),status='accepted' if accepted else 'disputed',text='Fixture comparison'))

    def result(self):
        self.assertTrue(callable(getattr(ui,'discussion_result',None)),'Missing terminal candidate/remaining-issues export')
        return ui.discussion_result(core,'test')

    def test_exchange_unfinished_round_stopped_exports_candidate_and_remaining_findings(self):
        # SPEC V6.5 H: a dispute keeps the round open; an owner Stop is the finite non-complete end.
        self.round(1)
        self.assertEqual('comparing',audit_state(self.events(),'discussion')['phase'])
        self.owner.execute(self.owner.prepare(self.project,'test','audit_stop',audit_scope='discussion'))
        before=copy.deepcopy(self.events());result=self.result()
        self.assertFalse(result['complete'])
        for text in ('CHƯA ĐẠT','Original requirement','Exact candidate SPEC','Unresolved finding 1'):
            self.assertIn(text,result['body'])
        self.assertEqual(before,self.events())

    def test_exhausted_K_exports_candidate_and_remaining_findings_without_acceptance(self):
        # Legacy 4.0.1 owner event without discussion_policy keeps the one-shot fold and can exhaust.
        core._append(core._thread_path('test'),dict(kind='message',**{'from':'user'},owner_intent='discussion',
            text='[THẢO LUẬN]\nOriginal requirement (legacy 4.0.1)',owner_action_id='legacy4011',audit_level=2))
        self.assertIsNone(audit_state(self.events(),'discussion').get('policy'))
        self.round(1);self.round(2)
        before=copy.deepcopy(self.events());result=self.result()
        self.assertFalse(result['complete'])
        for text in ('CHƯA ĐẠT','Original requirement','Exact candidate SPEC','Unresolved finding 2'):
            self.assertIn(text,result['body'])
        state=audit_state(self.events(),'discussion')
        self.assertTrue(package_digest(state['candidate']) in result['body'],'Missing candidate digest')
        self.assertEqual(before,self.events())
        self.assertEqual(result['signature'],self.result()['signature'])

    def test_changed_candidate_bytes_cannot_be_described_as_current_accepted_proof(self):
        self.round(1,accepted=True);self.round(2,accepted=True)
        accepted=self.result();self.assertTrue(accepted['complete'])
        self.file.write_bytes(b'changed after the accepted candidate')
        before=copy.deepcopy(self.events());changed=self.result()
        self.assertFalse(changed['complete']);self.assertIn('CHƯA ĐẠT',changed['body'])
        self.assertNotEqual(accepted['signature'],changed['signature']);self.assertEqual(before,self.events())

    def test_preparation_without_a_packet_does_not_invent_a_candidate(self):
        self.owner.execute(self.owner.prepare(self.project,'test','audit_stop',audit_scope='discussion'))
        self.assertIsNone(self.result())

    def test_restart_with_changed_discussion_artifact_withdraws_completion_without_an_extra_scan(self):
        from traodoi_bridge import RuntimePaths,touch_app
        from traodoi_audit_ui import AuditWorkflow
        self.round(1,accepted=True);self.round(2,accepted=True)
        touch_app(RuntimePaths(Path(core.BUS)),self.project,'test')
        self.file.write_bytes(b'changed after complete')
        result=AuditWorkflow(core,parent_notifier=lambda _:False,recipient_notifier=lambda *args:False).tick(self.project)
        self.assertEqual('artifact_changed',result['discussion']['status'])
        state=audit_state(self.events(),'discussion')
        self.assertIsNone(state['accepted_digest']);self.assertEqual(2,state['audit_round'])


class AuditReportLabels(unittest.TestCase):
    def test_console_and_actual_GUI_formatter_distinguish_scan_from_repair_cycle(self):
        import ast
        event=dict(kind='audit_report',**{'from':'claude'},origin={'kind':'review'},cycle=1,audit_round=2,
            report_type='review',status='done',verdict='pass',decision_index=4,text='Fixture report')
        out=io.StringIO()
        with contextlib.redirect_stdout(out):core._print_report(event)
        self.assertIn('lần rà 2',out.getvalue())
        tree=ast.parse(Path(core.__file__).read_text(encoding='utf-8'))
        view=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='cmd_view')
        handler=next(node for node in view.body if isinstance(node,ast.FunctionDef) and node.name=='event_kind_label')
        env=dict(vars(core));exec(compile(ast.Module(body=[handler],type_ignores=[]),'<GUI report heading>','exec'),env)
        label=env['event_kind_label'](event)
        self.assertIn('LẦN RÀ 2',label);self.assertIn('VÒNG SỬA 1',label)


if __name__=='__main__':unittest.main()
