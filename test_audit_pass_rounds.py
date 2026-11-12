"""SPEC 4.0.5 V2 C: deep CHỐT review levels 2/3 count only rounds that end in PASS."""
import copy
import unittest

from test_audit_state import execution, first, owner, start
from traodoi_audit import REVIEW_PASS_POLICY, audit_state, passed_rounds
from traodoi_audit_ui import audit_progress

CR = 'changes_requested'


def review_owner(level, assignee='codex', policy=REVIEW_PASS_POLICY):
    value = owner('review', level, assignee=assignee)
    if policy is not None:
        value['audit_review_policy'] = policy
    return value


def drive(events, verdicts, assignee='codex'):
    """Each changes_requested is repaired once by the executor before the next review attempt."""
    for verdict in verdicts:
        state = audit_state(events, 'review')
        if state['phase'] == 'execution':
            execution(events, state['cycle'], assignee=assignee, artifact='repair' + str(state['cycle']))
            state = audit_state(events, 'review')
        start(events, 'review', spec='Original request / SPEC', cycle=state['cycle'])
        first(events, 'review', verdict)
    state = audit_state(events, 'review')
    if state['phase'] == 'execution':
        execution(events, state['cycle'], assignee=assignee, artifact='repair' + str(state['cycle']))
    return audit_state(events, 'review')


def fresh(level, assignee='codex', policy=REVIEW_PASS_POLICY):
    events = [review_owner(level, assignee, policy)]
    execution(events, 1, assignee=assignee)
    return events


class PassRoundsFoldTests(unittest.TestCase):
    def test_level_two_fix_then_pass_is_one_round_not_complete(self):
        state = drive(fresh(2), [CR, 'pass'])
        self.assertEqual(('preparing', 1), (state['phase'], passed_rounds(state)))

    def test_level_two_pass_fix_keeps_reviewing_the_repair(self):
        events = fresh(2)
        state = drive(events, ['pass', CR])
        self.assertEqual(('preparing', 1), (state['phase'], passed_rounds(state)))
        state = drive(events, ['pass'])
        self.assertEqual(('complete', 2), (state['phase'], passed_rounds(state)))
        self.assertEqual(state['artifacts'], state['package']['artifacts'])

    def test_level_three_fix_pass_pass_needs_a_third_pass(self):
        events = fresh(3)
        self.assertEqual('preparing', drive(events, [CR, 'pass', 'pass'])['phase'])
        self.assertEqual('complete', drive(events, ['pass'])['phase'])

    def test_repeated_fixes_never_exhaust_the_level(self):
        state = drive(fresh(2), [CR, CR])
        self.assertEqual(('preparing', 0), (state['phase'], passed_rounds(state)))

    def test_two_reviewers_one_fix_counts_nothing_two_passes_count_once(self):
        events = fresh(2, assignee='both')
        start(events, 'review', spec='Original request / SPEC')
        first(events, 'review', 'pass', agent='claude')
        first(events, 'review', CR, agent='codex')
        state = audit_state(events, 'review')
        self.assertEqual(('execution', 0), (state['phase'], passed_rounds(state)))
        execution(events, 2, assignee='both', artifact='b')
        start(events, 'review', spec='Original request / SPEC', cycle=2)
        first(events, 'review', 'pass')
        state = audit_state(events, 'review')
        self.assertEqual(('preparing', 1), (state['phase'], passed_rounds(state)))

    def test_stale_pass_of_the_old_artifact_cannot_count_for_the_repair(self):
        events = fresh(2)
        start(events, 'review', spec='Original request / SPEC')
        stale_digest = audit_state(events, 'review')['input_digest']
        first(events, 'review', CR)
        execution(events, 2, assignee='codex', artifact='b')
        start(events, 'review', spec='Original request / SPEC', cycle=2)
        state = audit_state(events, 'review')
        self.assertNotEqual(stale_digest, state['input_digest'])
        events.append(dict(kind='audit_report', **{'from': 'claude'}, origin=state['origin'],
            audit_round=state['audit_round'], attempt_id=state['attempt_id'], cycle=2,
            session_id=state['contexts']['claude']['session_id'], input_digest=stale_digest,
            verdict='pass', text='Old artifact'))
        state = audit_state(events, 'review')
        self.assertEqual(('scanning', 0), (state['phase'], passed_rounds(state)))

    def test_duplicate_pass_report_counts_once(self):
        events = fresh(2)
        start(events, 'review', spec='Original request / SPEC')
        first(events, 'review', 'pass')
        events.append(copy.deepcopy(events[-1]))
        state = audit_state(events, 'review')
        self.assertEqual(1, passed_rounds(state))
        self.assertEqual(1, len(state['history']))

    def test_refold_after_restart_gives_the_same_state(self):
        events = fresh(2)
        drive(events, ['pass', CR])
        self.assertEqual(audit_state(copy.deepcopy(events), 'review'), audit_state(events, 'review'))

    def test_legacy_review_without_the_field_keeps_the_audit_round_quota(self):
        state = drive(fresh(2, policy=None), ['pass', CR])
        self.assertEqual('exhausted', state['phase'])
        self.assertIsNone(state['policy'])

    def test_unknown_policy_is_refused_not_guessed(self):
        self.assertIsNone(audit_state(fresh(2, policy='pass_rounds_v0'), 'review'))

    def test_policy_on_level_N_is_refused(self):
        self.assertIsNone(audit_state(fresh('N'), 'review'))

    def test_present_null_policy_is_refused_not_read_as_legacy(self):
        for level in (2, 3, 'N'):
            with self.subTest(level=level):
                events = [dict(review_owner(level, policy=None), audit_review_policy=None)]
                execution(events, 1, assignee='codex')
                self.assertIsNone(audit_state(events, 'review'))

    def test_level_N_without_the_field_is_unchanged(self):
        state = drive(fresh('N', policy=None), ['pass', 'pass'])
        self.assertEqual(('complete', 2), (state['phase'], state['pass_streak']))


class PassRoundsProgressLabelTests(unittest.TestCase):
    def test_label_shows_rounds_reached_attempt_and_repair_cycle(self):
        progress = audit_progress(drive(fresh(2), [CR, 'pass']))
        self.assertIn('đã đạt 1/2 đợt', progress['summary'])
        self.assertIn('lần rà 2', progress['summary'])
        self.assertIn('vòng sửa 2', progress['summary'])
        self.assertIn('Rà CHỐT 1/2 đạt', progress['short_text'])
        self.assertNotIn('đã giao', progress['summary'])
        self.assertEqual(1, progress['count'])

    def test_legacy_and_N_labels_are_unchanged(self):
        legacy = audit_progress(drive(fresh(2, policy=None), ['pass']))
        self.assertIn('đã giao 1 đợt', legacy['summary'])
        deep = audit_progress(drive(fresh('N', policy=None), ['pass']))
        self.assertIn('đạt liên tiếp 1/2', deep['summary'])


import test_owner_actions as owner_fixtures


class PassRoundsOwnerStampTests(unittest.TestCase):
    """The real OwnerActions path freezes the policy into payload, fingerprint and owner event."""
    setUp = owner_fixtures.OwnerActionTests.setUp
    prepare = owner_fixtures.OwnerActionTests.prepare
    events = owner_fixtures.OwnerActionTests.events

    def test_levels_two_and_three_are_stamped(self):
        for level in (2, 3):
            with self.subTest(level=level):
                req = self.prepare('decision', body='Build', audit_level=level, assignee='Codex')
                self.assertEqual(REVIEW_PASS_POLICY, req['payload']['audit_review_policy'])
                self.assertEqual('saved', self.owner.execute(req, confirmation=req['confirmation'])['status'])
                event = self.events()[-1]
                self.assertEqual(REVIEW_PASS_POLICY, event['audit_review_policy'])
                self.assertEqual(REVIEW_PASS_POLICY, audit_state(self.events(), 'review')['policy'])

    def test_level_N_normal_decision_and_discussion_carry_no_review_policy(self):
        for action, level in (('decision', 'N'), ('decision', 1), ('discussion', 2)):
            with self.subTest(action=action, level=level):
                kw = dict(assignee='Codex') if action == 'decision' else {}
                req = self.prepare(action, body='Build', audit_level=level, **kw)
                self.assertNotIn('audit_review_policy', req['payload'])

    def test_tampered_policy_is_rejected_by_fingerprint(self):
        req = self.prepare('decision', body='Build', audit_level=2, assignee='Codex')
        changed = copy.deepcopy(req)
        del changed['payload']['audit_review_policy']
        self.assertEqual('rejected', self.owner.execute(changed)['status'])


if __name__ == '__main__':
    unittest.main()
