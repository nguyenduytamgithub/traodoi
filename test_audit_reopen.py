"""SPEC V6.5 C1: the owner's "Mở lại đợt này" makes one new nonce request for the same round."""
import json
import unittest

import test_audit_dispatch as fixtures
import traodoi as core
import traodoi_bridge as bridge
from traodoi_audit import audit_state


class AuditReopenTests(unittest.TestCase):
    setUp = fixtures.AuditDispatchTests.setUp
    events = fixtures.AuditDispatchTests.events
    begin_round = fixtures.AuditDispatchTests.begin_round
    stage = fixtures.AuditDispatchTests.stage

    def expire(self):
        record = self.stage()
        claim = self.dispatch.claim(self.project, record['request_id'], 'claude',
            record['agents']['claude']['attempt_id'], 'primary-claude')
        expired = self.dispatch.manager.expire_due(self.project, now=record['deadline']+1)
        self.assertEqual('expired', expired['status'])
        return expired, claim

    def reopen(self):
        req = self.owner.prepare(str(self.project), 'test', 'audit_reopen', audit_scope='review')
        return req, self.owner.execute(req, confirmation=req['confirmation'])

    def test_owner_reopen_creates_a_new_nonce_request_for_the_same_round(self):
        old, claim = self.expire()
        state = audit_state(self.events(), 'review')
        req, answer = self.reopen()
        self.assertEqual('saved', answer['status'])
        self.assertEqual(old['request_id'], req['payload']['request_id'])
        event = [e for e in self.events() if e.get('kind') == 'audit_reopen'][-1]
        self.assertEqual((req['action_id'], 'user'), (event['owner_action_id'], event['from']))
        fresh = self.stage()
        self.assertNotEqual(old['request_id'], fresh['request_id'])
        self.assertEqual('pending', fresh['status'])
        self.assertNotEqual(old['agents']['claude']['attempt_id'], fresh['agents']['claude']['attempt_id'])
        self.assertEqual(old['audit_scope'], fresh['audit_scope'])
        # The next tick keeps the owner's nonce request; never back to the expired id.
        self.assertEqual(fresh, self.stage())
        after = audit_state(self.events(), 'review')
        self.assertEqual((state['audit_round'], state['cycle']), (after['audit_round'], after['cycle']))
        offer = self.dispatch.offer(self.project, 'claude', 'primary-claude')
        self.assertEqual(fresh['request_id'], offer['request_id'])
        # The old claim/finish/READY never count for the new request.
        bridge.write_mapping_atomic(claim['result_file'], dict(status='uncertain', session_id=None, message='old'))
        with self.assertRaises(ValueError):
            self.dispatch.finish(self.project, old['request_id'], 'claude',
                old['agents']['claude']['attempt_id'], 'primary-claude')
        self.assertEqual(self.before, (self.paths.app_file(self.project).read_bytes(),
            self.paths.bindings_file.read_bytes()))

    def test_reopen_is_refused_unless_the_request_expired(self):
        self.stage()
        with self.assertRaises(ValueError):
            self.owner.prepare(str(self.project), 'test', 'audit_reopen', audit_scope='review')

    def test_reopen_is_refused_once_a_new_request_exists(self):
        self.expire()
        self.assertEqual('saved', self.reopen()[1]['status'])
        self.stage()
        with self.assertRaises(ValueError):
            self.owner.prepare(str(self.project), 'test', 'audit_reopen', audit_scope='review')

    def test_stop_after_preview_blocks_the_reopen(self):
        old, _ = self.expire()
        req = self.owner.prepare(str(self.project), 'test', 'audit_reopen', audit_scope='review')
        stop = self.owner.prepare(str(self.project), 'test', 'audit_stop', audit_scope='review')
        self.assertEqual('saved', self.owner.execute(stop)['status'])
        self.assertEqual('rejected', self.owner.execute(req, confirmation=req['confirmation'])['status'])
        self.assertFalse([e for e in self.events() if e.get('kind') == 'audit_reopen'])

    def test_changed_artifact_needs_a_new_owner_action_with_a_reason(self):
        self.expire()
        self.file.write_bytes(b'changed')
        with self.assertRaises(ValueError) as caught:
            self.owner.prepare(str(self.project), 'test', 'audit_reopen', audit_scope='review')
        self.assertIn('thao tác mới', str(caught.exception))

    def test_reopen_event_without_owner_stamp_is_ignored(self):
        old, _ = self.expire()
        for sender in ('codex', 'user'):
            core._append(core._thread_path('test'), dict(kind='audit_reopen', **{'from': sender},
                origin=old['audit_scope']['origin'], request_id=old['request_id'],
                audit_round=old['audit_scope']['audit_round'], cycle=old['audit_scope']['cycle'],
                input_digest=old['audit_scope']['input_digest'], at=core._now()))
        self.assertEqual(old['request_id'], self.stage()['request_id'])
        self.assertEqual('expired', self.stage()['status'])

    def test_old_child_of_the_expired_request_stays_a_retired_recipient(self):
        old, claim = self.expire()
        bridge.write_mapping_atomic(claim['ready_file'], {**claim['identity'], 'session_id': 'late-old-child',
            'bootstrap_received': True})
        self.reopen()
        self.stage()
        routed = self.dispatch.route(self.project, 'claude', 'late-old-child')
        self.assertIsNotNone(routed)
        self.assertIsNone(routed['task'])

    def test_progress_offers_reopen_only_after_expiry(self):
        from traodoi_audit_ui import audit_progress
        state = audit_state(self.events(), 'review')
        for status in ('expired', 'verify_expired'):
            self.assertTrue(audit_progress(state, status)['can_reopen'])
        for status in ('awaiting_parent', 'awaiting_start', 'uncertain', None):
            self.assertFalse(audit_progress(state, status)['can_reopen'])


import test_telegram_actions as telegram_fixtures


class AuditReopenTelegramTests(telegram_fixtures.ControllerFixture):
    def test_expired_preparation_offers_reopen_and_confirm_saves_owner_event(self):
        from traodoi_audit_dispatch import AuditDispatcher
        self.select()
        paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(paths, self.project, 'test')
        for agent in ('claude', 'codex'):
            bridge.bind_session(paths, agent, self.project, 'primary-'+agent)
        owner = self.controller.owner
        req = owner.prepare(self.project, 'test', 'discussion', body='Rà lại phạm vi', audit_level=2)
        self.assertEqual('saved', owner.execute(req, confirmation=req['confirmation'])['status'])
        dispatch = AuditDispatcher(paths, core=core)
        record = dispatch.prepare(self.project, 'test', 'discussion')
        dispatch.manager.expire_due(self.project, now=record['deadline']+1)
        self.button('Cấu hình')
        self.button('Mở lại đợt Thảo luận')
        self.assertTrue(any('Mở lại đợt 1 bằng yêu cầu mới' in row['parameters'].get('text', '')
            for _, row in self.store.records('out-')))
        self.button('Xác nhận mở lại đợt')
        job = self.jobs()[0]['payload']
        self.assertEqual('audit_reopen', job['request']['action'])
        self.assertEqual('saved', owner.execute(job['request'], confirmation=job['confirmation'])['status'])
        fresh = dispatch.prepare(self.project, 'test', 'discussion')
        self.assertNotEqual(record['request_id'], fresh['request_id'])
        self.assertEqual('pending', fresh['status'])


if __name__ == '__main__':
    unittest.main()
