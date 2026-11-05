"""Corrupt enhanced metadata must not silently downgrade to one legacy PASS."""
import unittest
import test_iterative_review_state as fixtures
from traodoi_review import iterative_state,iterative_pending

class AuditCorruptScopeTests(unittest.TestCase):
    def test_incomplete_enhanced_owner_metadata_cannot_fall_back_to_legacy_acceptance(self):
        for level in ('N',2,3,True,2.0,'1'):
            with self.subTest(level=level):
                owner=fixtures.decision();owner['audit_level']=level
                events=[owner,fixtures.report('codex',1),fixtures.report('claude',1,'review',verdict='pass')]
                state=iterative_state(events)
                self.assertEqual('needs_user',state['phase'])
                self.assertIsNone(iterative_pending(events,'codex'))
                self.assertIsNone(iterative_pending(events,'claude'))

    def test_enhanced_scope_without_required_artifact_contract_is_blocked(self):
        owner=fixtures.decision();owner.update(audit_level=2,owner_action_id='actual-owner')
        state=iterative_state([owner])
        self.assertEqual('needs_user',state['phase'])

    def test_default_one_remains_legacy_and_does_not_require_new_owner_metadata(self):
        owner=fixtures.decision();owner['audit_level']=1
        events=[owner,fixtures.report('codex',1),fixtures.report('claude',1,'review',verdict='pass')]
        self.assertEqual('complete',iterative_state(events)['phase'])

    def test_corrected_new_owner_scope_can_replace_corrupt_old_audit_history(self):
        bad=fixtures.decision();bad.update(audit_level=2,owner_action_id='old-owner',unexpected=float('nan'))
        current=fixtures.decision()
        events=[bad,current,fixtures.report('codex',1,decision_index=2),
            fixtures.report('claude',1,'review',verdict='pass',decision_index=2)]
        self.assertEqual('complete',iterative_state(events)['phase'])
