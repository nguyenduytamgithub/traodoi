from test_reply_attribution import assert_policy_context_only
"""A direct greeting may select one live app in the same Git repository."""
import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr

import test_hook_worktree as fixture
import traodoi
import traodoi_bridge as bridge


class DirectWorktreeHandoverTests(unittest.TestCase):
    setUp = fixture.HookWorktreeTests.setUp
    git = fixture.HookWorktreeTests.git
    hook = fixture.HookWorktreeTests.hook
    append = fixture.HookWorktreeTests.append

    def join(self, agent='codex', session='new', bind=True, project=None, success=True):
        output, errors = io.StringIO(), io.StringIO()
        args = ['--home', str(self.home), 'join', '--as', agent,
                '--project', str(project or self.worktree), '--session', session]
        with redirect_stdout(output), redirect_stderr(errors):
            code = traodoi.main(args + (['--bind'] if bind else []))
        self.assertEqual(0 if success else 2, code)
        if not success:
            self.assertIn('TRAODOI_JOIN_ERROR=', errors.getvalue())
        return output.getvalue()

    def assert_owner(self, agent, session, project=None):
        project = project or self.home
        key = agent + '_session'
        self.assertEqual(session, bridge.read_mapping(self.paths.app_file(project))[key])
        state = bridge.read_mapping(self.paths.bindings_file)
        self.assertEqual(session, state['projects'][bridge.canonical_project(project)][key])

    def test_direct_worktree_handover_persists_without_unread_and_survives_heartbeat(self):
        # Keep only metadata: no unread message or owner reply debt can trigger a bind.
        self.path.write_text(self.path.read_text(encoding='utf-8').splitlines()[0] + '\n', encoding='utf-8')
        for channel in ('', 'work'):
            for agent in ('claude', 'codex'):
                with self.subTest(channel=channel, agent=agent):
                    bridge.touch_app(self.paths, self.home, channel)
                    bridge.bind_session(self.paths, agent, self.home, 'old')
                    if agent == 'claude':
                        code, output, error = self.hook(session='new', event='UserPromptSubmit', prompt='chào')
                        self.assertEqual((0, ''), (code, error))
                    else:
                        output = self.join()
                    self.assertIn('TRAODOI_CONNECTION=', output)
                    self.assert_owner(agent, 'new')
                    for _ in range(3):
                        bridge.touch_app(self.paths, self.home, channel)
                    self.assert_owner(agent, 'new')

    def test_explicit_join_in_worktree_binds_both_agents_without_read_debt(self):
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                bridge.touch_app(self.paths, self.home, '')
                output = self.join(agent=agent)
                self.assertIn('TRAODOI_CONNECTION=', output)
                self.assert_owner(agent, 'new')

    def test_background_and_nonbinding_join_do_not_take_over_from_worktree(self):
        before = self.paths.bindings_file.read_bytes()
        for event, prompt in (('Stop', ''), ('SessionStart', ''),
                              ('UserPromptSubmit', '<task-notification>finished</task-notification>'),
                              ('UserPromptSubmit', '[TRAODOI_WAKE] new message')):
            code, context, error = self.hook(session='new', event=event, prompt=prompt)
            self.assertEqual((0, ''), (code, error))
            if event == 'SessionStart':
                assert_policy_context_only(self, context)
            else:
                self.assertEqual('', context)
        assert_policy_context_only(self, self.join(agent='claude', bind=False))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_two_live_projects_in_same_repo_refuse_direct_fallback(self):
        second = self.home / '.worktrees' / 'second'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(second))
        bridge.touch_app(self.paths, second, '')
        before = self.paths.bindings_file.read_bytes()
        self.assertEqual((0, '', ''), self.hook(session='new', event='UserPromptSubmit', prompt='chào'))
        self.assertEqual('', self.join(success=False))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_exact_live_worktree_stays_separate_from_parent(self):
        bridge.touch_app(self.paths, self.worktree, '')
        self.hook(session='new', event='UserPromptSubmit', prompt='chào')
        self.assert_owner('claude', 'new', self.worktree)
        self.assert_owner('claude', 'session')

    def test_different_repo_cannot_claim_parent_with_direct_prompt(self):
        other = self.worktree / 'unrelated'
        self.git('init', str(other))
        before = self.paths.bindings_file.read_bytes()
        self.assertEqual((0, '', ''), self.hook(project=other, session='new', event='UserPromptSubmit', prompt='chào'))
        self.assertEqual('', self.join(project=other, success=False))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_scheduled_session_cannot_use_direct_worktree_fallback(self):
        before = self.paths.bindings_file.read_bytes()
        traodoi._remember_scheduled_session(self.paths, self.home, 'new')
        self.assertEqual((0, '', ''), self.hook(session='new', event='UserPromptSubmit', prompt='chào'))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_removed_worktree_neither_claims_session_nor_blocks_live_parent(self):
        removed = self.home / '.worktrees' / 'removed'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(removed))
        bridge.touch_app(self.paths, removed, '')
        bridge.bind_session(self.paths, 'codex', removed, 'removed-owner')
        removed_key = bridge.canonical_project(removed)
        self.git('-C', str(self.home), 'worktree', 'remove', str(removed))
        self.assertFalse(removed.exists())
        for parent_live in (False, True):
            with self.subTest(parent_live=parent_live):
                bridge.touch_app(self.paths, self.home, '', **({} if parent_live else {'now': 1}))
                before = self.paths.bindings_file.read_bytes()
                output = self.join(success=parent_live)
                if parent_live:
                    self.assertIn('TRAODOI_CONNECTION=', output)
                    self.assert_owner('codex', 'new')
                else:
                    self.assertEqual('', output)
                    self.assertEqual(before, self.paths.bindings_file.read_bytes())
                self.assertEqual('removed-owner', bridge.read_mapping(self.paths.bindings_file)
                                 ['projects'][removed_key]['codex_session'])


if __name__ == '__main__':
    unittest.main()
