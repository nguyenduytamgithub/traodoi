import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock
import traodoi
import traodoi_bridge as bridge
from traodoi_autonomy import set_enabled,read_policy
from traodoi_owner import OwnerActions
from test_reply_attribution import TraoDoiCliTestCase

class AwarenessIntegrationTests(TraoDoiCliTestCase):
    def test_join_and_synchronous_claude_start_describe_exact_policy_without_bind(self):
        thread=self.new_thread();set_enabled(self.home,self.home,True)
        before=(self.home/'bindings.json').read_bytes()
        joined=self.join(thread).stdout
        self.assertIn('TRAODOI_AUTONOMY=ON',joined)
        self.assertIn('TRAODOI_COMPOSE_COMMAND=',joined)
        for enabled in (False,True):
            set_enabled(self.home,self.home,enabled)
            result=subprocess.run([sys.executable,str(self.script),'hook','--timeout','0'],input=json.dumps(dict(hook_event_name='SessionStart',cwd=str(self.home),session_id='claude-new')),env=self.env,capture_output=True,text=True,encoding='utf-8',timeout=10)
            self.assertEqual(0,result.returncode,result.stderr)
            context=json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
            self.assertIn('TRAODOI_AUTONOMY='+('ON' if enabled else 'OFF'),context)
            self.assertIn('compose',context)
        self.assertEqual(before,(self.home/'bindings.json').read_bytes())

    def test_owner_switch_without_open_thread_is_persistent_and_revision_fenced(self):
        owner=OwnerActions(traodoi)
        req=owner.prepare(str(self.home),None,'autonomy',on=True)
        result=owner.execute(req,confirmation=req['confirmation'])
        self.assertEqual('saved',result['status'])
        self.assertTrue(read_policy(self.home,self.home)['enabled'])
        stale=owner.prepare(str(self.home),None,'autonomy',on=False)
        set_enabled(self.home,self.home,True)
        self.assertEqual('rejected',owner.execute(stale,confirmation=stale['confirmation'])['status'])

    def test_codex_wake_includes_current_policy_and_concrete_compose_command(self):
        thread=self.new_thread();set_enabled(self.home,self.home,True)
        runner=Mock();result=bridge.queue_codex_once(bridge.RuntimePaths(self.home),self.home,executable='codex.exe',runner=runner)
        self.assertEqual('QUEUED',result.status)
        message=runner.call_args.args[0][-1]
        # The visible bubble stays short (Codex scroll fix); the policy and the
        # concrete compose command live in the instructions file it names.
        self.assertLess(len(message),600)
        instructions=json.loads(message[message.index('"'):message.index('". Then')+1])
        text=Path(instructions).read_text(encoding='utf-8')
        self.assertIn('TRAODOI_AUTONOMY=ON',text)
        self.assertIn('TRAODOI_COMPOSE_COMMAND=',text)

    def test_installed_block_includes_proactive_and_evidence_workflow_and_runtime_modules(self):
        import install
        text=install._codex_block(sys.executable,str(self.script),str(self.home))
        self.assertIn('TRAODOI_AUTONOMY',text)
        self.assertIn('SUBMISSION_FILE',text)
        self.assertIn('traodoi_review_contract.py',install.RUNTIME_FILES)
        self.assertIn('traodoi_autonomy.py',install.RUNTIME_FILES)

    def test_unbound_codex_join_is_informational_on_and_off_preserving_primary_state(self):
        thread=self.new_thread()
        self.join(thread)
        traodoi.set_presence('codex','thinking',thread,'primary execution')
        paths=[self.home/'bindings.json',self.home/'cursors'/'codex.json',traodoi._presence_path('codex',self.home)]
        before={str(path):path.read_bytes() for path in paths}
        for enabled in (True,False):
            set_enabled(self.home,self.home,enabled)
            result=self.run_cli('join','--as','codex','--project',str(self.home),'--session','codex-background')
            self.assertIn('TRAODOI_AUTONOMY='+('ON' if enabled else 'OFF'),result.stdout)
            self.assertIn('TRAODOI_COMPOSE_COMMAND=',result.stdout)
            for grant in ('TRAODOI_DECISION=','TRAODOI_TASK=','TRAODOI_REWORK=','TRAODOI_REPORT_COMMAND=','TRAODOI_REVIEW_COMMAND=','TRAODOI_CONNECTION='):
                self.assertNotIn(grant,result.stdout)
            self.assertEqual(before,{str(path):path.read_bytes() for path in paths})

    def test_deleted_project_history_remains_readable_without_standing_permission(self):
        project=self.home/'deleted-project';project.mkdir()
        set_enabled(self.home,project,True)
        meta=dict(kind='meta',id='deleted-history',title='Historical project',project=str(project.resolve()),context={},debate_allowed=False)
        message=dict(kind='message',**{'from':'codex'},scope='read_only',autonomy_revision=1,reply_protocol=2,text='Historical diagnostic')
        traodoi._ensure_dirs()
        traodoi._append(traodoi._thread_path('deleted-history'),meta)
        traodoi._append(traodoi._thread_path('deleted-history'),message)
        project.rmdir()
        shown=self.run_cli('show','deleted-history')
        self.assertIn('Historical diagnostic',shown.stdout)
        state=traodoi.fold([meta,message])
        self.assertFalse(traodoi.discussion_active(state))
        self.assertIn('TRAODOI_AUTONOMY=UNAVAILABLE',traodoi.context_banner(state))
        self.assertNotIn('TRAODOI_DECISION=',shown.stdout)

    def test_rendering_does_not_hide_malformed_policy_for_existing_project(self):
        from traodoi_autonomy import AutonomyPolicyError
        import hashlib
        thread=self.new_thread()
        key=hashlib.sha256(bridge.canonical_project(self.home).encode('utf-8')).hexdigest()
        policy=self.home/'autonomy'/(key+'.json');policy.parent.mkdir(exist_ok=True);policy.write_text('[]',encoding='utf-8')
        with self.assertRaises(AutonomyPolicyError):traodoi.context_banner(traodoi.fold(self.events(thread)))
        # No stored standing request means legacy reply classification need not consult policy.
        self.assertTrue(traodoi.reply_status(traodoi.fold(self.events(thread)),'codex')['user_reply_due'])

if __name__=='__main__':unittest.main()
