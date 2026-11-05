"""Approved audit-round semantics; synthetic events are not Desktop proof."""
import copy,unittest
from traodoi_audit import audit_state,package_digest,private_input

AGENTS=('claude','codex')
def owner(kind='discussion',level='N',assignee='both',action='owner-1'):
    value={'kind':'message' if kind=='discussion' else 'decision','from':'user',
        'owner_intent':'discussion','text':'Original request / SPEC','owner_action_id':action,
        'audit_level':level}
    if kind=='review':value.update(assignee=assignee,review_policy='iterative_v1')
    return value
def package(spec='candidate1',artifacts=None):
    return dict(request='Original request / SPEC',spec=spec,artifacts=artifacts or {})
def origin(events,kind='discussion'):return audit_state(events,kind)['origin']
def execution(events,cycle=1,assignee='both',artifact='a'):
    for agent in AGENTS if assignee=='both' else (assignee,):
        events.append(dict(kind='report',report_type='execution',**{'from':agent},
            decision_index=1,cycle=cycle,status='done',artifacts={agent:{'fixture':artifact}}))
def start(events,kind='discussion',spec='candidate1',cycle=1):
    state=audit_state(events,kind)
    snapshot=package(spec,state['artifacts'] if kind=='review' else None)
    number=state['audit_round']+1
    events.append(dict(kind='audit_round',**{'from':'app'},origin=state['origin'],
        audit_round=number,attempt_id='attempt-'+str(number),cycle=cycle,
        package=snapshot,input_digest=package_digest(snapshot),
        contexts={agent:{'session_id':agent+'-fresh-'+str(number),
            'bootstrap_sha256':'b'*64,'native_transcript_sha256':'c'*64}
            for agent in state['participants']}))
    return events[-1]
def first(events,kind='discussion',verdict='clean',agent=None):
    state=audit_state(events,kind)
    for who in (agent,) if agent else state['participants']:
        events.append(dict(kind='audit_report',**{'from':who},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],cycle=state['cycle'],
            session_id=state['contexts'][who]['session_id'],input_digest=state['input_digest'],
            verdict=verdict,text='Independent findings / evidence'))
def confirm(events,snapshot=None,status='accepted',agent=None):
    state=audit_state(events,'discussion')
    if snapshot is not None:
        events.append(dict(kind='audit_candidate',**{'from':'app'},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],
            package=snapshot,candidate_digest=package_digest(snapshot)))
        state=audit_state(events,'discussion')
    for who in (agent,) if agent else state['participants']:
        events.append(dict(kind='audit_confirm',**{'from':who},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],
            session_id=state['contexts'][who]['session_id'],candidate_digest=state['candidate_digest'],
            status=status,text='Compared the candidate and evidence'))

class AuditStateTests(unittest.TestCase):
    def test_normal_level_keeps_legacy_without_independent_rounds(self):
        for kind in ('discussion','review'):
            self.assertIsNone(audit_state([owner(kind,1)],kind))
    def test_discussion_N_stops_after_clean_round_2_3_or_4(self):
        for final in (2,3,4):
            with self.subTest(final=final):
                events=[owner()]
                for number in range(1,final+1):
                    start(events,spec='candidate'+str(max(1,number-1)))
                    first(events,verdict='clean' if number==final else 'issues')
                    confirm(events,package('candidate'+str(number if number<final else number-1)))
                    state=audit_state(events,'discussion')
                    self.assertEqual('complete' if number==final else 'preparing',state['phase'])
                self.assertEqual(final,state['audit_round'])
    def test_K_counts_failed_scans_and_never_starts_K_plus_one(self):
        for limit in (2,3):
            events=[owner(level=limit)]
            for _ in range(limit):
                start(events);first(events,verdict='issues');confirm(events,status='disputed')
            state=audit_state(events,'discussion')
            self.assertEqual((limit,'exhausted'),(state['audit_round'],state['phase']))
            start(events)
            self.assertEqual(limit,audit_state(events,'discussion')['audit_round'])
    def test_preparation_failure_does_not_count_or_create_a_fake_round(self):
        events=[owner(),dict(kind='audit_prepare_failed',**{'from':'app'},text='No native capability')]
        self.assertEqual(0,audit_state(events,'discussion')['audit_round'])
    def test_peer_findings_are_private_until_own_first_report(self):
        events=[owner()];start(events);first(events,agent='claude')
        state=audit_state(events,'discussion')
        self.assertNotIn('peer_findings',private_input(state,'codex'))
        self.assertEqual(state['package'],private_input(state,'codex')['package'])
        first(events,agent='codex');state=audit_state(events,'discussion')
        self.assertEqual({'claude'},set(private_input(state,'codex')['peer_findings']))
    def test_review_N_needs_two_complete_passes_same_full_map(self):
        events=[owner('review')];execution(events)
        start(events,'review',spec='Original request / SPEC')
        first(events,'review','pass',agent='claude')
        self.assertEqual('scanning',audit_state(events,'review')['phase'])
        first(events,'review','pass',agent='codex')
        self.assertEqual((1,'preparing'),(audit_state(events,'review')['pass_streak'],audit_state(events,'review')['phase']))
        start(events,'review',spec='Original request / SPEC');first(events,'review','pass')
        self.assertEqual((2,'complete'),(audit_state(events,'review')['audit_round'],audit_state(events,'review')['phase']))
    def test_review_failure_repair_is_new_cycle_and_new_round_and_resets_PASS(self):
        events=[owner('review')];execution(events)
        start(events,'review',spec='Original request / SPEC');first(events,'review','changes_requested')
        state=audit_state(events,'review')
        self.assertEqual((1,2,'execution',0),(state['audit_round'],state['cycle'],state['phase'],state['pass_streak']))
        execution(events,2,artifact='b')
        start(events,'review',spec='Original request / SPEC',cycle=2);first(events,'review','pass')
        self.assertEqual('preparing',audit_state(events,'review')['phase'])
        start(events,'review',spec='Original request / SPEC',cycle=2);first(events,'review','pass')
        self.assertEqual((3,'complete'),(audit_state(events,'review')['audit_round'],audit_state(events,'review')['phase']))
    def test_finite_last_failure_cannot_accept_unreviewed_repair(self):
        events=[owner('review',2)];execution(events)
        start(events,'review',spec='Original request / SPEC');first(events,'review','pass')
        start(events,'review',spec='Original request / SPEC');first(events,'review','changes_requested')
        execution(events,2,artifact='changed')
        state=audit_state(events,'review')
        self.assertEqual((2,'exhausted',0),(state['audit_round'],state['phase'],state['pass_streak']))
        start(events,'review',spec='Original request / SPEC',cycle=2)
        self.assertEqual(2,audit_state(events,'review')['audit_round'])
    def test_reused_context_wrong_map_stale_or_duplicate_report_does_not_advance(self):
        events=[owner('review')];execution(events);start(events,'review',spec='Original request / SPEC')
        first(events,'review','pass');prior=copy.deepcopy(events[-1])
        next_round=start(events,'review',spec='Original request / SPEC')
        next_round['contexts']['codex']['session_id']='codex-fresh-1'
        self.assertEqual(1,audit_state(events,'review')['audit_round'])
        next_round['contexts']['codex']['session_id']='codex-fresh-2'
        events.append(prior)
        self.assertEqual({},audit_state(events,'review')['findings'])
        wrong=copy.deepcopy(prior);wrong.update(audit_round=2,attempt_id='attempt-2',session_id='codex-fresh-2',input_digest='e'*64)
        events.append(wrong)
        self.assertEqual({},audit_state(events,'review')['findings'])
        first(events,'review','pass',agent='codex');events.append(copy.deepcopy(events[-1]))
        self.assertEqual(1,len(audit_state(events,'review')['findings']))
    def test_chat_stops_discussion_without_cancelling_CHOT_and_explicit_stop_is_separate(self):
        events=[owner('review')];execution(events)
        events.append(owner('discussion',action='discussion-2'))
        events.append(dict(kind='message',**{'from':'user'},text='Progress?',owner_intent='chat'))
        self.assertEqual('cancelled',audit_state(events,'discussion')['phase'])
        self.assertEqual('preparing',audit_state(events,'review')['phase'])
        events.append(dict(kind='audit_stop',**{'from':'user'},origin=origin(events,'review')))
        self.assertEqual('stopped',audit_state(events,'review')['phase'])
    def test_close_reopen_does_not_revive_old_scope_and_new_decision_replaces(self):
        events=[owner('review')];execution(events)
        events.extend([dict(kind='meta_update',status='closed'),dict(kind='meta_update',status='open')])
        self.assertEqual('cancelled',audit_state(events,'review')['phase'])
        events.append(owner('review',2,action='new-owner'))
        self.assertEqual((0,'execution'),(audit_state(events,'review')['audit_round'],audit_state(events,'review')['phase']))
    def test_non_owner_or_app_forgery_does_not_start_or_confirm(self):
        fake=owner();fake['from']='codex';self.assertIsNone(audit_state([fake],'discussion'))
        events=[owner()];event=start(events);event['from']='codex'
        self.assertEqual(0,audit_state(events,'discussion')['audit_round'])
    def test_single_assignee_keeps_only_original_counterpart_reviewer(self):
        events=[owner('review',assignee='codex')];execution(events,assignee='codex')
        self.assertEqual(('claude',),audit_state(events,'review')['participants'])
        start(events,'review',spec='Original request / SPEC');first(events,'review','pass')
        self.assertEqual(1,audit_state(events,'review')['pass_streak'])
    def test_restarting_fold_is_deterministic_and_does_not_open_or_count_round(self):
        events=[owner()];start(events);first(events);confirm(events)
        original=copy.deepcopy(events)
        one=audit_state(events,'discussion');two=audit_state(copy.deepcopy(events),'discussion')
        self.assertEqual(one,two);self.assertEqual(original,events)
        self.assertEqual((1,'preparing'),(one['audit_round'],one['phase']))

    def test_changed_artifact_invalidates_even_a_completed_PASS_chain_without_rework_grant(self):
        events=[owner('review')];execution(events)
        for _ in range(2):
            start(events,'review',spec='Original request / SPEC');first(events,'review','pass')
        state=audit_state(events,'review');self.assertEqual('complete',state['phase'])
        events.append(dict(kind='audit_invalidate',**{'from':'app'},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],
            input_digest=state['input_digest'],observed_digest='d'*64,text='Actual artifact changed'))
        changed=audit_state(events,'review')
        self.assertEqual(('artifact_changed',0,1),(changed['phase'],changed['pass_streak'],changed['cycle']))
        self.assertEqual(2,changed['audit_round'])

    def test_wrong_or_unchanged_invalidation_cannot_reset_valid_progress(self):
        events=[owner('review')];execution(events)
        start(events,'review',spec='Original request / SPEC');first(events,'review','pass')
        state=audit_state(events,'review')
        invalid=dict(kind='audit_invalidate',**{'from':'app'},origin=state['origin'],
            audit_round=state['audit_round'],attempt_id=state['attempt_id'],
            input_digest=state['input_digest'],observed_digest=state['input_digest'],text='unchanged')
        events.append(invalid)
        self.assertEqual(1,audit_state(events,'review')['pass_streak'])
        invalid['observed_digest']='d'*64;invalid['from']='codex'
        self.assertEqual(1,audit_state(events,'review')['pass_streak'])

    def test_candidate_change_requires_both_confirmations_again(self):
        events=[owner()];start(events);first(events)
        confirm(events,agent='claude')
        confirm(events,package('new candidate'),agent='codex')
        state=audit_state(events,'discussion')
        self.assertEqual(('comparing',{'codex'}),(state['phase'],set(state['confirmations'])))
        confirm(events,agent='claude')
        self.assertEqual('preparing',audit_state(events,'discussion')['phase'])

    def test_review_blocks_when_any_required_executor_is_missing(self):
        events=[owner('review')];execution(events,assignee='codex')
        self.assertEqual('execution',audit_state(events,'review')['phase'])
        start(events,'review',spec='Original request / SPEC')
        self.assertEqual(0,audit_state(events,'review')['audit_round'])

    def test_quota_or_missing_evidence_is_not_a_pass(self):
        events=[owner('review')];execution(events)
        start(events,'review',spec='Original request / SPEC');first(events,'review','needs_user',agent='claude')
        self.assertEqual(('needs_user',0),(audit_state(events,'review')['phase'],audit_state(events,'review')['pass_streak']))

    def test_boolean_origin_index_cannot_impersonate_owner_operation_one(self):
        events=[owner()];event=start(events)
        event['origin']=copy.deepcopy(event['origin']);event['origin']['owner_index']=True
        self.assertEqual(0,audit_state(events,'discussion')['audit_round'])
