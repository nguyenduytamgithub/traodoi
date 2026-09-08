"""Expiry-drain evidence tests: memory histories and explicitly injected access."""
from copy import deepcopy
from contextlib import redirect_stdout
import argparse
import io
import importlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch


class AccessEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_access'),
                             'D2 needs exact durable drain grants')
        self.a = importlib.import_module('traodoi_access')
        self.scope = self.a.ThreadScope('C:/fixture/home', 'C:/fixture/project', 'work', 'h'.encode().hex() * 32)
        self.active = self.a.AccessSnapshot(True, 'a' * 32, 7, 'b' * 64)
        self.expired = self.a.AccessSnapshot(False, 'a' * 32, 8, 'b' * 64)
        self.events = [{'kind': 'meta', 'id': 'work', 'project': 'C:/fixture/project'},
                       {'kind': 'message', 'from': 'user', 'text': 'request', 'reply_protocol': 2}]

    def reply(self, events=None, *, agent='codex', source=1, through=1, grant_id='c' * 32, access=None):
        return self.a.reply_grant(self.events if events is None else events, self.scope, agent,
                                  source, through, self.active if access is None else access, grant_id)

    def decision(self):
        return {'kind': 'decision', 'from': 'user', 'assignee': 'codex', 'text': 'approved work'}

    def test_snapshot_and_scope_are_strict_and_inactive_cannot_issue(self):
        for active, revision in ((1, 7), ('true', 7), (True, False), (True, 0)):
            with self.assertRaises(self.a.AccessEvidenceError):
                self.a.AccessSnapshot(active, 'a' * 32, revision, 'b' * 64)
        with self.assertRaises(self.a.AccessDenied):
            self.reply(access=self.expired)
        with self.assertRaises(self.a.AccessEvidenceError):
            self.a.ThreadScope('', 'C:/fixture/project', 'work', 'd' * 64)

    def test_reply_grant_binds_exact_context_source_and_frozen_snapshot(self):
        grant = self.reply()
        events = self.events + [grant]
        self.assertEqual(grant, self.a.find_reply_grant(events, self.scope, 'codex', 1))
        self.assertIsNone(self.a.find_reply_grant(events, self.scope, 'claude', 1))
        self.assertIsNone(self.a.find_reply_grant(events, self.scope, 'codex', 0))
        for changed in ('home', 'project', 'thread', 'history_id'):
            values = dict(self.scope.__dict__)
            values[changed] = 'e' * 64 if changed == 'history_id' else values[changed] + '-other'
            other = self.a.ThreadScope(**values)
            self.assertIsNone(self.a.find_reply_grant(events, other, 'codex', 1))

    def test_grant_is_not_usable_before_it_is_appended(self):
        self.reply()
        self.assertIsNone(self.a.find_reply_grant(self.events, self.scope, 'codex', 1))

    def test_wrong_source_or_snapshot_cannot_issue(self):
        for source, through in ((0, 1), (2, 2), (1, 0), (1, 2), (True, 1), (1, True)):
            with self.subTest(source=source, through=through), self.assertRaises(self.a.AccessEvidenceError):
                self.reply(source=source, through=through)
        with self.assertRaises(self.a.AccessEvidenceError):
            self.reply(agent='user')

    def test_two_snapshots_of_one_obligation_allow_only_one_post_ack_or_consensus(self):
        first = self.reply()
        events = self.events + [first, {'kind': 'message', 'from': 'claude', 'text': 'context', 'reply_protocol': 2}]
        second = self.reply(events, through=2, grant_id='d' * 32)
        self.assertEqual(first['obligation_id'], second['obligation_id'])
        events.append(second)
        for kind in ('message', 'reply_ack'):
            for chosen, through in ((first, 1), (second, 2)):
                receipt = {'kind': kind, 'from': 'codex', 'reply_through': through,
                           **self.a.receipt_fields(chosen, drained=True)}
                consumed = events + [receipt]
                self.assertIsNone(self.a.find_reply_grant(consumed, self.scope, 'codex', 1))
                self.assertIsNone(self.a.find_reply_grant(consumed, self.scope, 'codex', 2))

    def test_legacy_exact_reply_receipt_also_consumes_obligation(self):
        grant = self.reply()
        for kind in ('message', 'reply_ack'):
            events = self.events + [grant, {'kind': kind, 'from': 'codex', 'reply_through': 1}]
            self.assertIsNone(self.a.find_reply_grant(events, self.scope, 'codex', 1))

    def test_agents_have_separate_retained_obligations(self):
        a = self.reply()
        events = self.events + [a]
        b = self.reply(events, agent='claude', grant_id='d' * 32)
        events += [b, {'kind': 'message', 'from': 'codex', 'reply_through': 1,
                       **self.a.receipt_fields(a, drained=True)}]
        self.assertIsNone(self.a.find_reply_grant(events, self.scope, 'codex', 1))
        self.assertEqual(b, self.a.find_reply_grant(events, self.scope, 'claude', 1))

    def test_late_drain_never_seeds_a_new_reply_grant(self):
        original = self.reply()
        events = self.events + [original, {'kind': 'message', 'from': 'codex', 'text': 'late',
                                           'reply_through': 1, **self.a.receipt_fields(original, drained=True)}]
        with self.assertRaises(self.a.AccessDenied):
            self.reply(events, agent='claude', source=2, through=2)

    def test_source_or_pregrant_history_rewrite_invalidates_evidence(self):
        events = self.events + [self.reply()]
        for index, field in ((0, 'project'), (1, 'text')):
            changed = deepcopy(events)
            changed[index][field] = 'replaced'
            with self.assertRaises(self.a.AccessEvidenceError):
                self.a.find_reply_grant(changed, self.scope, 'codex', 1)

    def test_malformed_grants_do_not_coerce_or_get_ignored(self):
        grant = self.reply()
        for field, value in (('schema', True), ('snapshot', True), ('source_index', 0),
                             ('grant_id', 'fake'), ('obligation_id', '0' * 64),
                             ('prefix_hash', '0' * 64), ('extra', None)):
            bad = deepcopy(grant)
            bad[field] = value
            with self.subTest(field=field), self.assertRaises(self.a.AccessEvidenceError):
                self.a.find_reply_grant(self.events + [bad], self.scope, 'codex', 1)

    def test_consumed_source_cannot_be_minted_again_while_active(self):
        grant = self.reply()
        events = self.events + [grant, {'kind': 'reply_ack', 'from': 'codex', 'reply_through': 1,
                                       **self.a.receipt_fields(grant, drained=False)}]
        with self.assertRaises(self.a.AccessDenied):
            self.reply(events, through=1, grant_id='e' * 32)

    def test_malformed_drain_receipts_cannot_be_treated_as_active_messages(self):
        for value in ('true', 1, None, []):
            bad = self.events + [{'kind': 'message', 'from': 'claude', 'text': 'late',
                                  'license_drain': value}]
            with self.subTest(value=value), self.assertRaises(self.a.AccessEvidenceError):
                self.reply(bad, source=2, through=2)
        bad = self.events + [{'kind': 'reply_ack', 'from': 'codex', 'reply_through': 1,
                              'license_grant_id': []}]
        with self.assertRaises(self.a.AccessEvidenceError):
            self.a.find_reply_grant(bad, self.scope, 'codex', 1)

    def test_new_assignment_carries_atomic_exact_preexpiry_proof(self):
        event = self.a.assigned_decision(self.events, self.scope, self.decision(), self.active, 'd' * 32)
        self.assertIn('license_assignment', event)
        events = self.events + [event]
        proof = self.a.find_assignment_grant(events, self.scope, 'codex', 2)
        self.assertEqual(event['license_assignment'], proof)
        self.assertIsNone(self.a.find_assignment_grant(events, self.scope, 'claude', 2))
        self.assertIsNone(self.a.find_assignment_grant(events, self.scope, 'codex', 1))

    def test_assignment_proof_preserves_both_assigned_and_is_not_cursor_or_report(self):
        decision = self.decision() | {'assignee': 'both'}
        event = self.a.assigned_decision(self.events, self.scope, decision, self.active, 'd' * 32)
        events = self.events + [event]
        for agent in ('codex', 'claude'):
            self.assertIsNotNone(self.a.find_assignment_grant(events, self.scope, agent, 2))
        legacy = self.events + [decision, {'kind': 'report', 'from': 'codex', 'decision_index': 2, 'status': 'done'}]
        self.assertIsNone(self.a.find_assignment_grant(legacy, self.scope, 'codex', 2))

    def test_legacy_assignment_can_only_be_captured_while_active(self):
        events = self.events + [self.decision()]
        with self.assertRaises(self.a.AccessDenied):
            self.a.assignment_grant(events, self.scope, 2, self.expired, 'd' * 32)
        proof = self.a.assignment_grant(events, self.scope, 2, self.active, 'd' * 32)
        self.assertEqual(proof, self.a.find_assignment_grant(events + [proof], self.scope, 'codex', 2))

    def test_ordinary_agent_none_or_legacy_unassigned_decision_never_proves_execution(self):
        for change in ({'kind': 'message'}, {'from': 'claude'}, {'assignee': 'none'}, {'assignee': None}):
            decision = self.decision() | change
            with self.assertRaises(self.a.AccessEvidenceError):
                self.a.assigned_decision(self.events, self.scope, decision, self.active, 'd' * 32)

    def test_modified_assignment_payload_or_assignee_rejects_old_proof(self):
        event = self.a.assigned_decision(self.events, self.scope, self.decision(), self.active, 'd' * 32)
        for field in ('text', 'assignee'):
            changed = deepcopy(event)
            changed[field] = 'changed'
            with self.assertRaises(self.a.AccessEvidenceError):
                self.a.find_assignment_grant(self.events + [changed], self.scope, 'codex', 2)

    def test_report_receipts_do_not_consume_reply_or_restore_decision_freshness(self):
        grant = self.reply()
        events = self.events + [grant, {'kind': 'report', 'from': 'codex', 'decision_index': 1,
                                      'status': 'done', 'license_grant_id': grant['grant_id']}]
        self.assertEqual(grant, self.a.find_reply_grant(events, self.scope, 'codex', 1))
        self.assertIsNone(self.a.find_assignment_grant(events, self.scope, 'codex', 1))


class AccessControllerTests(unittest.TestCase):
    decision = AccessEvidenceTests.decision

    def setUp(self):
        AccessEvidenceTests.setUp(self)
        self.status = self.active
        self.gate_error = None
        self.gate_lock = threading.Lock()
        self.gate_held = False
        self.assertIsNotNone(getattr(self.a, 'AccessController', None), 'Injected access gate is not implemented')
        self.controller = self.a.AccessController(self.gate)
        self.appends = []

    def gate(self, callback):
        with self.gate_lock:
            if self.gate_error:
                raise self.gate_error
            self.gate_held = True
            try:
                return callback(self.status)
            finally:
                self.gate_held = False

    def append(self, event):
        self.appends.append(deepcopy(event))
        self.events.append(deepcopy(event))

    def offer(self):
        return self.controller.reply_offer(self.events, self.scope, 'codex', 1, 1, self.append)

    def record(self, snapshot=1):
        event = {'kind': 'message', 'from': 'codex', 'reply_through': snapshot, 'text': 'reply'}
        return self.controller.record_reply(self.events, self.scope, 'codex', 1, snapshot, event, self.append)

    def test_new_right_append_runs_inside_gate_after_valid_snapshot(self):
        observed = []
        self.controller.new_work(lambda snapshot: observed.append((self.gate_held, snapshot)))
        self.assertEqual(observed, [(True, self.active)])
        self.status = self.expired
        with self.assertRaises(self.a.AccessDenied):
            self.controller.new_work(lambda snapshot: self.fail('expired callback ran'))

    def test_issue_append_failure_is_propagated_and_not_retried(self):
        error = OSError('durable grant append failed')
        calls = []
        def fail(event):
            calls.append(event)
            self.assertTrue(self.gate_held)
            raise error
        with self.assertRaises(OSError) as caught:
            self.controller.reply_offer(self.events, self.scope, 'codex', 1, 1, fail)
        self.assertIs(caught.exception, error)
        self.assertEqual(1, len(calls))
        self.assertEqual(2, len(self.events))

    def test_storage_unavailable_mints_no_rights_but_retained_reply_drains(self):
        self.gate_error = PermissionError('machine state denied')
        self.assertIsNone(self.offer())
        self.assertEqual([], self.appends)

        with self.assertRaises(self.a.AccessDenied):
            self.record()
        self.gate_error = None
        grant = self.offer()
        self.gate_error = PermissionError('machine state denied')
        recorded = self.record()
        self.assertEqual(grant['grant_id'], recorded['license_grant_id'])
        self.assertTrue(recorded['license_drain'])
        with self.assertRaises(self.a.AccessDenied):
            self.record()

    def test_expired_offer_reprints_only_original_frozen_snapshot(self):
        original = self.offer()
        self.events.append({'kind': 'message', 'from': 'claude', 'text': 'new context'})
        self.status = self.expired
        repeated = self.controller.reply_offer(self.events, self.scope, 'codex', 1, 2, self.append)
        self.assertEqual(original, repeated)
        self.assertEqual(1, len(self.appends))

    def test_preview_never_issues_but_can_observe_retained_grant(self):
        self.assertIsNone(self.controller.reply_offer(self.events, self.scope, 'codex', 1, 1,
                                                     self.append, allow_issue=False))
        grant = self.offer()
        self.assertEqual(grant, self.controller.reply_offer(self.events, self.scope, 'codex', 1, 1,
                                                          self.append, allow_issue=False))

    def test_failed_reply_append_does_not_fall_back_to_another_append(self):
        self.offer()
        calls = []
        def fail(record):
            calls.append(record)
            raise OSError('reply append failed')
        record = {'kind': 'message', 'from': 'codex', 'reply_through': 1, 'text': 'body'}
        with self.assertRaises(OSError):
            self.controller.record_reply(self.events, self.scope, 'codex', 1, 1, record, fail)
        self.assertEqual(1, len(calls))
        self.assertIsNotNone(self.a.find_reply_grant(self.events, self.scope, 'codex', 1))

    def test_gate_expiry_race_has_one_serialized_result(self):
        # The expiry writer and grant issuance use the same injected machine lock.
        self.gate_lock.acquire()
        worker = threading.Thread(target=self.offer)
        worker.start()
        self.status = self.expired
        self.gate_lock.release()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual([], self.appends)

    def test_unread_preexpiry_assignment_retains_exact_report_path_when_unavailable(self):
        event = self.controller.new_decision(self.events, self.scope, self.decision(), self.append)
        self.gate_error = PermissionError('storage offline')
        proof = self.controller.assignment_offer(self.events, self.scope, 'codex', 2, self.append)
        self.assertEqual(event['license_assignment'], proof)
        self.assertEqual(1, len(self.appends))
        report = {'kind': 'report', 'from': 'codex', 'decision_index': 2, 'status': 'done'}
        result = self.controller.record_report(self.events, self.scope, 'codex', 2, report, self.append)
        self.assertEqual(proof['grant_id'], result['license_grant_id'])
        self.assertTrue(result['license_drain'])

    def test_unmarked_assignment_after_expiry_cannot_create_report_proof(self):
        self.events.append(self.decision())
        self.status = self.expired
        self.assertIsNone(self.controller.assignment_offer(self.events, self.scope, 'codex', 2, self.append))
        self.assertEqual([], self.appends)

    def test_active_post_without_source_does_not_mint_drain_right(self):
        record = {'kind': 'message', 'from': 'codex', 'reply_through': 1, 'text': 'active debate'}
        saved = self.controller.record_reply(self.events, self.scope, 'codex', None, 1, record, self.append)
        self.assertEqual(record | {'license_drain': False}, saved)
        self.assertEqual([saved], self.appends)
        self.status = self.expired
        with self.assertRaises(self.a.AccessDenied):
            self.controller.record_reply(self.events, self.scope, 'claude', None, 1, record, self.append)
        self.assertEqual([saved], self.appends)


class AccessHandlerTests(unittest.TestCase):
    def setUp(self):
        import traodoi
        self.t = traodoi
        self.a = importlib.import_module('traodoi_access')
        self.assertIsNotNone(getattr(traodoi, 'configure_access', None), 'Access handlers are not wired')
        self.temporary = tempfile.TemporaryDirectory(prefix='traodoi-access-test-')
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.project = self.home / 'project'
        self.project.mkdir()
        self.t._set_bus(self.home)
        self.t._ensure_dirs()
        self.status = self.a.AccessSnapshot(True, 'a' * 32, 1, 'b' * 64)
        self.controller = self.a.AccessController(lambda callback: callback(self.status))
        previous = self.t.configure_access(self.controller)
        self.addCleanup(self.t.configure_access, previous)
        self.path = self.home / 'threads' / 'work.jsonl'
        self.path.write_text(json.dumps({'kind': 'meta', 'id': 'work', 'title': 'fixture',
                              'project': os.path.normcase(str(self.project.resolve())), 'max_rounds': 3,
                              'decider': 'user', 'debate_allowed': True}) + '\n' +
                             json.dumps({'kind': 'message', 'from': 'user', 'text': 'request',
                                         'reply_protocol': 2}) + '\n', encoding='utf-8')
        self.t._EVENTS_CACHE.clear()

    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            self.t.main(['--home', str(self.home), *args], access_controller=self.controller)
        return out.getvalue()

    def read(self, agent='codex', *, peek=False):
        return self.t._render_read(argparse.Namespace(agent=agent, project=str(self.project), thread='work',
                                                     peek=peek, quiet=True, full=False))[0]

    def expire(self):
        self.status = self.a.AccessSnapshot(False, 'a' * 32, 2, 'b' * 64)

    def events(self):
        return [json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines()]

    def test_expired_owner_handlers_reject_event_mutation_but_history_and_close_remain(self):
        self.expire()
        commands = [('post', 'work', '--from', 'user', '--text', 'new'),
                    ('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'new'),
                    ('allow', 'work', '--by', 'user'), ('extend', 'work', '--by', 'user')]
        original = self.path.read_bytes()
        for args in commands:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.run_cli(*args)
            self.assertEqual(original, self.path.read_bytes())
        self.assertIn('request', self.run_cli('show', 'work'))
        self.run_cli('close', 'work', '--by', 'user')
        closed = self.path.read_bytes()
        with self.assertRaises(SystemExit):
            self.run_cli('reopen', 'work', '--by', 'user')
        self.assertEqual(closed, self.path.read_bytes())

    def test_preexpiry_reply_drains_once_without_issuing_peer_reply_rights(self):
        self.assertIn('TRAODOI_POST_COMMAND=', self.read())
        self.expire()
        result = self.run_cli('post', 'work', '--from', 'codex', '--reply-through', '1', '--text', 'late reply')
        self.assertIn('TRAODOI_POST_SAVED', result)
        self.assertTrue(self.events()[-1]['license_drain'])
        after = self.path.read_bytes()
        with self.assertRaises(SystemExit):
            self.run_cli('ack', 'work', '--from', 'codex', '--reply-through', '1')
        self.assertEqual(after, self.path.read_bytes())
        peer = self.read('claude')
        self.assertNotIn('TRAODOI_POST_COMMAND=', peer)
        self.assertIn('DEBATE_REPLY_ALLOWED=NO', peer)

    def test_unissued_expired_snapshot_cannot_post_or_ack(self):
        self.expire()
        for command in ('post', 'ack'):
            args = [command, 'work', '--from', 'codex', '--reply-through', '1']
            if command == 'post':
                args += ['--text', 'unissued']
            before = self.path.read_bytes()
            with self.assertRaises(SystemExit):
                self.run_cli(*args)
            self.assertEqual(before, self.path.read_bytes())
        self.assertNotIn('TRAODOI_POST_COMMAND=', self.read())

    def test_expired_read_reprints_old_snapshot_without_incrementing_message_indices(self):
        self.read()
        self.run_cli('post', 'work', '--from', 'claude', '--reply-through', '1', '--text', 'active context')
        self.expire()
        output = self.read()
        from test_reply_attribution import command_source
        command = next(line.split('=', 1)[1] for line in output.splitlines() if line.startswith('TRAODOI_POST_COMMAND='))
        self.assertIn('--reply-through 1', command_source(command))
        self.assertEqual(2, len(self.t.fold(self.events())['messages']))

    def test_unread_preexpiry_assignment_delivers_after_expiry_and_reports_after_close(self):
        self.run_cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'assigned work')
        self.expire()
        output = self.read()
        self.assertIn('TRAODOI_DECISION=work:2', output)
        self.assertIn('TRAODOI_REPORT_COMMAND=', output)
        self.run_cli('close', 'work', '--by', 'user')
        for status in ('needs_user', 'done'):
            self.assertIn('TRAODOI_REPORT_SAVED', self.run_cli('report', 'work', '--from', 'codex',
                          '--decision-index', '2', '--status', status, '--text', status))
            before = self.path.read_bytes()
            with self.assertRaises(SystemExit):
                self.run_cli('report', 'work', '--from', 'codex', '--decision-index', '2', '--status', status, '--text', status)
            self.assertEqual(before, self.path.read_bytes())

    def test_peek_does_not_capture_legacy_assignment_and_expiry_cannot_revive_it(self):
        self.t._append(self.path, {'kind': 'decision', 'from': 'user', 'assignee': 'codex', 'text': 'legacy'})
        before = self.path.read_bytes()
        self.assertNotIn('TRAODOI_DECISION=', self.read(peek=True))
        self.assertEqual(before, self.path.read_bytes())
        self.expire()
        self.assertNotIn('TRAODOI_DECISION=', self.read())
        self.assertEqual(before, self.path.read_bytes())

    def test_late_execution_done_enables_only_exact_current_review(self):
        self.run_cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'assigned work')
        self.expire()
        self.run_cli('report', 'work', '--from', 'codex', '--decision-index', '2', '--status', 'done', '--text', 'done')
        self.assertIn('TRAODOI_REVIEW_PENDING=work:2', self.read('claude'))
        self.run_cli('report', 'work', '--from', 'claude', '--decision-index', '2', '--status', 'needs_user', '--review', '--text', 'review')
        self.assertNotIn('TRAODOI_REVIEW_PENDING=', self.read('claude'))
        with self.assertRaises(SystemExit):
            self.run_cli('report', 'work', '--from', 'claude', '--decision-index', '2', '--status', 'done', '--review', '--text', 'duplicate')

    def test_wake_eligibility_never_mints_and_requires_retained_right_after_expiry(self):
        before = self.path.read_bytes()
        self.assertTrue(self.t.licensed_actionable('codex', 'work', project=str(self.project)))
        self.assertEqual(before, self.path.read_bytes())
        self.expire()
        self.assertFalse(self.t.licensed_actionable('codex', 'work', project=str(self.project)))
        self.status = self.a.AccessSnapshot(True, 'a' * 32, 3, 'b' * 64)
        self.read()
        self.expire()
        self.assertTrue(self.t.licensed_actionable('codex', 'work', project=str(self.project)))
        self.run_cli('ack', 'work', '--from', 'codex', '--reply-through', '1')
        self.assertFalse(self.t.licensed_actionable('codex', 'work', project=str(self.project)))

    def test_wake_assignment_after_expiry_requires_unread_exact_proof(self):
        self.run_cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'work')
        self.expire()
        self.assertTrue(self.t.licensed_actionable('codex', 'work', seen=1, project=str(self.project)))
        self.assertFalse(self.t.licensed_actionable('codex', 'work', seen=2, project=str(self.project)))
        self.assertFalse(self.t.licensed_actionable('claude', 'work', seen=1, project=str(self.project)))
        self.assertFalse(self.t.licensed_actionable('codex', 'work', seen=1, project=str(self.home)))

    def test_bridge_filters_unavailable_rights_without_queue_receipt_or_launch(self):
        import traodoi_bridge as bridge
        paths = bridge.RuntimePaths(self.home)
        bridge.touch_app(paths, self.project, 'work')
        bridge.bind_session(paths, 'codex', self.project, 'codex-fixture')
        bridge.bind_session(paths, 'claude', self.project, 'claude-fixture')
        self.expire()
        calls = []
        eligibility = lambda agent, channel: self.t.licensed_actionable(agent, channel, project=str(self.project))
        result = bridge.queue_codex_once(paths, self.project, runner=lambda *a, **k: calls.append(a),
                                        executable='fixture-only.exe', eligible=eligibility)
        self.assertEqual('IDLE', result.status)
        self.assertEqual([], calls)
        self.assertFalse(paths.codex_wake_file(self.project).exists())
        self.assertFalse(bridge.wait_for_unread(paths, self.project, 'claude-fixture', timeout=0,
                                               eligible=eligibility))
        self.status = self.a.AccessSnapshot(True, 'a' * 32, 3, 'b' * 64)
        self.assertTrue(bridge.wait_for_unread(paths, self.project, 'claude-fixture', timeout=0,
                                              eligible=eligibility))

    def test_failed_grant_append_emits_nothing_and_does_not_advance_cursor(self):
        output = io.StringIO()
        original = self.path.read_bytes()
        args = argparse.Namespace(agent='codex', project=str(self.project), thread='work',
                                  peek=False, quiet=True, full=False, output_writer=output.write)
        with patch.object(self.t, '_append', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.t._deliver_read(args)
        self.assertEqual('', output.getvalue())
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual({}, self.t._load_cursor('codex'))

    def test_failed_output_retains_grant_but_never_advances_decision_cursor(self):
        self.run_cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'work')
        def fail(_payload):
            raise OSError('output unavailable')
        args = argparse.Namespace(agent='codex', project=str(self.project), thread='work',
                                  peek=False, quiet=True, full=False, output_writer=fail)
        with self.assertRaises(OSError):
            self.t._deliver_read(args)
        self.assertEqual({}, self.t._load_cursor('codex'))
        self.expire()
        self.assertIn('TRAODOI_DECISION=work:2', self.read())

    def test_reply_readback_uncertainty_emits_no_saved_receipt_and_cannot_replay(self):
        self.read()
        self.expire()
        original = self.t._access_append
        def uncertain(thread_id, events, record):
            original(thread_id, events, record)
            raise OSError('readback response lost')
        out = io.StringIO()
        with redirect_stdout(out), patch.object(self.t, '_access_append', side_effect=uncertain):
            with self.assertRaises(OSError):
                self.run_cli('ack', 'work', '--from', 'codex', '--reply-through', '1')
        self.assertNotIn('TRAODOI_ACK_SAVED', out.getvalue())
        self.assertEqual(1, sum(event.get('kind') == 'reply_ack' for event in self.events()))
        with self.assertRaises(SystemExit):
            self.run_cli('ack', 'work', '--from', 'codex', '--reply-through', '1')

    def test_two_issued_snapshots_share_one_obligation_and_racing_consumers_save_once(self):
        self.read()
        self.run_cli('post', 'work', '--from', 'claude', '--reply-through', '1', '--text', 'context')
        self.read()
        grants = [event for event in self.events() if event.get('kind') == 'license_grant'
                  and event.get('agent') == 'codex']
        self.assertEqual([1, 2], [grant['snapshot'] for grant in grants])
        self.assertEqual(grants[0]['obligation_id'], grants[1]['obligation_id'])
        self.expire()
        start = threading.Barrier(3)
        results = []
        def consume(snapshot):
            start.wait(timeout=2)
            try:
                self.t.cmd_ack(argparse.Namespace(thread='work', sender='codex', reply_through=snapshot))
                results.append('saved')
            except SystemExit:
                results.append('rejected')
        workers = [threading.Thread(target=consume, args=(snapshot,)) for snapshot in (1, 2)]
        with redirect_stdout(io.StringIO()):
            for worker in workers:
                worker.start()
            start.wait(timeout=2)
            for worker in workers:
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
        self.assertCountEqual(['saved', 'rejected'], results)
        self.assertEqual(1, sum(event.get('kind') == 'reply_ack' for event in self.events()))

    def test_replaced_history_identity_cannot_reuse_preexpiry_grant(self):
        self.read()
        copied = self.home / 'copy.jsonl'
        copied.write_bytes(self.path.read_bytes())
        os.replace(copied, self.path)
        self.expire()
        self.assertNotIn('TRAODOI_POST_COMMAND=', self.read())
        with self.assertRaises(SystemExit):
            self.run_cli('post', 'work', '--from', 'codex', '--reply-through', '1', '--text', 'replay')

    def test_project_mismatch_read_cannot_append_grants(self):
        before = self.path.read_bytes()
        args = argparse.Namespace(agent='codex', project=str(self.home), thread='work',
                                  peek=False, quiet=True, full=False)
        self.assertEqual('', self.t._render_read(args)[0])
        self.assertEqual(before, self.path.read_bytes())

    def test_next_without_exact_live_session_is_preview_and_preserves_cursor(self):
        import traodoi_bridge as bridge
        self.run_cli('decide', 'work', '--by', 'user', '--assignee', 'codex', '--text', 'work')
        self.expire()
        paths = bridge.RuntimePaths(self.home)
        for mode in ('absent', 'wrong', 'stale'):
            if mode != 'absent':
                bridge.touch_app(paths, self.project, 'work')
                bridge.bind_session(paths, 'codex', self.project, 'owned')
            if mode == 'stale':
                bridge.touch_app(paths, self.project, 'work', now=1)
            args = ['next', '--for', 'codex', '--project', str(self.project), '--timeout', '1', '--quiet']
            if mode != 'absent':
                args += ['--session', 'wrong' if mode == 'wrong' else 'owned']
            with self.subTest(mode=mode):
                output = self.run_cli(*args)
                self.assertNotIn('TRAODOI_DECISION=', output)
                self.assertEqual({}, self.t._load_cursor('codex'))
        bridge.touch_app(paths, self.project, 'work')
        output = self.run_cli('next', '--for', 'codex', '--project', str(self.project),
                              '--session', 'owned', '--timeout', '1', '--quiet')
        self.assertIn('TRAODOI_DECISION=work:2', output)
        self.assertEqual({'work': 2}, self.t._load_cursor('codex'))

    def test_gui_bootstrap_recovery_also_recovers_actual_handler_gate(self):
        from traodoi_gui_license import GuiLicenseSession
        from test_traodoi_gui_license import Scheduler
        runtime = Mock(controller=self.controller)
        runtime.status.return_value = dict(used_ms=0, trial_expired=False,
                                          activation_active=False, error=None)
        provider = Mock(side_effect=[OSError('bootstrap unavailable'), runtime, runtime])
        fake_module = SimpleNamespace(get_runtime=provider)
        self.t.configure_access(None)
        with patch.dict(sys.modules, traodoi_runtime=fake_module):
            failed = self.t._access_controller()
            with self.assertRaises(self.a.AccessDenied):
                failed.new_work(lambda snapshot: self.fail('unavailable access ran'))
            session = GuiLicenseSession(Scheduler(), provider, lambda session: None)
            try:
                self.assertTrue(session.active)
                with redirect_stdout(io.StringIO()):
                    self.t.cmd_post(argparse.Namespace(thread='work', sender='user', agree=False,
                        text='recovered request', file=None, reply_through=None))
                self.assertEqual('recovered request', self.events()[-1]['text'])
                self.assertIs(self.controller, self.t._access_controller())
            finally:
                session.close()


if __name__ == '__main__':
    unittest.main()
