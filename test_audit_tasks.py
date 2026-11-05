"""Tasks are scoped to actual round recipients, independently of chat cursors."""
import copy,unittest
import test_audit_state as fixtures
from traodoi_audit import audit_state,audit_task

class AuditTaskTests(unittest.TestCase):
    def test_primary_or_foreign_session_gets_no_audit_input(self):
        events=[fixtures.owner()];fixtures.start(events)
        state=audit_state(events,'discussion')
        self.assertIsNone(audit_task(state,'codex','old-codex'))
        self.assertIsNone(audit_task(state,'claude','codex-fresh-1'))

    def test_first_task_has_no_peer_findings_and_is_not_an_execution_grant(self):
        events=[fixtures.owner()];fixtures.start(events);fixtures.first(events,agent='claude')
        task=audit_task(audit_state(events,'discussion'),'codex','codex-fresh-1')
        self.assertEqual(('first','read_only',1),(task['role'],task['authority'],task['audit_round']))
        self.assertNotIn('peer_findings',task['input'])
        self.assertNotIn('findings',task['input'])
        self.assertNotIn('history',task['input'])
        self.assertEqual('codex-fresh-1',task['session_id'])
        self.assertEqual(64,len(task['task_key']))

    def test_comparison_unlocks_after_own_first_report_and_candidate_changes_task_key(self):
        events=[fixtures.owner()];fixtures.start(events);fixtures.first(events)
        old=audit_task(audit_state(events,'discussion'),'codex','codex-fresh-1')
        self.assertEqual('compare',old['role'])
        self.assertEqual({'claude'},set(old['input']['peer_findings']))
        state=audit_state(events,'discussion')
        candidate=fixtures.package('Changed candidate')
        events.append(dict(kind='audit_candidate',**{'from':'app'},origin=state['origin'],
            audit_round=1,attempt_id=state['attempt_id'],package=candidate,
            candidate_digest=fixtures.package_digest(candidate)))
        new=audit_task(audit_state(events,'discussion'),'codex','codex-fresh-1')
        self.assertNotEqual(old['task_key'],new['task_key'])

    def test_submitted_or_old_round_session_has_no_second_first_report(self):
        events=[fixtures.owner()];fixtures.start(events);fixtures.first(events,agent='codex')
        self.assertIsNone(audit_task(audit_state(events,'discussion'),'codex','codex-fresh-1'))
        fixtures.first(events,agent='claude');fixtures.confirm(events);fixtures.start(events)
        state=audit_state(events,'discussion')
        self.assertIsNone(audit_task(state,'codex','codex-fresh-1'))
        task=audit_task(state,'codex','codex-fresh-2')
        self.assertEqual(2,task['audit_round'])

    def test_restart_has_same_obligation_key_without_mutating_state(self):
        events=[fixtures.owner()];fixtures.start(events)
        state=audit_state(events,'discussion');before=copy.deepcopy(state)
        a=audit_task(state,'codex','codex-fresh-1')
        b=audit_task(audit_state(copy.deepcopy(events),'discussion'),'codex','codex-fresh-1')
        self.assertEqual(a,b);self.assertEqual(before,state)
