from test_reply_attribution import assert_policy_context_only
"""Existing session ownership must survive Git worktree cwd without stealing another project."""
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import test_claude_wake as fixture
import traodoi
import traodoi_bridge as bridge
from test_hook_payload import human_payload


class HookWorktreeTests(unittest.TestCase):
    append = fixture.ClaudeWakeTests.append

    def setUp(self):
        fixture.ClaudeWakeTests.setUp(self)
        self.git('init', str(self.home))
        self.git('-C', str(self.home), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '--allow-empty', '-m', 'fixture')
        self.worktree = self.home / '.worktrees' / 'linked project'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(self.worktree))

    def git(self, *args):
        subprocess.run(['git', *args], check=True, capture_output=True)

    def hook(self, project=None, session='session', event='Stop', active=False, **payload):
        body = dict(hook_event_name=event, cwd=str(project or self.worktree), session_id=session,
                    stop_hook_active=active, **payload)
        body = human_payload(body, self.home)
        output, errors = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(body))), redirect_stdout(output), redirect_stderr(errors):
            code = traodoi.main(['--home', str(self.home), 'hook', '--timeout', '0'])
        return code, output.getvalue(), errors.getvalue()

    def test_real_worktree_stop_wakes_existing_owner_and_names_original_project(self):
        before = self.paths.bindings_file.read_bytes()
        code, output, error = self.hook()
        self.assertEqual(2, code)
        self.assertEqual('', output)
        if os.name == 'nt':
            self.assertIn('--project "'+bridge.canonical_project(self.home)+'"', error)
        else:
            command = next(line.split('Run: ', 1)[1] for line in error.splitlines() if 'Run: ' in line)
            words = shlex.split(command)
            self.assertEqual(words[words.index('--project') + 1], bridge.canonical_project(self.home))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_worktree_prompt_previews_existing_channel(self):
        code, output, _error = self.hook(event='UserPromptSubmit', prompt='Hello')
        self.assertEqual(0, code)
        self.assertTrue(output, 'linked worktree prompt must receive its existing project preview')
        self.assertIn('Fixture', json.loads(output)['hookSpecificOutput']['additionalContext'])

    def test_join_from_worktree_retains_project_filter_and_delivers(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = traodoi.main(['--home', str(self.home), 'join', '--as', 'claude',
                                 '--project', str(self.worktree), '--session', 'session', '--bind'])
        self.assertEqual(0, code)
        self.assertIn('USER_REPLY_DUE=YES', output.getvalue())
        self.assertIn('Fixture', output.getvalue())

    def test_new_session_in_worktree_requires_direct_prompt_to_take_parent(self):
        before = self.paths.bindings_file.read_bytes()
        self.assertEqual((0, '', ''), self.hook(session='another-session'))
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        code, output, error = self.hook(session='another-session', event='UserPromptSubmit', prompt='Hi')
        self.assertEqual((0, ''), (code, error))
        self.assertIn('TRAODOI_CONNECTION=', output)
        self.assertEqual('work', bridge.bound_channel(self.paths, 'claude', self.home, 'another-session'))
        self.assertEqual((0, '', ''), self.hook(session='session'))

    def test_unrelated_nested_repo_cannot_reuse_same_session(self):
        other = self.home / 'unrelated'
        self.git('init', str(other))
        self.assertEqual((0, '', ''), self.hook(project=other))

    def test_exact_live_worktree_window_takes_precedence(self):
        bridge.touch_app(self.paths, self.worktree, '', pid=1)
        bridge.bind_session(self.paths, 'claude', self.worktree, 'session')
        self.assertEqual((0, '', ''), self.hook())

    def test_inactive_parent_is_not_rearmed(self):
        bridge.touch_app(self.paths, self.home, 'work', now=1)
        self.assertEqual((0, '', ''), self.hook())

    def test_scheduled_markers_in_either_project_still_block_hook(self):
        for project in (self.home, self.worktree):
            with self.subTest(project=project):
                marker = traodoi._scheduled_session_marker(self.paths, project, 'session')
                traodoi._remember_scheduled_session(self.paths, project, 'session')
                self.assertEqual((0, '', ''), self.hook())
                marker.unlink()

    def test_broken_git_marker_fails_closed(self):
        with (self.worktree / '.git').open('r+', encoding='utf-8') as stream:
            stream.write('gitdir: missing-directory\n')
            stream.truncate()
        self.assertEqual((0, '', ''), self.hook())

    def test_two_live_owned_projects_are_ambiguous_and_do_not_wake(self):
        second = self.home / '.worktrees' / 'second'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(second))
        bridge.touch_app(self.paths, second, '', pid=1)
        bridge.bind_session(self.paths, 'claude', second, 'session')
        self.assertEqual((0, '', ''), self.hook())

    def test_nonbinding_join_does_not_borrow_other_agent_binding(self):
        output = io.StringIO()
        before = self.paths.bindings_file.read_bytes()
        with redirect_stdout(output):
            self.assertEqual(0, traodoi.main(['--home', str(self.home), 'join', '--as', 'codex',
                '--project', str(self.worktree), '--session', 'session']))
        # New read-only awareness is allowed; ownership and channel delivery are not.
        assert_policy_context_only(self, output.getvalue())
        self.assertEqual(before, self.paths.bindings_file.read_bytes())
        bridge.bind_session(self.paths, 'codex', self.home, 'session')
        with redirect_stdout(output):
            self.assertEqual(0, traodoi.main(['--home', str(self.home), 'join', '--as', 'codex',
                '--project', str(self.worktree), '--session', 'session', '--bind']))
        self.assertIn('USER_REPLY_DUE=YES', output.getvalue())

    def test_active_worktree_stop_preserves_delivery_receipt_and_no_repeat(self):
        self.assertEqual(2, self.hook()[0])
        self.assertEqual(2, self.hook(active=True)[0])  # SPEC V6.5 G: one reminder.
        self.assertEqual(0, self.hook(active=True)[0])
        self.append()
        self.assertEqual(2, self.hook(active=True)[0])
        self.assertEqual(2, self.hook(active=True)[0])  # One reminder for the new snapshot.
        self.assertEqual(0, self.hook(active=True)[0])

    def test_worktree_outside_project_directory_still_resolves(self):
        import tempfile
        with tempfile.TemporaryDirectory() as outside:
            worktree = Path(outside) / 'outside'
            self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(worktree))
            self.assertEqual(2, self.hook(project=worktree)[0])

    def replace_owner_after_resolution(self, *args, **kwargs):
        resolved = bridge.session_project(*args, **kwargs)
        bridge.bind_session(self.paths, 'claude', self.home, 'new-owner')
        return resolved

    def test_stop_fallback_cannot_reclaim_owner_changed_during_resolution(self):
        with patch.object(traodoi, 'session_project', side_effect=self.replace_owner_after_resolution):
            self.assertEqual((0, '', ''), self.hook())
        self.assertEqual('work', bridge.bound_channel(self.paths, 'claude', self.home, 'new-owner'))

    def test_nonbinding_join_cannot_reclaim_owner_changed_during_resolution(self):
        output = io.StringIO()
        with patch.object(traodoi, 'session_project', side_effect=self.replace_owner_after_resolution), redirect_stdout(output):
            self.assertEqual(0, traodoi.main(['--home', str(self.home), 'join', '--as', 'claude',
                '--project', str(self.worktree), '--session', 'session']))
        assert_policy_context_only(self, output.getvalue())
        self.assertEqual('work', bridge.bound_channel(self.paths, 'claude', self.home, 'new-owner'))


if __name__ == '__main__':
    unittest.main()
