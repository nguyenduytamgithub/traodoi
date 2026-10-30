import json
from pathlib import Path
import subprocess
import unittest
import traodoi
import traodoi_bridge as bridge
from traodoi_autonomy import set_enabled, read_policy
import test_proactive_compose as proactive
from test_proactive_compose import metadata
from test_reply_attribution import TraoDoiCliTestCase

class StandingIntegrationTests(TraoDoiCliTestCase):
    quiet=proactive.ProactiveComposeTests.quiet
    compose=proactive.ProactiveComposeTests.compose
    prepared=proactive.ProactiveComposeTests.prepared
    generated=proactive.ProactiveComposeTests.generated
    def active(self):
        thread=self.quiet();set_enabled(self.home,self.home,True)
        self.run_cli('post',thread,'--from','user','--text','Chat ends owner discussion')
        self.run_cli('post',thread,'--from','claude','--reply-through','5','--text','Received')
        self.run_cli('post',thread,'--from','codex','--reply-through','6','--text','Received')
        return thread

    def test_on_after_chat_and_chot_keeps_existing_task(self):
        thread=self.active()
        self.run_cli('decide',thread,'--by','user','--assignee','codex','--review-until-done','--text','Keep work')
        before=traodoi.iterative_state(self.events(thread))
        flags=self.prepared();self.generated(flags['TRAODOI_POST_COMMAND'])
        self.assertEqual(before['cycle'],traodoi.iterative_state(self.events(thread))['cycle'])
        self.assertEqual('execution',traodoi.iterative_state(self.events(thread))['phase'])
        peer=metadata(self.join(thread,'codex').stdout)
        self.assertEqual('YES',peer['DEBATE_REPLY_ALLOWED'])
        self.assertIn('TRAODOI_REPORT_COMMAND',peer)

    def test_off_on_invalidates_post_and_recipient_rebind_invalidates(self):
        self.active();flags=self.prepared()
        set_enabled(self.home,self.home,False);set_enabled(self.home,self.home,True)
        self.generated(flags['TRAODOI_POST_COMMAND'],success=False)
        flags=self.prepared();bridge.bind_session(bridge.RuntimePaths(self.home),'codex',self.home,'codex-other')
        bridge.bind_session(bridge.RuntimePaths(self.home),'codex',self.home,'codex-1')
        self.generated(flags['TRAODOI_POST_COMMAND'],success=False)

    def test_closed_creates_one_readonly_incident_preserving_history_and_binding(self):
        thread=self.active();self.run_cli('close',thread,'--by','user');before=self.events(thread)
        binding=(self.home/'bindings.json').read_bytes();cursor=(self.home/'cursors'/'claude.json').read_bytes()
        first=metadata(self.compose(session='claude-diagnostic'))
        self.assertIn('TRAODOI_POST_COMMAND',first)
        self.assertEqual(binding,(self.home/'bindings.json').read_bytes());self.assertEqual(cursor,(self.home/'cursors'/'claude.json').read_bytes())
        Path(first['TRAODOI_REPLY_FILE']).write_text('New evidence; investigate only.',encoding='utf-8')
        self.generated(first['TRAODOI_POST_COMMAND'])
        ids=traodoi.active_thread_ids(self.home)
        self.assertEqual(1,len(ids));self.assertNotEqual(thread,ids[0]);self.assertEqual(before,self.events(thread))
        message=self.events(ids[0])[-1]
        self.assertEqual('claude-diagnostic',message['source_session'])
        self.assertNotIn('owner_intent',message)
        flags=metadata(self.join(ids[0],'codex').stdout)
        self.assertEqual('YES',flags['DEBATE_REPLY_ALLOWED']);self.assertNotIn('TRAODOI_DECISION',flags)

    def test_stop_blocks_until_owner_activity_and_policy_is_owner_only(self):
        thread=self.active();self.run_cli('allow',thread,'--by','user','--off')
        self.compose(success=False);self.assertTrue(read_policy(self.home,self.home)['blocked'])
        self.run_cli('post',thread,'--from','user','--text','Resume owner activity')
        self.assertFalse(read_policy(self.home,self.home)['blocked'])
        self.run_cli('autonomy','--project',str(self.home),'--by','codex','--on',success=False)
        self.run_cli('autonomy','--project',str(self.home),'--by','user','--off')
        self.assertFalse(read_policy(self.home,self.home)['enabled'])

    def test_simultaneous_initializers_coalesce_one_incident(self):
        import sys
        thread=self.active();self.run_cli('close',thread,'--by','user')
        before=(self.home/'bindings.json').read_bytes()
        commands=[[sys.executable,str(self.script),'compose','--as',agent,'--project',str(self.home),'--session',agent+'-new'] for agent in ('codex','claude')]
        children=[subprocess.Popen(command,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for command in commands]
        results=[child.communicate(timeout=15) for child in children]
        self.assertEqual([0,0],[child.returncode for child in children],results)
        self.assertEqual(1,len(traodoi.active_thread_ids(self.home)))
        self.assertEqual(before,(self.home/'bindings.json').read_bytes())

    def test_wrong_project_and_stale_app_refuse_without_new_thread(self):
        thread=self.active();other=self.home/'other';other.mkdir()
        set_enabled(self.home,other,False)  # Separate offline scope, not a parent cwd alias.
        self.compose(project=other,success=False)
        paths=bridge.RuntimePaths(self.home);app=bridge.read_mapping(paths.app_file(self.home));app['heartbeat_at']=0
        bridge.write_mapping_atomic(paths.app_file(self.home),app)
        self.compose(success=False)
        self.assertEqual([thread],traodoi.active_thread_ids(self.home))

    def test_heartbeat_cannot_overwrite_new_incident_before_gui_adopts_it(self):
        thread=self.active();self.run_cli('close',thread,'--by','user')
        self.compose(session='claude-new')
        incident=traodoi.active_thread_ids(self.home)[0]
        paths=bridge.RuntimePaths(self.home)
        heartbeat=bridge.touch_app(paths,self.home,thread,pid=123)
        self.assertEqual(incident,heartbeat['channel'])
        adopted=bridge.touch_app(paths,self.home,incident,pid=123)
        self.assertNotIn('incident_pending',adopted)

    def test_diagnostic_post_preserves_primary_presence_and_task(self):
        thread=self.active()
        self.run_cli('decide',thread,'--by','user','--assignee','codex','--review-until-done','--text','Keep original work')
        self.run_cli('post',thread,'--from','user','--text','Primary still must answer while CHOT pending')
        debt_before=traodoi.reply_status(traodoi.fold(self.events(thread)),'claude')
        workflow_before=traodoi.iterative_state(self.events(thread))
        self.assertTrue(debt_before['user_reply_due'])
        traodoi.set_presence('claude','thinking',thread,'primary work')
        presence=traodoi._presence_path('claude',self.home).read_bytes()
        bindings=(self.home/'bindings.json').read_bytes()
        flags=metadata(self.compose(session='claude-diagnostic'))
        Path(flags['TRAODOI_REPLY_FILE']).write_text('Diagnostic grounded blocker only',encoding='utf-8')
        self.generated(flags['TRAODOI_POST_COMMAND'])
        self.assertEqual(presence,traodoi._presence_path('claude',self.home).read_bytes())
        self.assertEqual(bindings,(self.home/'bindings.json').read_bytes())
        self.assertEqual('execution',traodoi.iterative_state(self.events(thread))['phase'])
        self.assertEqual(workflow_before,traodoi.iterative_state(self.events(thread)))
        self.assertEqual(debt_before,traodoi.reply_status(traodoi.fold(self.events(thread)),'claude'))

    def test_diagnostic_never_acknowledges_primary_owner_or_peer_debt(self):
        for debt in ('owner','peer'):
            with self.subTest(debt=debt):
                thread=self.new_thread('debt-'+debt)
                set_enabled(self.home,self.home,True)
                if debt=='peer':
                    self.run_cli('post',thread,'--from','codex','--reply-through','1','--text','Primary owner reply')
                    self.run_cli('post',thread,'--from','claude','--reply-through','2','--text','Primary peer question')
                before=traodoi.reply_status(traodoi.fold(self.events(thread)),'codex')
                traodoi.set_presence('codex','thinking',thread,'primary')
                self.join(thread,'codex')
                traodoi.set_presence('codex','thinking',thread,'primary')
                files=[self.home/'bindings.json',self.home/'cursors'/'codex.json',traodoi._presence_path('codex',self.home)]
                snapshots={str(path):path.read_bytes() for path in files}
                flags=metadata(self.compose(agent='codex',session='codex-diagnostic'))
                Path(flags['TRAODOI_REPLY_FILE']).write_text('Separate diagnostic request; no answer to primary debt.',encoding='utf-8')
                self.generated(flags['TRAODOI_POST_COMMAND'])
                state=traodoi.fold(self.events(thread))
                self.assertEqual(before,traodoi.reply_status(state,'codex'))
                self.assertEqual(snapshots,{str(path):path.read_bytes() for path in files})
                # A real primary generated response still acknowledges its own debt.
                primary=metadata(self.join(thread,'codex').stdout)
                Path(primary['TRAODOI_REPLY_FILE']).write_text('Primary response to required message.',encoding='utf-8')
                self.generated(primary['TRAODOI_POST_COMMAND'])
                self.assertFalse(traodoi.reply_status(traodoi.fold(self.events(thread)),'codex')['user_reply_due' if debt=='owner' else 'debate_reply_allowed'])
                # The counterpart can receive/respond to the diagnostic; response routes to primary.
                peer=metadata(self.join(thread,'claude').stdout)
                Path(peer['TRAODOI_REPLY_FILE']).write_text('Peer investigated diagnostic request.',encoding='utf-8')
                self.generated(peer['TRAODOI_POST_COMMAND'])
                self.assertEqual('YES',metadata(self.join(thread,'codex').stdout)['DEBATE_REPLY_ALLOWED'])
                self.run_cli('close',thread,'--by','user')

    def test_diagnostic_has_no_legacy_positional_acknowledgement_effect(self):
        for protocol in (None,2):
            for debt in ('owner','peer'):
                with self.subTest(protocol=protocol,debt=debt):
                    messages=[dict(kind='message',**{'from':'user'},text='Owner')]
                    if protocol: messages[0]['reply_protocol']=protocol
                    if debt=='peer':
                        messages += [dict(kind='message',**{'from':'codex'},text='Primary answer',reply_through=1,reply_protocol=2),
                                     dict(kind='message',**{'from':'claude'},text='Peer question')]
                        if protocol: messages[-1]['reply_protocol']=protocol
                    meta=dict(kind='meta',id='pure',project=str(self.home),debate_allowed=True)
                    before=traodoi.fold([meta,*messages])
                    diagnostic=dict(kind='message',**{'from':'codex'},diagnostic=True,reply_through=len(messages),reply_protocol=2,text='Unrelated diagnostic')
                    after=traodoi.fold([meta,*messages,diagnostic])
                    self.assertEqual(traodoi.reply_status(before,'codex'),traodoi.reply_status(after,'codex'))
                    source='user' if debt=='owner' else 'debate'
                    required=traodoi.reply_status(before,'codex')['reply_through_required']
                    self.assertEqual(traodoi._reply_debt_messages(before,'codex',required,source),traodoi._reply_debt_messages(after,'codex',required,source))

if __name__=='__main__':unittest.main()
