"""SPEC V6.5r2 section H: one Discussion audit round is an exchange until both accept one digest.

Only owner scopes stamped discussion_policy='exchange_v1' use these rules; legacy 4.0.1
events without the field keep the old one-shot fold. Synthetic events, not Desktop proof.
"""
import unittest
from traodoi_audit import audit_state,audit_task,package_digest,private_input
from test_audit_state import owner,package,start,first,confirm as legacy_confirm


def exchange_owner(level='N',policy='exchange_v1'):
    value=owner(level=level)
    value['discussion_policy']=policy
    return value


def propose(events,spec,agent='claude'):
    state=audit_state(events,'discussion')
    snapshot=package(spec)
    events.append(dict(kind='audit_candidate',**{'from':'app'},origin=state['origin'],
        audit_round=state['audit_round'],attempt_id=state['attempt_id'],
        exchange_revision=state['exchange_revision'],proposed_by=agent,
        package=snapshot,candidate_digest=package_digest(snapshot)))
    return events[-1]


def answer(events,status='accepted',agent=None,revision=None):
    state=audit_state(events,'discussion')
    for who in (agent,) if agent else state['participants']:
        events.append(dict(kind='audit_confirm',**{'from':who},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],
            exchange_revision=state['exchange_revision'] if revision is None else revision,
            session_id=state['contexts'][who]['session_id'],candidate_digest=state['candidate_digest'],
            status=status,text='Compared the candidate and evidence'))


class ExchangePolicyTests(unittest.TestCase):
    def test_legacy_scope_without_policy_keeps_one_shot_close(self):
        events=[owner(level=2)]
        for _ in range(2):
            start(events);first(events,verdict='issues');legacy_confirm(events,status='disputed')
        state=audit_state(events,'discussion')
        self.assertEqual(('exhausted',2,['disputed','disputed']),
            (state['phase'],state['audit_round'],[item['result'] for item in state['history']]))

    def test_unknown_policy_is_rejected_not_guessed(self):
        self.assertIsNone(audit_state([exchange_owner(policy='exchange_v9')],'discussion'))

    def test_two_disputes_keep_the_round_open_and_open_a_new_exchange(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        before=audit_state(events,'discussion')['exchange_revision']
        answer(events,status='disputed')
        state=audit_state(events,'discussion')
        self.assertEqual(('comparing',1,[]),(state['phase'],state['audit_round'],state['history']))
        self.assertEqual(before+1,state['exchange_revision'])
        self.assertEqual({},state['confirmations'])
        self.assertEqual(2,len(state['exchange_log']))

    def test_round_completes_only_when_both_accept_the_same_digest(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        answer(events,status='disputed')
        answer(events,status='disputed')
        propose(events,'candidate-fixed')
        answer(events,status='accepted',agent='claude')
        self.assertEqual([],audit_state(events,'discussion')['history'])
        answer(events,status='accepted',agent='codex')
        state=audit_state(events,'discussion')
        self.assertEqual(['accepted'],[item['result'] for item in state['history']])
        self.assertEqual(package_digest(package('candidate-fixed')),state['accepted_digest'])
        self.assertEqual('preparing',state['phase'])

    def test_level_two_counts_only_agreed_rounds(self):
        events=[exchange_owner(level=2)];start(events);first(events,verdict='issues')
        for _ in range(3):answer(events,status='disputed')
        self.assertEqual('comparing',audit_state(events,'discussion')['phase'])
        answer(events,status='accepted')
        self.assertEqual('preparing',audit_state(events,'discussion')['phase'])
        start(events,spec='candidate1');first(events);answer(events,status='accepted')
        state=audit_state(events,'discussion')
        self.assertEqual(('complete',2),(state['phase'],len(state['history'])))

    def test_N_double_stop_needs_an_agreed_clean_unchanged_round(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        propose(events,'candidate2');answer(events,status='accepted')
        self.assertEqual('preparing',audit_state(events,'discussion')['phase'])
        start(events,spec='candidate2');first(events,verdict='clean');answer(events,status='accepted')
        self.assertEqual('complete',audit_state(events,'discussion')['phase'])

    def test_task_key_changes_between_exchanges_on_the_same_candidate(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        state=audit_state(events,'discussion')
        old=audit_task(state,'claude',state['contexts']['claude']['session_id'])['task_key']
        answer(events,status='disputed')
        state=audit_state(events,'discussion')
        new=audit_task(state,'claude',state['contexts']['claude']['session_id'])
        self.assertEqual('compare',new['role'])
        self.assertNotEqual(old,new['task_key'])
        self.assertEqual(state['exchange_revision'],new['exchange_revision'])

    def test_stale_exchange_confirm_and_proposal_are_ignored(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        stale=audit_state(events,'discussion')['exchange_revision']
        answer(events,status='disputed')
        answer(events,status='accepted',revision=stale)
        state=audit_state(events,'discussion')
        self.assertEqual(({},'comparing'),(state['confirmations'],state['phase']))
        before=state['candidate_digest']
        snapshot=package('late-proposal')
        events.append(dict(kind='audit_candidate',**{'from':'app'},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],exchange_revision=stale,
            proposed_by='codex',package=snapshot,candidate_digest=package_digest(snapshot)))
        self.assertEqual(before,audit_state(events,'discussion')['candidate_digest'])

    def test_proposal_racing_a_confirm_never_moves_acceptance_to_another_digest(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        answer(events,status='accepted',agent='claude')
        accepted_digest=audit_state(events,'discussion')['candidate_digest']
        propose(events,'codex-rewrite',agent='codex')
        state=audit_state(events,'discussion')
        self.assertNotEqual(accepted_digest,state['candidate_digest'])
        self.assertEqual({},state['confirmations'])

    def test_needs_user_keeps_reason_and_consumes_no_quota(self):
        events=[exchange_owner(level=2)];start(events);first(events,verdict='issues')
        answer(events,status='needs_user',agent='codex')
        state=audit_state(events,'discussion')
        self.assertEqual(('needs_user',[]),(state['phase'],state['history']))

    def test_compare_input_carries_the_round_exchange_log(self):
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        answer(events,status='disputed')
        state=audit_state(events,'discussion')
        value=private_input(state,'codex')
        self.assertEqual(2,len(value['exchange_log']))
        self.assertEqual(state['exchange_revision'],value['exchange_revision'])


class ExchangeProgressLabelTests(unittest.TestCase):
    def test_compare_input_keeps_every_earlier_proposal_readable_in_order(self):
        # Codex early review P2: digests alone cannot be re-read or argued against.
        events=[exchange_owner()];start(events);first(events,verdict='issues')
        first_proposal=propose(events,'SPEC-MARKER-ONE','claude')
        first_proposal['text']='KẾT QUẢ\nLý do đề xuất một'
        answer(events,status='disputed',agent='codex')
        propose(events,'SPEC-MARKER-TWO','codex')
        answer(events,status='disputed',agent='claude')
        state=audit_state(events,'discussion')
        value=private_input(state,'claude')
        proposals=[entry for entry in value['exchange_log'] if entry['kind']=='audit_candidate']
        self.assertEqual(['SPEC-MARKER-ONE','SPEC-MARKER-TWO'],[entry['package']['spec'] for entry in proposals])
        self.assertEqual('KẾT QUẢ\nLý do đề xuất một',proposals[0]['text'])
        self.assertEqual(['claude','codex'],[entry['proposed_by'] for entry in proposals])
        # The first independent read still carries no peer material.
        events2=[exchange_owner()];start(events2)
        self.assertNotIn('exchange_log',private_input(audit_state(events2,'discussion'),'claude'))

    def test_exchange_label_shows_round_turn_agreed_count_and_who_is_awaited(self):
        from traodoi_audit_ui import audit_progress
        events=[exchange_owner(level=2)];start(events);first(events,verdict='issues')
        answer(events,status='disputed');answer(events,status='accepted',agent='claude')
        progress=audit_progress(audit_state(events,'discussion'))
        self.assertIn('Đợt 1 · lượt 2',progress['text'])
        self.assertIn('đã thống nhất 0/2',progress['text'])
        self.assertIn('chờ Codex',progress['text'])
        self.assertNotIn('đã giao',progress['text'])

    def test_legacy_label_is_unchanged(self):
        from traodoi_audit_ui import audit_progress
        events=[owner(level=2)];start(events)
        self.assertIn('đã giao 1 đợt',audit_progress(audit_state(events,'discussion'))['text'])


import copy
import test_owner_actions as owner_fixtures


class ExchangeOwnerStampTests(unittest.TestCase):
    """The real OwnerActions path freezes the policy into the owner event and fingerprint."""
    setUp=owner_fixtures.OwnerActionTests.setUp
    prepare=owner_fixtures.OwnerActionTests.prepare
    events=owner_fixtures.OwnerActionTests.events

    def test_new_deep_discussion_is_stamped_exchange_v1(self):
        req=self.prepare('discussion',body='Inspect the candidate',audit_level='N')
        self.assertEqual('exchange_v1',req['payload']['discussion_policy'])
        self.assertEqual('saved',self.owner.execute(req)['status'])
        event=self.events()[-1]
        self.assertEqual('exchange_v1',event['discussion_policy'])
        self.assertEqual('exchange_v1',audit_state(self.events(),'discussion')['policy'])

    def test_tampered_policy_is_rejected_by_fingerprint(self):
        req=self.prepare('discussion',body='Inspect',audit_level=2)
        changed=copy.deepcopy(req);changed['payload']['discussion_policy']='legacy'
        self.assertEqual('rejected',self.owner.execute(changed)['status'])

    def test_normal_discussion_and_decision_carry_no_policy(self):
        normal=self.prepare('discussion',body='Normal',audit_level=1)
        self.assertNotIn('discussion_policy',normal['payload'])
        decision=self.prepare('decision',body='Build',audit_level=2,assignee='Codex')
        self.assertNotIn('discussion_policy',decision['payload'])


if __name__=='__main__':
    unittest.main()
