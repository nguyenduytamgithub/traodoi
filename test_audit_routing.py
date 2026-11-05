"""Secondary joins never borrow primary history, ownership or message cursors."""
import argparse,io,unittest
from contextlib import redirect_stderr
import test_audit_dispatch as fixtures
import traodoi as core
import traodoi_bridge as bridge
from traodoi_audit import audit_state


class AuditRoutingTests(unittest.TestCase):
    setUp=fixtures.AuditDispatchTests.setUp
    events=fixtures.AuditDispatchTests.events
    begin_round=fixtures.AuditDispatchTests.begin_round
    stage=fixtures.AuditDispatchTests.stage
    ready=fixtures.AuditDispatchTests.ready
    cli=fixtures.AuditDispatchTests.cli

    def join(self,*,auto=False):
        return self.cli(['join','--as','claude','--project',str(self.project),
            '--session','audit-claude-1',*(['--auto-bind'] if auto else [])])

    def test_prepared_recipient_gets_only_scoped_read_offer_even_with_auto_bind(self):
        self.ready()
        core._append(core._thread_path('test'),dict(kind='message',**{'from':'codex'},text='PRIVATE_OLD_CONCLUSION'))
        cursor=self.home/'cursors/claude.json';bridge.write_mapping_atomic(cursor,{'test':87})
        output=self.join(auto=True)
        self.assertIn('TRAODOI_AUDIT_READ_COMMAND=',output)
        self.assertNotIn('PRIVATE_OLD_CONCLUSION',output)
        self.assertNotIn('TRAODOI_CONNECTION=',output)
        self.assertNotIn('TRAODOI_DECISION=',output)
        self.assertEqual({'test':87},bridge.read_mapping(cursor))
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_already_reported_or_closed_recipient_never_falls_through_to_primary_join(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1',freeze=True)
        self.dispatch.activate(self.project,'test',offer['task'])
        task=offer['task']
        core._append(core._thread_path('test'),dict(kind='audit_report',**{'from':'claude'},origin=task['origin'],
            audit_round=1,attempt_id=task['attempt_id'],cycle=1,session_id=task['session_id'],
            input_digest=task['input_digest'],verdict='pass',text='PRIVATE_DONE_FINDING'))
        for closed in (False,True):
            if closed:core._append(core._thread_path('test'),dict(kind='meta_update',status='closed'))
            output=self.join(auto=True)
            self.assertIn('TRAODOI_AUDIT_RECIPIENT=',output)
            self.assertNotIn('TRAODOI_AUDIT_READ_COMMAND=',output)
            self.assertNotIn('PRIVATE_DONE_FINDING',output)
            self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_unrelated_or_primary_session_is_not_classified_as_a_secondary(self):
        self.ready()
        for session in ('primary-claude','unrelated'):
            args=argparse.Namespace(agent='claude',session=session,project=str(self.project))
            self.assertIsNone(self.dispatch.route(self.project,'claude',session))

    def test_pending_ready_child_is_recognized_before_native_collection_without_exposing_history(self):
        record=self.stage()
        claim=self.dispatch.claim(self.project,record['request_id'],'claude',
            record['agents']['claude']['attempt_id'],'primary-claude')
        bridge.write_mapping_atomic(claim['ready_file'],{**claim['identity'],'session_id':'audit-claude-1','bootstrap_received':True})
        output=self.join()
        self.assertIn('TRAODOI_AUDIT_RECIPIENT=',output)
        self.assertNotIn('TRAODOI_AUDIT_READ_COMMAND=',output)
        self.assertNotIn('Review exactly this file',output)
        self.assertEqual(0,audit_state(self.events(),'review')['audit_round'])

    def test_secondary_session_cannot_borrow_the_other_agent_role_to_auto_bind(self):
        self.ready();offer=self.dispatch.prepared(self.project,'test','claude','audit-claude-1',freeze=True)
        self.dispatch.activate(self.project,'test',offer['task'])
        output=self.cli(['join','--as','codex','--project',str(self.project),
            '--session','audit-claude-1','--auto-bind'])
        self.assertIn('TRAODOI_AUDIT_RECIPIENT=',output)
        self.assertNotIn('TRAODOI_AUDIT_READ_COMMAND=',output)
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_corrupt_audit_identity_is_a_structured_error_without_fallback_binding(self):
        self.ready()
        core._append(core._thread_path('test'),dict(kind='audit_round',**{'from':'app'},contexts='damaged'))
        error=io.StringIO()
        with redirect_stderr(error):
            code=core.main(['--home',str(self.home),'join','--as','claude','--project',str(self.project),
                '--session','audit-claude-1','--auto-bind'])
        self.assertEqual(2,code)
        self.assertIn('TRAODOI_JOIN_ERROR=',error.getvalue())
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))

    def test_retired_unissued_preparation_stays_secondary_after_active_pointer_moves(self):
        record=self.ready()
        stop=self.owner.prepare(str(self.project),'test','audit_stop',audit_scope='review')
        self.assertEqual('saved',self.owner.execute(stop)['status'])
        self.dispatch.manager.cancel(self.project,record['request_id'])
        self.dispatch.manager.prepare(self.project,'later-new-request','later-work',['codex'],owner_action_hash='a'*64)
        self.dispatch.manager.cancel(self.project,'later-new-request')
        output=self.join(auto=True)
        self.assertTrue('TRAODOI_AUDIT_RECIPIENT=' in output,'Retired native reviewer fell through to primary join')
        self.assertNotIn('TRAODOI_AUDIT_READ_COMMAND=',output)
        self.assertEqual(self.before,(self.paths.app_file(self.project).read_bytes(),self.paths.bindings_file.read_bytes()))
