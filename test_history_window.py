"""CHỐT #360 (3): the automatic history shown when a session or binding changes is bounded.

Unread messages and the content the current work needs are never trimmed; only ordinary, already read
history is, by whole messages. Disposable homes only.
"""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture

BUDGET = traodoi.HISTORY_BUDGET


class HistoryWindowTests(unittest.TestCase):
    setUp = fixture.InitialConnectionTests.setUp
    new_work = fixture.InitialConnectionTests.new_work
    join = fixture.InitialConnectionTests.join      # codex, session "codex-new", --bind
    hook = fixture.InitialConnectionTests.hook      # claude, session "claude-new"

    def run_cli(self, *argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return traodoi.main(['--home', str(self.paths.home), *argv])

    def owner(self, text, *, discussion=False):
        self.run_cli('post', 'first', '--from', 'user', '--text', text, *(['--discussion'] if discussion else []))

    def agent_history(self, count, size=500, sender='claude', mark='OLD', answered=False):
        """Append ordinary agent messages straight to the thread (posting needs live reply grants)."""
        path = traodoi._thread_path('first')
        start = len(self.messages())
        for number in range(start + 1, start + count + 1):
            traodoi._append(path, dict(kind='message', at=traodoi._now(), round=number, agree=False,
                **({'reply_through': number - 1} if answered else {}),  # a real reply records what it answered
                **{'from': sender}, text=f'{mark}_{number:04d}_BEGIN ' + 'x' * size + f' {mark}_{number:04d}_END'))
        traodoi._EVENTS_CACHE.clear()

    def messages(self):
        traodoi._EVENTS_CACHE.clear()
        return traodoi.fold(traodoi._read_events('first'))['messages']

    def read_all(self, agent):
        traodoi._save_cursor(agent, {'first': len(self.messages())})

    def shown(self, text, mark='OLD'):
        """Indices of the ordinary messages printed whole (both of their end markers, on '| ' lines)."""
        found = []
        for index, message in enumerate(self.messages(), 1):
            begin, end = f'{mark}_{index:04d}_BEGIN', f'{mark}_{index:04d}_END'
            if begin in text or end in text:
                self.assertIn('| ' + begin, text, 'a message lost its untrusted-content prefix')
                self.assertIn(end, text, 'a message was cut inside')
                found.append(index)
        return found

    def diagnostics(self, phase):
        path = self.paths.home / 'hook-diagnostics.jsonl'
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
        return [row for row in rows if row.get('phase') == phase]

    def test_join_after_a_binding_change_trims_only_ordinary_read_history(self):
        self.new_work()
        self.agent_history(399)                      # 400 messages, about 215 000 rendered characters
        self.read_all('codex')
        for number in range(5):
            self.owner(f'UNREAD_{number}_' + 'u' * 300)
        text = self.join()
        for number in range(5):
            self.assertEqual(1, text.count(f'UNREAD_{number}_'))
        kept = self.shown(text)
        self.assertTrue(kept)
        self.assertEqual(list(range(kept[0], 401)), kept, 'kept history is not the newest whole messages in a row')
        sizes = [traodoi._rendered_length(message) for message in self.messages()]
        self.assertLessEqual(sum(sizes[index - 1] for index in kept), BUDGET)
        self.assertGreater(sum(sizes[index - 1] for index in kept) + sizes[kept[0] - 2], BUDGET, 'room was left unused')
        # The owner's first Chat was read by an earlier session but never answered by this agent: it is owed
        # a reply, so it stays (once) although it lies far outside the window.
        self.assertEqual(1, text.count('Hello from app'))
        self.assertIn('USER_REPLY_DUE=YES', text)
        trimmed = 399 - len(kept)
        self.assertIn(f'LỊCH SỬ TỰ ĐỘNG ĐÃ LƯỢC {trimmed} tin cũ đã đọc', text)
        self.assertIn('lệnh show first', text)
        row = self.diagnostics('join_context')[-1]
        self.assertEqual((len(kept), trimmed, 5, 1), (row['history_kept'], row['history_trimmed'], row['unread_messages'],
                                                     row['required_messages']))
        self.assertLessEqual(row['history_chars'], BUDGET)
        self.assertGreaterEqual(row['context_length'], len(text))
        self.assertEqual(405, traodoi._load_cursor('codex')['first'])  # delivered, so consumed
        again = self.join()                          # same session: no binding change, no history at all
        self.assertEqual([], self.shown(again))
        self.assertNotIn('LỊCH SỬ TỰ ĐỘNG', again)

    def test_a_read_message_larger_than_the_budget_is_dropped_whole_never_cut(self):
        self.new_work()
        self.agent_history(3, size=300)
        self.agent_history(1, size=BUDGET + 5000)    # the newest read message alone exceeds the budget
        self.read_all('codex')
        text = self.join()
        self.assertEqual([], self.shown(text))
        self.assertNotIn('x' * 1000, text)
        self.assertIn('LỊCH SỬ TỰ ĐỘNG ĐÃ LƯỢC 4 tin cũ đã đọc', text)   # the owner's unanswered Chat is not ordinary history
        self.assertEqual(0, self.diagnostics('join_context')[-1]['history_kept'])

    def test_large_unread_messages_are_delivered_in_full_outside_the_budget(self):
        self.new_work()
        self.agent_history(200)
        self.read_all('codex')
        for number in range(3):
            self.owner(f'BIGUNREAD_{number}_BEGIN ' + 'u' * 40000 + f' BIGUNREAD_{number}_END')
        text = self.join()
        for number in range(3):
            self.assertIn(f'| BIGUNREAD_{number}_BEGIN ', text)
            self.assertIn(f' BIGUNREAD_{number}_END', text)
        self.assertGreater(len(text), 120000)        # no cap on the whole output
        row = self.diagnostics('join_context')[-1]
        self.assertGreater(row['unread_chars'], 120000)
        self.assertLessEqual(row['history_chars'], BUDGET)
        self.assertTrue(self.shown(text))

    def decision_then_history(self, assignee):
        self.new_work()
        self.run_cli('decide', 'first', '--by', 'user', '--assignee', assignee, '--review-until-done',
                     '--text', 'CURRENT_DECISION_BODY ' + 'd' * 3000)
        self.agent_history(300)                      # pushes the decision far outside the window
        self.read_all('codex')

    def test_the_current_decision_outside_the_window_is_shown_once_and_grants_nothing_again(self):
        self.decision_then_history('codex')
        text = self.join()
        self.assertEqual(1, text.count('CURRENT_DECISION_BODY'))
        self.assertNotIn('TRAODOI_DECISION=', text)  # consumed authority is never replayed
        self.assertIn('TRAODOI_TASK=first:2:1:execution', text)
        self.assertNotIn(2, self.shown(text))
        self.assertEqual(1, self.diagnostics('join_context')[-1]['required_messages'])

    def test_the_latest_decision_stays_as_context_for_a_session_it_is_not_assigned_to(self):
        self.decision_then_history('claude')
        text = self.join()
        self.assertEqual(1, text.count('CURRENT_DECISION_BODY'))
        self.assertNotIn('TRAODOI_DECISION=', text)
        self.assertNotIn('TRAODOI_TASK=', text)

    def test_the_owners_active_discussion_request_outside_the_window_stays(self):
        self.new_work()
        self.owner('ACTIVE_DISCUSSION_REQUEST ' + 'q' * 2000, discussion=True)
        self.agent_history(300)
        self.read_all('codex')
        text = self.join()
        self.assertEqual(1, text.count('ACTIVE_DISCUSSION_REQUEST'))
        # Read before: context only, no new assignment (the banner only names the key as "thread:index").
        self.assertNotRegex(text, r'(?m)^TRAODOI_DISCUSSION=first:')
        self.assertIn('LỊCH SỬ TỰ ĐỘNG ĐÃ LƯỢC', text)

    def owed_owner_chat(self, agent):
        """Codex early review 15/11 14:01: the owner asks in Chat, the peer answers with a 70 000-character message,
        an earlier session of this agent read both but never answered, then a new session connects."""
        self.new_work()
        self.agent_history(20, sender=agent, mark='MINE', answered=True)   # this agent answered the earlier messages
        self.owner('CURRENT_OWNER_QUESTION ' + 'q' * 500)
        self.agent_history(1, size=70000, sender='claude' if agent == 'codex' else 'codex', mark='PEER')
        self.read_all(agent)

    def test_an_owner_chat_still_owed_a_reply_stays_although_a_huge_read_message_follows_it(self):
        self.owed_owner_chat('codex')
        text = self.join()
        self.assertEqual(1, text.count('CURRENT_OWNER_QUESTION'))
        self.assertIn('USER_REPLY_DUE=YES', text)
        self.assertNotIn('PEER_0023_BEGIN', text)                # the 70 000-character read message is trimmed whole
        self.assertNotIn('Hello from app', text)                 # answered long ago: ordinary history, outside the window
        row = self.diagnostics('join_context')[-1]
        self.assertEqual((0, 1), (row['unread_messages'], row['required_messages']))
        self.assertEqual(1, self.show_text().count('CURRENT_OWNER_QUESTION'))

    def show_text(self):
        return '\n'.join(self.show())

    def test_the_hook_preview_keeps_the_owed_owner_chat_too(self):
        self.owed_owner_chat('claude')
        before = dict(traodoi._load_cursor('claude'))
        code, out, _ = self.hook('UserPromptSubmit', prompt='kết nối phiên đi')
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertEqual(1, context.count('CURRENT_OWNER_QUESTION'))
        self.assertIn('USER_REPLY_DUE=YES', context)
        self.assertNotRegex(context, '(?m)^TRAODOI_POST_COMMAND=')   # a preview carries no write command
        self.assertEqual(before, traodoi._load_cursor('claude'))
        self.assertEqual(1, self.diagnostics('prompt_context')[-1]['required_messages'])

    def test_hook_preview_is_bounded_keeps_the_join_command_and_consumes_nothing(self):
        self.new_work()
        self.agent_history(399, sender='codex')
        self.read_all('claude')
        self.owner('UNREAD_FOR_CLAUDE')
        before = dict(traodoi._load_cursor('claude'))
        code, out, _ = self.hook('UserPromptSubmit', prompt='kết nối phiên đi')
        self.assertEqual(0, code)
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertIn('TRAODOI_CONNECTION=', context)
        self.assertIn('UNREAD_FOR_CLAUDE', context)
        self.assertIn('LỊCH SỬ TỰ ĐỘNG ĐÃ LƯỢC', context)
        kept = self.shown(context)
        sizes = [traodoi._rendered_length(message) for message in self.messages()]
        self.assertLessEqual(sum(sizes[index - 1] for index in kept), BUDGET)
        for word in ('TRAODOI_DECISION=', 'TRAODOI_DISCUSSION=first:', 'TRAODOI_POST_COMMAND=', 'TRAODOI_TASK='):
            self.assertNotRegex(context, '(?m)^' + word)  # a preview never carries authority or write commands
        self.assertEqual(before, traodoi._load_cursor('claude'))
        row = self.diagnostics('prompt_context')[-1]
        self.assertEqual((True, len(context), len(kept)), (row['changed'], row['context_length'], row['history_kept']))
        self.assertLess(row['context_length'], BUDGET + 20000)   # nothing unread or required is large here

    def test_a_failed_delivery_does_not_move_the_cursor(self):
        self.new_work()
        self.agent_history(50)
        self.read_all('codex')
        self.owner('UNREAD_KEPT')
        before = dict(traodoi._load_cursor('codex'))
        def broken(payload):
            raise OSError('pipe closed')
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            try:
                traodoi.cmd_join(argparse.Namespace(agent='codex', project=str(self.project), session='codex-new',
                                                    bind=True, output_writer=broken))
            except (OSError, SystemExit):
                pass
        self.assertEqual(before, traodoi._load_cursor('codex'))
        self.assertIn('UNREAD_KEPT', self.join())    # still delivered by the next join

    def test_an_explicit_full_read_without_a_budget_still_shows_every_message(self):
        self.new_work()
        self.agent_history(399)
        self.read_all('codex')
        args = argparse.Namespace(agent='codex', project=str(self.project), thread='first', peek=True, quiet=True,
                                  full=True, command_prefix=None)
        text = traodoi._render_read(args)[0]
        self.assertEqual(list(range(2, 401)), self.shown(text))
        self.assertIn('Hello from app', text)
        self.assertNotIn('LỊCH SỬ TỰ ĐỘNG', text)
        self.assertFalse(hasattr(args, 'history_stats'))
        self.assertIn('Hello from app', '\n'.join(self.show()))

    def show(self):
        out = io.StringIO()
        with redirect_stdout(out):
            traodoi.main(['--home', str(self.paths.home), 'show', 'first'])
        return out.getvalue().splitlines()


if __name__ == '__main__':
    unittest.main()
