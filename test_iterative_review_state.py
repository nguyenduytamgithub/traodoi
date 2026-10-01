"""Behavioral tests for the event-derived iterative review state."""

import unittest

import traodoi_review


def decision(assignee='codex'):
    return {'kind': 'decision', 'from': 'user', 'assignee': assignee,
            'review_policy': 'iterative_v1', 'text': 'Verify the fixture'}


def report(agent, cycle, report_type='execution', status='done', verdict=None,
           decision_index=1):
    event = {'kind': 'report', 'from': agent, 'decision_index': decision_index,
             'cycle': cycle, 'report_type': report_type, 'status': status}
    if verdict is not None:
        event['verdict'] = verdict
    return event


class IterativeReviewStateTests(unittest.TestCase):
    def test_one_assignee_waits_for_counterpart_review_then_rework(self):
        owner = decision()
        done = report('codex', 1)
        changes = report('claude', 1, 'review', verdict='changes_requested')
        events = [owner]
        initial = traodoi_review.iterative_state(events)
        self.assertEqual((1, 'execution', ('codex',), ('claude',)),
                         (initial['cycle'], initial['phase'], initial['assignees'],
                          initial['reviewers']))
        self.assertIs(owner, initial['trigger'])
        self.assertEqual('execution', traodoi_review.iterative_pending(events, 'codex')['role'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'claude'))

        events.append(done)
        pending = traodoi_review.iterative_pending(events, 'claude')
        self.assertEqual('review', pending['role'])
        self.assertIs(done, pending['trigger'])
        self.assertEqual({'codex': done}, pending['executions'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'codex'))

        events.append(changes)
        pending = traodoi_review.iterative_pending(events, 'codex')
        self.assertEqual((2, 'execution', [changes]),
                         (pending['cycle'], pending['phase'], pending['feedback']))
        self.assertIs(changes, pending['trigger'])
        self.assertEqual({}, pending['executions'])
        self.assertEqual({}, pending['reviews'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'claude'))
        self.assertIsNone(traodoi_review.review_pending(events, 'claude'))

        repair = report('codex', 2)
        passed = report('claude', 2, 'review', verdict='pass')
        events.extend([repair, passed])
        state = traodoi_review.iterative_state(events)
        self.assertEqual((2, 'complete'), (state['cycle'], state['phase']))
        self.assertIs(passed, state['trigger'])
        self.assertEqual({'codex': repair}, state['executions'])
        self.assertEqual({'claude': passed}, state['reviews'])
        for agent in ('codex', 'claude'):
            self.assertIsNone(traodoi_review.iterative_pending(events, agent))

    def test_reverse_assignment_reviews_by_codex(self):
        events = [decision('claude'), report('claude', 1)]
        self.assertEqual('review', traodoi_review.iterative_pending(events, 'codex')['role'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'claude'))

    def test_both_execution_reports_do_not_consume_review_offer(self):
        owner = decision('both')
        codex_done = report('codex', 1)
        claude_done = report('claude', 1)
        events = [owner, codex_done]
        self.assertEqual('execution', traodoi_review.iterative_state(events)['phase'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'codex'))
        self.assertEqual('execution', traodoi_review.iterative_pending(events, 'claude')['role'])
        events.append(claude_done)
        state = traodoi_review.iterative_state(events)
        self.assertEqual('review', state['phase'])
        self.assertIs(claude_done, state['trigger'])
        for agent in ('codex', 'claude'):
            self.assertEqual('review', traodoi_review.iterative_pending(events, agent)['role'])
            self.assertIsNone(traodoi_review.review_pending(events, agent))

        codex_pass = report('codex', 1, 'review', verdict='pass')
        claude_changes = report('claude', 1, 'review', verdict='changes_requested')
        events.append(codex_pass)
        self.assertEqual('review', traodoi_review.iterative_state(events)['phase'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'codex'))
        events.append(claude_changes)
        state = traodoi_review.iterative_state(events)
        self.assertEqual((2, 'execution', [claude_changes]),
                         (state['cycle'], state['phase'], state['feedback']))
        for agent in ('codex', 'claude'):
            self.assertEqual('execution', traodoi_review.iterative_pending(events, agent)['role'])
        events.extend([report('codex', 2), report('claude', 2),
                       report('codex', 2, 'review', verdict='pass')])
        self.assertEqual('review', traodoi_review.iterative_state(events)['phase'])
        claude_pass = report('claude', 2, 'review', verdict='pass')
        events.append(claude_pass)
        state = traodoi_review.iterative_state(events)
        self.assertEqual((2, 'complete'), (state['cycle'], state['phase']))
        self.assertIs(claude_pass, state['trigger'])

    def test_four_cycles_require_fresh_execution_and_review(self):
        events = [decision()]
        for cycle in range(1, 5):
            execution = report('codex', cycle)
            review = report('claude', cycle, 'review',
                            verdict='pass' if cycle == 4 else 'changes_requested')
            events.append(execution)
            self.assertEqual((cycle, 'review'),
                             (traodoi_review.iterative_state(events)['cycle'],
                              traodoi_review.iterative_state(events)['phase']))
            events.append(review)
            state = traodoi_review.iterative_state(events)
            self.assertEqual((cycle, 'complete') if cycle == 4 else (cycle + 1, 'execution'),
                             (state['cycle'], state['phase']))

    def test_needs_user_stops_both_phases_without_advancing_cycle(self):
        for events, agent in (
            ([decision(), report('codex', 1, status='needs_user')], 'codex'),
            ([decision(), report('codex', 1),
              report('claude', 1, 'review', 'needs_user', 'needs_user')], 'claude'),
        ):
            with self.subTest(agent=agent):
                state = traodoi_review.iterative_state(events)
                self.assertEqual((1, 'needs_user'), (state['cycle'], state['phase']))
                self.assertIs(events[-1], state['trigger'])
                for actor in ('codex', 'claude'):
                    self.assertIsNone(traodoi_review.iterative_pending(events, actor))

    def test_close_and_reopen_do_not_revive_old_task_but_new_decision_can_start(self):
        owner = decision()
        close = {'kind': 'meta_update', 'status': 'closed'}
        reopen = {'kind': 'meta_update', 'status': 'open'}
        events = [owner, report('codex', 1), close, reopen]
        state = traodoi_review.iterative_state(events)
        self.assertEqual('cancelled', state['phase'])
        self.assertIs(close, state['trigger'])
        self.assertIsNone(traodoi_review.iterative_pending(events, 'claude'))
        events.extend([{'kind': 'message', 'from': 'user', 'text': 'New scope'}, decision('claude')])
        state = traodoi_review.iterative_state(events)
        self.assertEqual((3, 1, 'execution'),
                         (state['decision_index'], state['cycle'], state['phase']))
        self.assertIs(events[-1], state['trigger'])
        self.assertEqual('execution', traodoi_review.iterative_pending(events, 'claude')['role'])

    def test_latest_owner_decision_controls_policy_and_old_reports(self):
        old = decision()
        new = decision('claude')
        events = [old, report('codex', 1), new, report('claude', 1)]
        state = traodoi_review.iterative_state(events)
        self.assertEqual((2, 'execution', {}),
                         (state['decision_index'], state['phase'], state['executions']))
        self.assertIs(new, state['trigger'])
        self.assertIsNone(traodoi_review.iterative_state([old, {'kind': 'decision', 'from': 'user',
                                                               'assignee': 'codex'}]))
        self.assertIsNone(traodoi_review.iterative_state([decision('none')]))
        self.assertIsNone(traodoi_review.iterative_state([{'kind': 'decision',
                                                         'from': 'claude', 'assignee': 'codex',
                                                         'review_policy': 'iterative_v1'}]))

    def test_invalid_reports_cannot_advance_or_replace_valid_result(self):
        owner = decision()
        invalid = [
            report('claude', 1, 'review', verdict='pass'),  # review before execution
            report('codex', 1, decision_index=True),
            report('codex', 1, decision_index=-1),
            report('codex', 2),
            report('claude', 1),
            report('codex', True),
            report('codex', -1),
            report('codex', 1, status='bogus'),
            report('codex', 1, report_type='review', verdict='pass'),
        ]
        events = [owner, *invalid]
        self.assertEqual('execution', traodoi_review.iterative_state(events)['phase'])
        valid = report('codex', 1)
        events.append(valid)
        events.extend([report('codex', 1, status='needs_user'),
                       report('claude', 1, 'review', verdict='bogus'),
                       report('claude', 1, 'review', verdict='pass', decision_index=2),
                       report('claude', 1, 'review', 'needs_user', verdict='pass')])
        state = traodoi_review.iterative_state(events)
        self.assertEqual('review', state['phase'])
        self.assertEqual({'codex': valid}, state['executions'])
        passed = report('claude', 1, 'review', verdict='pass')
        events.append(passed)
        events.append(report('claude', 1, 'review', verdict='changes_requested'))
        state = traodoi_review.iterative_state(events)
        self.assertEqual('complete', state['phase'])
        self.assertEqual({'claude': passed}, state['reviews'])

    def test_legacy_review_behavior_remains_available(self):
        owner = {'kind': 'decision', 'from': 'user', 'assignee': 'codex'}
        done = {'kind': 'report', 'from': 'codex', 'decision_index': 1,
                'status': 'done', 'report_type': 'execution'}
        self.assertIsNone(traodoi_review.iterative_state([owner, done]))
        self.assertIs(done, traodoi_review.review_pending([owner, done], 'claude')['report'])


if __name__ == '__main__':
    unittest.main()
