"""Real OwnerActions freeze audit choices; old review cannot bypass new rounds."""
import argparse,copy,unittest
import test_owner_actions as fixtures
import traodoi as core
from traodoi_audit import audit_state
from traodoi_review import iterative_pending,iterative_state

class AuditOwnerTests(unittest.TestCase):
    setUp=fixtures.OwnerActionTests.setUp
    prepare=fixtures.OwnerActionTests.prepare
    events=fixtures.OwnerActionTests.events

    def test_discussion_choice_is_frozen_in_real_owner_event_and_tamper_rejected(self):
        req=self.prepare('discussion',body='Inspect the candidate',audit_level=2)
        changed=copy.deepcopy(req);changed['payload']['audit_level']='N'
        self.assertEqual('rejected',self.owner.execute(changed)['status'])
        self.assertEqual('saved',self.owner.execute(req)['status'])
        event=self.events()[-1]
        self.assertEqual(('message','user','discussion',2),
            (event['kind'],event['from'],event['owner_intent'],event['audit_level']))
        self.assertEqual(req['action_id'],event['owner_action_id'])
        self.assertEqual('preparing',audit_state(self.events(),'discussion')['phase'])

    def test_normal_choice_does_not_change_legacy_payload_or_event(self):
        req=self.prepare('discussion',body='Normal',audit_level=1)
        self.assertNotIn('audit_level',req['payload'])
        self.owner.execute(req)
        self.assertNotIn('audit_level',self.events()[-1])
        self.assertIsNone(audit_state(self.events(),'discussion'))

    def test_existing_owner_Stop_discussion_control_preserves_CHOT_execution(self):
        decision=self.prepare('decision',body='Continue assigned execution',audit_level='N',assignee='Codex')
        self.owner.execute(decision,confirmation=decision['confirmation'])
        self.owner.execute(self.prepare('discussion',body='Independent Discussion',audit_level=2))
        self.assertEqual('saved',self.owner.execute(self.prepare('allow',on=False))['status'])
        self.assertEqual('stopped',audit_state(self.events(),'discussion')['phase'])
        self.assertEqual('execution',audit_state(self.events(),'review')['phase'])
        self.assertEqual('execution',iterative_pending(self.events(),'codex')['role'])
        self.assertEqual('saved',self.owner.execute(self.prepare('allow',on=True))['status'])
        self.assertEqual('stopped',audit_state(self.events(),'discussion')['phase'])

    def test_only_real_discussion_or_assigned_decision_accepts_deep_level(self):
        for level in (0,4,True,'infinite'):
            with self.subTest(level=level),self.assertRaises(ValueError):
                self.prepare('discussion',body='scope',audit_level=level)
        with self.assertRaises(ValueError):self.prepare('chat',body='scope',audit_level=2)
        with self.assertRaises(ValueError):
            self.prepare('decision',body='scope',audit_level='N',assignee='Chưa giao - chỉ ghi nhận')

    def test_changing_discussion_level_invalidates_previously_prepared_target(self):
        a=self.prepare('discussion',body='A',audit_level=2);self.owner.execute(a)
        old=self.prepare('chat',body='Old preview')
        b=self.prepare('discussion',body='B',audit_level=3);self.owner.execute(b)
        self.assertEqual('rejected',self.owner.execute(old)['status'])

    def test_enhanced_decision_waits_for_native_round_after_all_execution(self):
        req=self.prepare('decision',body='Review exactly this artifact',audit_level='N',assignee='Cả hai')
        self.owner.execute(req,confirmation=req['confirmation'])
        events=self.events();index=len(core.fold(events)['messages'])
        for who in ('claude','codex'):
            core._append(core._thread_path('test'),dict(kind='report',**{'from':who},
                decision_index=index,cycle=1,report_type='execution',status='done',artifacts={who:{'fixture':who}}))
        state=iterative_state(self.events())
        self.assertEqual(('audit_preparing',0),(state['phase'],state['audit']['audit_round']))
        self.assertIsNone(iterative_pending(self.events(),'claude'))
        with self.assertRaises(SystemExit):
            core.cmd_report(argparse.Namespace(thread='test',sender='claude',status='done',
                decision_index=index,cycle=1,review=True,verdict='pass'))

    def test_chat_does_not_cancel_original_enhanced_execution_assignment(self):
        req=self.prepare('decision',body='Build scope',audit_level=3,assignee='Codex')
        self.owner.execute(req,confirmation=req['confirmation'])
        self.owner.execute(self.prepare('chat',body='How is it going?'))
        task=iterative_pending(self.events(),'codex')
        self.assertEqual(('execution',1,('codex',)),(task['role'],task['cycle'],task['assignees']))

    def test_stop_audit_blocks_new_scans_without_cancelling_assigned_execution(self):
        req=self.prepare('decision',body='Build scope',audit_level='N',assignee='Codex')
        self.owner.execute(req,confirmation=req['confirmation'])
        stop=self.prepare('audit_stop',audit_scope='review')
        count=len(self.events())
        self.assertEqual('saved',self.owner.execute(stop)['status'])
        self.assertEqual('saved',self.owner.execute(stop)['status'])
        self.assertEqual(count+1,len(self.events()))
        task=iterative_pending(self.events(),'codex')
        self.assertIsNotNone(task)
        self.assertEqual('execution',task['role'])
        self.assertTrue(task['audit']['audit_stopped'])

    def test_stop_receipt_and_old_callback_cannot_target_a_new_decision(self):
        req=self.prepare('decision',body='First',audit_level=2,assignee='Codex')
        self.owner.execute(req,confirmation=req['confirmation'])
        stop=self.prepare('audit_stop',audit_scope='review')
        newer=self.prepare('decision',body='New scope',audit_level=3,assignee='Codex')
        self.owner.execute(newer,confirmation=newer['confirmation'])
        self.assertEqual('rejected',self.owner.execute(stop)['status'])
        self.assertFalse(audit_state(self.events(),'review')['audit_stopped'])
