from test_reply_attribution import assert_policy_context_only
"""Direct greetings take ownership; background notifications never take it back."""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
import subprocess
import unittest

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture


class GreetingHandoverTests(unittest.TestCase):
    setUp = fixture.InitialConnectionTests.setUp
    new_work = fixture.InitialConnectionTests.new_work
    hook = fixture.InitialConnectionTests.hook
    assert_bound = fixture.InitialConnectionTests.assert_bound

    def join(self, agent='codex', session='new', bind=True):
        out = io.StringIO()
        with redirect_stdout(out):
            code = traodoi.cmd_join(argparse.Namespace(agent=agent,
                project=str(self.project), session=session, bind=bind))
        self.assertEqual(0, code)
        return out.getvalue()

    def connection(self, text):
        rows = [v for v in text.splitlines() if v.startswith('TRAODOI_CONNECTION=')]
        self.assertEqual(1, len(rows), text[:1000])
        return json.loads(rows[0].split('=', 1)[1])

    def test_old_background_notification_cannot_reclaim_greeted_session(self):
        self.new_work()
        self.hook('UserPromptSubmit', session='old', prompt='chào')
        self.hook('UserPromptSubmit', session='new', prompt='chào nhé')
        before = self.paths.bindings_file.read_bytes()
        for prompt in ('<task-notification>\n<summary>Watcher completed</summary>\n</task-notification>',
                       '  <task-notification>\nStop hook feedback\n</task-notification>',
                       '[TRAODOI_WAKE] Read the new message'):
            with self.subTest(prompt=prompt):
                self.assertEqual((0, '', ''), self.hook('UserPromptSubmit', session='old', prompt=prompt))
                self.assertEqual(before, self.paths.bindings_file.read_bytes())
                self.assert_bound('claude', 'new')
                self.assertIsNone(bridge.active_channel(self.paths, 'claude', self.project, 'old'))
        # The same old window may take ownership again only on a real direct prompt.
        self.hook('UserPromptSubmit', session='old', prompt='chào lại bạn')
        self.assert_bound('claude', 'old')

    def test_empty_codex_greeting_confirms_actual_binding(self):
        receipt = self.connection(self.join())
        self.assertEqual({'agent': 'codex', 'project': bridge.canonical_project(self.project),
                         'session': 'new', 'channel': '', 'changed': True}, receipt)
        self.assert_bound('codex', 'new')
        self.assertFalse((self.paths.home / 'cursors/codex.json').exists())
        self.assertFalse(self.connection(self.join())['changed'])

    def test_claude_greeting_has_receipt_even_without_work(self):
        code, out, err = self.hook('UserPromptSubmit', prompt='chào nhé')
        self.assertEqual((0, ''), (code, err))
        self.assertTrue(out, 'Greeting must confirm the empty-app connection')
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertEqual('claude-new', self.connection(context)['session'])
        self.assert_bound('claude', 'claude-new')
        self.assertFalse((self.paths.home / 'cursors/claude.json').exists())

    def test_claude_first_greeting_provides_executable_join_without_second_prompt(self):
        self.new_work()
        code, out, err = self.hook('UserPromptSubmit', prompt='chào nhé')
        self.assertEqual((0, ''), (code, err))
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertEqual('first', self.connection(context)['channel'])
        commands = [x.split('=', 1)[1] for x in context.splitlines()
                    if x.startswith('TRAODOI_JOIN_COMMAND=')]
        self.assertEqual(1, len(commands))
        self.assertFalse((self.paths.home / 'cursors/claude.json').exists())
        self.assertNotIn('TRAODOI_POST_COMMAND=', context)
        # Run the exact generated launcher; do not reconstruct its arguments.
        result = subprocess.run(commands[0], shell=os.name != 'nt', capture_output=True,
                                text=True, encoding='utf-8', timeout=15)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('USER_REPLY_DUE=YES', result.stdout)
        self.assertIn('TRAODOI_POST_COMMAND=', result.stdout)
        self.assertEqual({'first': 1}, bridge.read_mapping(self.paths.home / 'cursors/claude.json'))

    def test_codex_handover_confirms_before_history_and_old_wake_cannot_read(self):
        self.new_work()
        self.join(session='old')
        output = self.join(session='new')
        self.assertTrue(output.startswith('TRAODOI_CONNECTION='))
        self.assertTrue(self.connection(output)['changed'])
        self.assertIn('USER_REPLY_DUE=YES', output)
        assert_policy_context_only(self, self.join(session='old', bind=False))
        self.assert_bound('codex', 'new')
        self.assertTrue(self.connection(self.join(session='old'))['changed'])

    def test_claude_handover_keeps_context_already_read_by_old_session(self):
        self.new_work()
        self.join(agent='claude', session='old')
        before = (self.paths.home / 'cursors/claude.json').read_bytes()
        code, out, err = self.hook('UserPromptSubmit', session='new', prompt='chào')
        self.assertEqual((0, ''), (code, err))
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertIn('| Hello from app', context)
        self.assertEqual(before, (self.paths.home / 'cursors/claude.json').read_bytes())
        for grant in ('TRAODOI_DISCUSSION=', 'TRAODOI_DECISION=', 'TRAODOI_REWORK=',
                      'TRAODOI_POST_COMMAND=', 'TRAODOI_ACK_COMMAND='):
            self.assertFalse(any(line.startswith(grant) for line in context.splitlines()))


if __name__ == '__main__':
    unittest.main()
