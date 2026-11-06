"""Frozen round reports in disposable storage; no native context is fabricated as proof."""
import argparse,copy,hashlib,io,json,os,subprocess,sys,unittest
from contextlib import redirect_stdout,redirect_stderr
from pathlib import Path
import test_owner_actions as fixtures
import traodoi as core
import traodoi_bridge as bridge
from traodoi_audit import audit_state,audit_task,package_digest
from traodoi_review import iterative_state
from traodoi_review_contract import artifact_digest

BODY=('KẾT QUẢ: Đã tự kiểm artifact fixture.\nBẰNG CHỨNG: Đọc bytes và so hash.\n'
      'CÒN VƯỚNG: Không còn trong phạm vi nguồn cô lập.\nTỰ KIỂM: Đọc tệp fixture đúng hash.\n'
      'PHẢN VÍ DỤ: Xét tệp hỏng và đổi bytes giữa lúc đọc/nộp; không có môi trường đích thật.\n'
      'CHƯA CHỨNG MINH: Đây là test protocol cô lập, không chứng minh Desktop/runtime/cài đặt.\n')

class AuditReportTests(unittest.TestCase):
    events=fixtures.OwnerActionTests.events
    def setUp(self):
        fixtures.OwnerActionTests.setUp(self)
        self.file=Path(self.temp.name).resolve()/'artifact.txt';self.file.write_bytes(b'fixture bytes')
        self.artifact={'type':'files','files':[{'path':str(self.file),'sha256':hashlib.sha256(self.file.read_bytes()).hexdigest()}]}
        req=self.owner.prepare(str(self.project),'test','decision',body='Review exactly this file',
            assignee='Codex',audit_level='N')
        self.assertEqual('saved',self.owner.execute(req,confirmation=req['confirmation'])['status'])
        self.index=len(core.fold(self.events())['messages'])
        core._append(core._thread_path('test'),dict(kind='report',**{'from':'codex'},
            decision_index=self.index,cycle=1,report_type='execution',status='done',artifacts={'codex':self.artifact}))
        self.log=Path(self.temp.name)/'reviewer-check.log'
        self.log.write_text('Read fixture bytes and checked SHA256 '+hashlib.sha256(self.file.read_bytes()).hexdigest()+'\n',encoding='utf-8')
        self.body=Path(self.temp.name)/'review.txt';self.body.write_text(BODY,encoding='utf-8')
        self.submission=Path(self.temp.name)/'review.json'
        self.submission.write_text(json.dumps(dict(artifacts={'codex':self.artifact},
            verification_level='co_lap',attach=[str(self.log)])),encoding='utf-8')
        self.begin_round()

    def begin_round(self):
        state=audit_state(self.events(),'review');n=state['audit_round']+1
        package=dict(request=state['request'],spec=state['request'],artifacts=state['artifacts'])
        core._append(core._thread_path('test'),dict(kind='audit_round',**{'from':'app'},origin=state['origin'],
            audit_round=n,attempt_id='round-'+str(n),cycle=state['cycle'],package=package,
            input_digest=package_digest(package),contexts={'claude':dict(session_id='claude-round-'+str(n),
                bootstrap_sha256='a'*64,native_transcript_sha256='b'*64)}))
        self.task=audit_task(audit_state(self.events(),'review'),'claude','claude-round-'+str(n))
        self.assertIsNotNone(self.task)

    def arguments(self):
        t=self.task
        return ['report','test','--from','claude','--decision-index',str(self.index),
            '--review','--cycle','1','--status','done','--verdict','pass','--file',str(self.body),
            '--submission-file',str(self.submission),'--artifact-digest',artifact_digest({'codex':self.artifact}),
            '--audit-round',str(t['audit_round']),'--audit-attempt',t['attempt_id'],
            '--audit-origin',t['origin']['owner_digest'],'--audit-input-digest',t['input_digest'],
            '--session',t['session_id']]

    def cli(self,arguments):
        out,err=io.StringIO(),io.StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            if arguments[0]=='report' and not getattr(self,'unread',False):
                AuditReportTests.receive_packet(self)
            self.assertEqual(0,core.main(['--home',str(self.home),*arguments]))
        return out.getvalue()+err.getvalue()

    def receive_packet(self):
        core.cmd_audit_read(core.build_parser().parse_args(['audit-read','test','--as','claude',
            '--project',str(self.project),'--session',self.task['session_id'],'--task-key',self.task['task_key']]),writer=lambda _:None)

    def test_report_requires_the_complete_own_private_read_receipt(self):
        self.unread=True
        with self.assertRaises(SystemExit):self.cli(self.arguments())
        self.receive_packet()
        path=core._audit_read_file('test',self.task);before=path.read_bytes()
        receipt=bridge.read_mapping(path);receipt['input_digest']='f'*64
        bridge.write_mapping_atomic(path,receipt)
        with self.assertRaises(SystemExit):self.cli(self.arguments())
        path.write_bytes(before)
        self.assertIn('TRAODOI_REPORT_SAVED',self.cli(self.arguments()))

    def test_two_real_report_slots_same_cycle_are_distinct_independent_rounds(self):
        first=self.arguments();output=self.cli(first)
        self.assertIn('TRAODOI_REPORT_SAVED',output);self.assertIn('audit_round=1',output)
        self.assertEqual('audit_preparing',iterative_state(self.events())['phase'])
        before=len(self.events())
        with self.assertRaises(SystemExit):self.cli(first)
        self.assertEqual(before,len(self.events()))
        self.begin_round();self.assertIn('audit_round=2',self.cli(self.arguments()))
        self.assertEqual('complete',iterative_state(self.events())['phase'])
        reports=[e for e in self.events() if e['kind']=='audit_report']
        self.assertEqual([(1,1),(2,1)],[(e['audit_round'],e['cycle']) for e in reports])

    def test_foreign_session_and_changed_frozen_input_cannot_submit(self):
        for flag,value in (('--session','old-primary'),('--audit-input-digest','d'*64),
                ('--audit-origin','e'*64),('--audit-attempt','other-attempt')):
            with self.subTest(flag=flag):
                arguments=self.arguments();arguments[arguments.index(flag)+1]=value
                before=copy.deepcopy(self.events())
                with self.assertRaises(SystemExit):self.cli(arguments)
                self.assertEqual(before,self.events())

    def test_artifact_changed_after_round_start_cannot_pass(self):
        self.file.write_bytes(b'changed after receiving input')
        before=len(self.events())
        with self.assertRaises(SystemExit):self.cli(self.arguments())
        self.assertEqual(before,len(self.events()))
        self.assertNotEqual('complete',iterative_state(self.events())['phase'])

    def test_read_only_check_does_not_save_or_consume_round(self):
        before=copy.deepcopy(self.events())
        output=self.cli([*self.arguments(),'--check'])
        self.assertIn('TRAODOI_REPORT_CHECKED',output);self.assertNotIn('TRAODOI_REPORT_SAVED',output)
        self.assertEqual(before,self.events())
        self.assertIn('TRAODOI_REPORT_SAVED',self.cli(self.arguments()))

    def test_generated_check_then_report_keep_frozen_round_and_distinct_body_paths(self):
        self.receive_packet()
        args=argparse.Namespace(agent='claude',session=self.task['session_id'],command_prefix=[sys.executable,str(Path(core.__file__).resolve())])
        def command(check=False):
            return core._assigned_report_command(args,'test',self.index,'done',review=True,cycle=1,
                verdict='pass',evidence=True,artifact_snapshot=artifact_digest({'codex':self.artifact}),
                check_only=check,audit=self.task)
        body=Path(core._report_file('test','claude',self.index,'done',review=True,cycle=1,verdict='pass',
            session=self.task['session_id'],audit=self.task))
        body.parent.mkdir(parents=True,exist_ok=True);body.write_text(BODY,encoding='utf-8')
        Path(str(body)+'.json').write_bytes(self.submission.read_bytes())
        before=len(self.events())
        for check,marker in ((True,'TRAODOI_REPORT_CHECKED'),(False,'TRAODOI_REPORT_SAVED')):
            result=subprocess.run(command(check),shell=os.name!='nt',capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(0,result.returncode,result.stdout+result.stderr)
            self.assertIn(marker,result.stdout)
            self.assertEqual(before if check else before+1,len(self.events()))
        self.begin_round()
        newer=core._report_file('test','claude',self.index,'done',review=True,cycle=1,verdict='pass',
            session=self.task['session_id'],audit=self.task)
        self.assertNotEqual(str(body),newer)

    def test_audit_report_advances_wake_revision_without_advancing_message_cursor(self):
        paths=bridge.RuntimePaths(self.home)
        bridge.touch_app(paths,self.project,'test')
        bridge.bind_session(paths,'codex',self.project,'codex-primary')
        bridge.bind_session(paths,'claude',self.project,'claude-primary')
        messages=len(core.fold(self.events())['messages'])
        cursor={'test':messages,bridge.report_cursor_key('test'):1}
        bridge.write_mapping_atomic(self.home/'cursors/codex.json',cursor)
        self.assertEqual(0,bridge._unread_upto(paths,'codex','test'))
        before=bridge.channel_message_count(paths,'test')
        self.cli(self.arguments())
        self.assertEqual(before+1,bridge.channel_message_count(paths,'test'))
        self.assertEqual(before+1,bridge._unread_upto(paths,'codex','test'))
        self.assertEqual(cursor,bridge.read_mapping(self.home/'cursors/codex.json'))

    def test_report_factory_cannot_issue_child_offer_for_primary_session(self):
        args=argparse.Namespace(agent='claude',session='claude-primary')
        self.assertIsNone(core._assigned_report_command(args,'test',self.index,'done',
            review=True,cycle=1,verdict='pass',audit=self.task))
