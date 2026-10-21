from test_reply_attribution import assert_policy_context_only
"""Routine global integration is silent outside a live applicable app."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest.mock import patch

import install
import traodoi
import traodoi_bridge as bridge
import test_initial_connection as initial
import test_hook_worktree as worktree_fixture


def join(paths, project, *, flag='--auto-bind', session='new'):
    out, err = io.StringIO(), io.StringIO()
    argv = ['--home', str(paths.home), 'join', '--as', 'codex',
            '--project', str(project), '--session', session]
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = traodoi.main(argv + ([flag] if flag else []))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


def snapshot(home):
    return {str(p.relative_to(home)): p.read_bytes()
            for p in home.rglob('*') if p.is_file()}


class AutoConnectScopeTests(unittest.TestCase):
    setUp = initial.InitialConnectionTests.setUp
    new_work = initial.InitialConnectionTests.new_work

    def test_unopened_project_is_silent_and_does_not_create_home(self):
        empty = bridge.RuntimePaths(self.project / 'unused-home')
        self.assertEqual((0, '', ''), join(empty, self.project))
        self.assertFalse(empty.home.exists())

    def test_other_project_is_untouched_and_does_not_receive_content(self):
        self.new_work()
        bridge.bind_session(self.paths, 'codex', self.project, 'old')
        other = self.project / 'unrelated'
        other.mkdir()
        # A separate nested project has its own durable scope, even offline.
        bridge._remember_binding(self.paths, bridge.canonical_project(other), None, None)
        before = snapshot(self.paths.home)
        self.assertEqual((0, '', ''), join(self.paths, other))
        self.assertEqual(before, snapshot(self.paths.home))

    def test_stale_auto_is_silent_but_explicit_bind_keeps_reason(self):
        bridge.touch_app(self.paths, self.project, '', now=1)
        before = snapshot(self.paths.home)
        self.assertEqual((0, '', ''), join(self.paths, self.project))
        self.assertEqual(before, snapshot(self.paths.home))
        code, out, err = join(self.paths, self.project, flag='--bind')
        self.assertEqual((2, ''), (code, out))
        self.assertIn('heartbeat_stale', err)

    def test_greeting_connects_empty_app_then_delivers_new_work_once(self):
        code, out, err = join(self.paths, self.project)
        self.assertEqual((0, ''), (code, err))
        self.assertIn('TRAODOI_CONNECTION=', out)
        self.new_work()
        self.assertEqual('first', bridge.bound_channel(self.paths, 'codex', self.project, 'new'))
        code, out, err = join(self.paths, self.project, flag=None)
        self.assertEqual((0, ''), (code, err))
        self.assertIn('USER_REPLY_DUE=YES', out)
        self.assertIn('TRAODOI_POST_COMMAND=', out)
        self.assertEqual({'first': 1}, bridge.read_mapping(self.paths.home / 'cursors/codex.json'))

    def test_greeting_takes_over_once_without_background_or_heartbeat_reclaim(self):
        self.new_work()
        bridge.bind_session(self.paths, 'codex', self.project, 'old')
        code, out, err = join(self.paths, self.project)
        self.assertEqual((0, ''), (code, err))
        self.assertIn('USER_REPLY_DUE=YES', out)
        self.assertIn('TRAODOI_CONNECTION=', out)
        bridge.touch_app(self.paths, self.project, 'first')
        code, context, error = join(self.paths, self.project, flag=None, session='old')
        self.assertEqual((0, ''), (code, error))
        assert_policy_context_only(self, context)
        self.assertEqual('new', bridge.read_mapping(self.paths.bindings_file)
                         ['projects'][bridge.canonical_project(self.project)]['codex_session'])

    def test_real_state_errors_remain_visible_without_binding_or_private_body(self):
        before = self.paths.bindings_file.read_bytes()
        app_file = self.paths.app_file(self.project)
        app_file.write_text('{private payload', encoding='utf-8')
        code, out, err = join(self.paths, self.project)
        self.assertEqual((2, ''), (code, out))
        self.assertIn('JSONDecodeError', err)
        self.assertNotIn('private payload', err)
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_permission_error_during_auto_bind_is_not_a_quiet_skip(self):
        before = self.paths.bindings_file.read_bytes()
        with patch.object(bridge, 'session_lock', side_effect=PermissionError(13, 'private payload')):
            code, out, err = join(self.paths, self.project)
        self.assertEqual((2, ''), (code, out))
        self.assertIn('PermissionError', err)
        self.assertNotIn('private payload', err)
        self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_app_closing_between_preflight_and_bind_does_not_claim_connection(self):
        original = traodoi.bind_session

        def closed(*args, **kwargs):
            bridge.touch_app(self.paths, self.project, '', now=1)
            return original(*args, **kwargs)

        with patch.object(traodoi, 'bind_session', side_effect=closed):
            self.assertEqual((0, '', ''), join(self.paths, self.project))
        self.assertIsNone(bridge.read_mapping(self.paths.app_file(self.project))['codex_session'])

    def test_flags_are_mutually_exclusive(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            traodoi.main(['join', '--as', 'codex', '--project', str(self.project),
                          '--session', 'new', '--bind', '--auto-bind'])
        self.assertEqual(2, raised.exception.code)

    def test_installer_command_skips_unrelated_and_connects_live_project(self):
        # Execute the actual generated command, not a hand-written equivalent.
        block = install._codex_block_command(install.CommandSpec(
            sys.executable, (str(Path(traodoi.__file__).resolve()),), str(self.paths.home)))
        command = next(line.strip('`') for line in block.splitlines()
                       if line.startswith('`') and ' join --as codex ' in line)
        unrelated = self.project / 'other'
        unrelated.mkdir()
        bridge._remember_binding(self.paths, bridge.canonical_project(unrelated), None, None)
        before = snapshot(self.paths.home)

        def run(project):
            argv = shlex.split(command.replace('<current cwd>', str(project))
                               .replace('<CODEX_THREAD_ID>', 'new'))
            return subprocess.run(argv, capture_output=True, text=True, encoding='utf-8')

        result = run(unrelated)
        self.assertEqual((0, '', ''), (result.returncode, result.stdout, result.stderr))
        self.assertEqual(before, snapshot(self.paths.home))
        result = run(self.project)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('TRAODOI_CONNECTION=', result.stdout)
        self.assertEqual('', bridge.bound_channel(self.paths, 'codex', self.project, 'new'))


class AutoWorktreeTests(unittest.TestCase):
    setUp = worktree_fixture.HookWorktreeTests.setUp
    git = worktree_fixture.HookWorktreeTests.git
    append = worktree_fixture.HookWorktreeTests.append

    def test_unique_same_repo_app_connects_and_delivers_owner_message(self):
        code, out, err = join(self.paths, self.worktree)
        self.assertEqual((0, ''), (code, err))
        self.assertIn('TRAODOI_CONNECTION=', out)
        self.assertIn('USER_REPLY_DUE=YES', out)
        self.assertEqual('work', bridge.bound_channel(self.paths, 'codex', self.home, 'new'))

    def test_ambiguous_same_repo_and_different_repo_are_silent_without_state_change(self):
        second = self.home / '.worktrees' / 'second'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(second))
        bridge.touch_app(self.paths, second, '')
        unrelated = self.worktree / 'unrelated'
        self.git('init', str(unrelated))
        before = snapshot(self.paths.home)
        for project in (self.worktree, unrelated):
            with self.subTest(project=project):
                self.assertEqual((0, '', ''), join(self.paths, project))
                self.assertEqual(before, snapshot(self.paths.home))

    def test_exact_worktree_app_wins_without_changing_parent(self):
        bridge.touch_app(self.paths, self.worktree, '')
        parent = self.paths.app_file(self.home).read_bytes()
        code, out, err = join(self.paths, self.worktree)
        self.assertEqual((0, ''), (code, err))
        self.assertIn('TRAODOI_CONNECTION=', out)
        self.assertEqual('', bridge.bound_channel(self.paths, 'codex', self.worktree, 'new'))
        self.assertEqual(parent, self.paths.app_file(self.home).read_bytes())


if __name__ == '__main__':
    unittest.main()
