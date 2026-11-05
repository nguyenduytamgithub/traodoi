"""Audit preparation uses existing storage, without a new-work publication.

Ready/activated records below are synthetic storage fixtures, not native proof
or counted scans. The future dispatcher must validate original owner scope,
native receipts and the real audit event before activation.
"""
import copy,unittest
import test_launch_reservation as fixtures
import traodoi_bridge as bridge
import traodoi_launch as launch
import traodoi as core

SCOPE=dict(origin=dict(kind='review',owner_index=1,owner_action_id='actual-owner',owner_digest='b'*64),
    audit_round=1,cycle=1,input_digest='c'*64)

class AuditLaunchStorageTests(unittest.TestCase):
    setUp=fixtures.LaunchReservationTests.setUp
    ready=fixtures.LaunchReservationTests.ready

    def audit(self,scope=None):
        self.manager.cancel(self.project,'request-1')
        return self.manager.prepare(self.project,'audit-request','old-work',['claude','codex'],
            owner_action_hash='a'*64,purpose='audit',audit_scope=copy.deepcopy(SCOPE if scope is None else scope))

    def test_preparation_retains_primary_bindings_and_only_freezes_audit_scope(self):
        record=self.audit()
        self.assertEqual(('audit',SCOPE),(record['purpose'],record['audit_scope']))
        self.assertEqual(self.before,bridge._read_app(self.paths,self.project))
        self.assertFalse((self.paths.home/'threads').exists())
        repeated=self.manager.prepare(self.project,'audit-request','old-work',['claude','codex'],
            owner_action_hash='a'*64,purpose='audit',audit_scope=copy.deepcopy(SCOPE))
        self.assertEqual(record,repeated)

    def test_same_request_cannot_change_scope_digest_or_become_new_work(self):
        self.audit()
        changed=copy.deepcopy(SCOPE);changed['input_digest']='d'*64
        with self.assertRaises(ValueError):
            self.manager.prepare(self.project,'audit-request','old-work',['claude','codex'],
                owner_action_hash='a'*64,purpose='audit',audit_scope=changed)
        with self.assertRaises(ValueError):
            self.manager.prepare(self.project,'audit-request','old-work',['claude','codex'],owner_action_hash='a'*64)

    def test_audit_ready_cannot_enter_new_work_publication(self):
        record=self.audit()
        for agent in ('claude','codex'):self.ready(agent,request=record,work_id='old-work')
        with self.assertRaises(ValueError):
            self.manager.require_ready(self.project,'audit-request',owner_action_hash='a'*64)
        with self.assertRaises(ValueError):
            launch.LaunchPublication(self.paths,self.project,'audit-request',owner_action_hash='a'*64)
        self.assertEqual('ready',self.manager.require_ready(self.project,'audit-request',
            owner_action_hash='a'*64,purpose='audit')['status'])
        self.assertEqual(self.before,bridge._read_app(self.paths,self.project))

    def test_post_commit_activated_marker_releases_preparation_without_binding_revision_change(self):
        record=self.audit()
        for agent in ('claude','codex'):self.ready(agent,request=record,work_id='old-work')
        record=self.manager.read(self.project)
        record.update(status='activated',activation_digest='e'*64)
        self.manager._save(self.project,record)
        self.assertEqual('activated',self.manager.read(self.project)['status'])
        self.assertFalse(launch.binding_reserved(self.paths,self.project))
        self.assertEqual(self.before,bridge._read_app(self.paths,self.project))
        with self.assertRaises(ValueError):self.manager.cancel(self.project,'audit-request')

    def test_malformed_purpose_or_origin_never_downgrades_to_ordinary_launch(self):
        record=self.audit()
        path=self.manager.request_file(self.project,'audit-request')
        for change in ({'purpose':'unknown'},{'purpose':'new'},{'audit_scope':{**SCOPE,'cycle':True}}):
            with self.subTest(change=change):
                bridge.write_mapping_atomic(path,{**record,**change})
                with self.assertRaises(bridge.InvalidStateError):self.manager.read(self.project)

    def test_failed_preparation_can_be_cancelled_without_a_round_or_new_work(self):
        record=self.audit()
        self.manager.fail(self.project,'audit-request','claude',record['agents']['claude']['attempt_id'],
            'Native Desktop unavailable; no create/send')
        self.assertEqual('cancelled',self.manager.cancel(self.project,'audit-request')['status'])
        self.assertFalse((self.paths.home/'threads').exists())
        self.assertEqual(self.before,bridge._read_app(self.paths,self.project))

    def test_new_work_recovery_cannot_promote_audit_contexts_to_primary(self):
        record=self.audit()
        for agent in ('claude','codex'):self.ready(agent,request=record,work_id='old-work')
        record=self.manager.read(self.project)
        after={**self.before,'binding_revision':self.before['binding_revision']+1}
        for agent,item in record['agents'].items():after[agent+'_session']=item['session']
        snapshot=dict(request=record,before_app=self.before,after_app=after,
            before_binding={key:self.before[key] for key in ('claude_session','codex_session')})
        with self.assertRaises(ValueError):launch.LaunchPublication.from_snapshot(self.paths,self.project,snapshot)
        self.assertEqual(self.before,bridge._read_app(self.paths,self.project))

    def test_new_work_resume_does_not_consume_audit_preparation(self):
        from traodoi_launch_dispatch import DesktopLaunchWorkflow
        self.audit()
        original=core.BUS;self.addCleanup(core._set_bus,original)
        core._set_bus(self.paths.home)
        flow=DesktopLaunchWorkflow(core,notifier=lambda _:False)
        self.assertIsNone(flow.pending(self.project))
        self.assertIsNone(flow.dispatch.offer(self.project,'claude','old-claude'))
        self.assertEqual('audit',self.manager.read(self.project)['purpose'])
