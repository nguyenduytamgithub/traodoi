"""SPEC V6.5r2 section E: a terminal audit result survives close and an ordinary owner chat/decision.

Before: traodoi_audit.py set phase='cancelled' on close (212) and on any ordinary owner
message/decision for a discussion (217-221), so discussion_result returned None and the owner
lost the final result. Only an ACTIVE audit may be cancelled. Synthetic events, not native proof.
"""
import unittest
from traodoi_audit import audit_state
from test_audit_state import owner,start,first,confirm,execution


def complete_discussion():
    events=[owner(level=2)]
    for _ in range(2):
        start(events);first(events,verdict='clean');confirm(events)
    return events


def chat():return dict(kind='message',**{'from':'user'},text='How is it going?',owner_intent='chat')
def decision():return dict(kind='decision',**{'from':'user'},text='LÀM THEO: x\nGIAO CHO: Codex',assignee='codex')
def close():return dict(kind='meta_update',status='closed')


class TerminalKeepTests(unittest.TestCase):
    def test_complete_discussion_survives_close(self):
        events=complete_discussion()
        self.assertEqual('complete',audit_state(events,'discussion')['phase'])
        events.append(close())
        self.assertEqual('complete',audit_state(events,'discussion')['phase'])

    def test_complete_discussion_survives_ordinary_chat_and_decision(self):
        for extra in (chat,decision):
            with self.subTest(extra=extra.__name__):
                events=complete_discussion();events.append(extra())
                self.assertEqual('complete',audit_state(events,'discussion')['phase'])

    def test_exhausted_and_needs_user_survive_chat(self):
        events=[owner(level=2)]
        for _ in range(2):
            start(events);first(events,verdict='issues');confirm(events,status='disputed')
        events.append(chat())
        self.assertEqual('exhausted',audit_state(events,'discussion')['phase'])
        events=[owner()];start(events);first(events,verdict='issues');confirm(events,status='needs_user',agent='claude')
        events.append(chat())
        self.assertEqual('needs_user',audit_state(events,'discussion')['phase'])

    def test_stopped_survives_close(self):
        events=[owner()];start(events)
        events.append(dict(kind='audit_stop',**{'from':'user'},origin=audit_state(events,'discussion')['origin']))
        events.append(close())
        self.assertEqual('stopped',audit_state(events,'discussion')['phase'])

    def test_active_discussion_is_still_cancelled_by_chat_and_close(self):
        for extra in (chat,close):
            with self.subTest(extra=extra.__name__):
                events=[owner()];start(events);events.append(extra())
                self.assertEqual('cancelled',audit_state(events,'discussion')['phase'])

    def test_complete_review_survives_close(self):
        events=[owner('review',level=2)];execution(events)
        for _ in range(2):
            start(events,'review');first(events,'review','pass')
        self.assertEqual('complete',audit_state(events,'review')['phase'])
        events.append(close())
        self.assertEqual('complete',audit_state(events,'review')['phase'])

    def test_new_discussion_still_replaces_the_old_scope(self):
        events=complete_discussion();events.append(owner(level='N',action='owner-2'))
        state=audit_state(events,'discussion')
        self.assertEqual(('preparing',0),(state['phase'],state['audit_round']))


if __name__=='__main__':
    unittest.main()
