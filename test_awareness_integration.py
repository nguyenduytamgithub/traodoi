import argparse
import io
import json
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
        self.assertIn('TRAODOI_AUTONOMY=ON',message)
        self.assertIn('TRAODOI_COMPOSE_COMMAND=',message)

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
        paths=[self.home/'bindings.json',self.home/'cursors'/'codex.json',self.home/'presence'/'codex.json']
        before={str(path):path.read_bytes() for path in paths}
        for enabled in (True,False):
            set_enabled(self.home,self.home,enabled)
            result=self.run_cli('join','--as','codex','--project',str(self.home),'--session','codex-background')
            self.assertIn('TRAODOI_AUTONOMY='+('ON' if enabled else 'OFF'),result.stdout)
            self.assertIn('TRAODOI_COMPOSE_COMMAND=',result.stdout)
            for grant in ('TRAODOI_DECISION=','TRAODOI_TASK=','TRAODOI_REWORK=','TRAODOI_REPORT_COMMAND=','TRAODOI_REVIEW_COMMAND=','TRAODOI_CONNECTION='):
                self.assertNotIn(grant,result.stdout)
            self.assertEqual(before,{str(path):path.read_bytes() for path in paths})

if __name__=='__main__':unittest.main()
