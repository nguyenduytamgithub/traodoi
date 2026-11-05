"""A proved Claude child keeps the existing Stop listener until its publication."""
import argparse
from contextlib import redirect_stderr,redirect_stdout
from datetime import datetime,timezone
import io,json,os
from pathlib import Path
import threading,time,unittest
from unittest.mock import patch

import traodoi as core
import traodoi_bridge as bridge
import test_launch_dispatch as fixtures
from traodoi_launch_dispatch import DesktopLaunchWorkflow


class ClaudeLaunchWaitTests(unittest.TestCase):
    setUp=fixtures.LaunchDispatchTests.setUp
    claim=fixtures.LaunchDispatchTests.claim
    ready=fixtures.LaunchDispatchTests.ready

    def prepared_child(self):
        self.flow=DesktopLaunchWorkflow(core,notifier=lambda _:False)
        self.req=self.owner.prepare(str(self.project),None,'new',body='Việc cho Claude mới',launch_mode='claude')
        self.flow.start(self.req,confirmation=self.req['confirmation'])
        claim=self.claim('claude')
        self.ready(claim,'fresh-claude')
        home=Path(self.temp.name)/'claude-native'
        target=home/'projects/fixture/fresh-claude.jsonl'
        target.parent.mkdir(parents=True)
        row=dict(type='user',sessionId='fresh-claude',cwd=str(self.project),entrypoint='claude-desktop',
            clientPlatform='desktop_app',timestamp=datetime.now(timezone.utc).isoformat(),
            message=dict(role='user',content=bridge.read_mapping(claim['bootstrap_file'])['text']))
        target.write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
        self.enterContext(patch.dict(os.environ,{'CLAUDE_CONFIG_DIR':str(home)}))
        return home

    def stop(self,session='fresh-claude'):
        payload=dict(hook_event_name='Stop',cwd=str(self.project),session_id=session,stop_hook_active=False)
        output,error=io.StringIO(),io.StringIO()
        real=bridge.wait_for_unread
        def fast(*args,**kwargs):return real(*args,interval=.02,**kwargs)
        with patch('sys.stdin',io.StringIO(json.dumps(payload))),redirect_stdout(output),redirect_stderr(error), \
                patch('traodoi.wait_for_unread',side_effect=fast):
            code=core.cmd_hook(argparse.Namespace(timeout=2,listen=True))
        return code,error.getvalue()

    def later(self,action,delay=.08):
        self.action_errors=[]
        def run():
            try:action()
            except BaseException as error:self.action_errors.append(error)
        timer=threading.Timer(delay,run)
        timer.start()
        self.addCleanup(timer.join)
        return timer

    def test_child_stop_waits_unbound_then_wakes_after_joint_publication(self):
        home=self.prepared_child()
        before=self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()
        answer=[]
        def publish():
            self.assertEqual(before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))
            answer.append(self.flow.poll(self.req,claude_home=home))
        timer=self.later(publish)
        code,error=self.stop()
        timer.join()
        self.assertEqual([],self.action_errors)
        self.assertEqual('saved',answer[0]['status'])
        self.assertEqual(2,code)
        self.assertIn('[TRAODOI_WAKE]',error)

    def test_child_listener_survives_a_closed_app_until_same_request_resumes(self):
        home=self.prepared_child()
        app=bridge.read_mapping(self.paths.app_file(self.project))
        bridge.write_mapping_atomic(self.paths.app_file(self.project),{**app,'heartbeat_at':0})
        def resume():
            bridge.touch_app(self.paths,self.project,'old-work')
            self.assertEqual('saved',self.flow.poll(self.req,claude_home=home)['status'])
        timer=self.later(resume)
        code,error=self.stop()
        timer.join()
        self.assertEqual([],self.action_errors)
        self.assertEqual(2,code)
        self.assertIn('[TRAODOI_WAKE]',error)

    def test_cancel_stops_the_old_child_without_binding(self):
        self.prepared_child()
        before=bridge.read_mapping(self.paths.app_file(self.project))
        timer=self.later(lambda:self.flow.cancel(self.req))
        code,error=self.stop()
        timer.join()
        self.assertEqual([],self.action_errors)
        self.assertEqual(0,code)
        self.assertNotIn('[TRAODOI_WAKE]',error)
        app=bridge.read_mapping(self.paths.app_file(self.project))
        self.assertEqual(before,app)

    def test_unknown_unbound_session_never_waits_or_takes_the_child_identity(self):
        self.prepared_child()
        started=time.monotonic()
        code,error=self.stop('stranger')
        self.assertLess(time.monotonic()-started,.5)
        self.assertEqual(0,code)
        self.assertNotIn('[TRAODOI_WAKE]',error)

    def test_ready_file_without_matching_native_bootstrap_never_waits(self):
        home=self.prepared_child()
        target=home/'projects/fixture/fresh-claude.jsonl'
        row=json.loads(target.read_text(encoding='utf-8'))
        row['message']['content']='Old conversation or a forged ready file'
        target.write_text(json.dumps(row)+'\n',encoding='utf-8')
        started=time.monotonic()
        code,error=self.stop()
        self.assertLess(time.monotonic()-started,.5)
        self.assertEqual(0,code)
        self.assertNotIn('[TRAODOI_WAKE]',error)

    def test_expiry_stops_waiting_without_binding_or_wake(self):
        self.prepared_child()
        before=self.paths.bindings_file.read_bytes()
        def expire():
            with bridge._project_state_transaction(self.paths,self.project):
                record=self.manager._read(self.project)
                record['deadline']=time.time()-.001
                self.manager._save(self.project,record)
        timer=self.later(expire)
        code,error=self.stop();timer.join()
        self.assertEqual([],self.action_errors)
        self.assertEqual((0,before),(code,self.paths.bindings_file.read_bytes()))
        self.assertNotIn('[TRAODOI_WAKE]',error)

    def test_replacement_request_cannot_keep_old_child_waiting(self):
        self.prepared_child()
        before=self.paths.bindings_file.read_bytes()
        def replace():
            self.flow.cancel(self.req)
            newer=self.owner.prepare(str(self.project),None,'new',body='Another request',launch_mode='claude')
            self.flow.start(newer,confirmation=newer['confirmation'])
        timer=self.later(replace)
        code,error=self.stop();timer.join()
        self.assertEqual([],self.action_errors)
        self.assertEqual((0,before),(code,self.paths.bindings_file.read_bytes()))
        self.assertNotIn('[TRAODOI_WAKE]',error)

    def test_session_start_stays_synchronous_even_for_proved_child(self):
        self.prepared_child()
        payload=dict(hook_event_name='SessionStart',cwd=str(self.project),session_id='fresh-claude')
        with patch('sys.stdin',io.StringIO(json.dumps(payload))),patch('traodoi.wait_for_unread') as wait:
            self.assertEqual(0,core.cmd_hook(argparse.Namespace(timeout=2,listen=False)))
        wait.assert_not_called()
