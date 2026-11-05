"""Unowned worktree diagnostics must not inherit primary task authority."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import traodoi
import traodoi_bridge as bridge
from traodoi_autonomy import set_enabled
from test_proactive_compose import metadata
from test_reply_attribution import TraoDoiCliTestCase


class WorktreeDiagnosticTests(TraoDoiCliTestCase):
    command_prefix = None

    def setUp(self):
        super().setUp()
        self.git('init', str(self.home))
        self.git('-C', str(self.home), '-c', 'user.name=Fixture', '-c',
                 'user.email=fixture@example.invalid', 'commit', '--allow-empty', '-m', 'fixture')
        self.worktree = self.home / '.worktrees' / 'unowned'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(self.worktree))
        self.thread = self.new_thread()
        self.paths = bridge.RuntimePaths(self.home)
        set_enabled(self.home, self.home, True)
        self.run_cli('decide', self.thread, '--by', 'user', '--assignee', 'both',
                     '--review-until-done', '--text', 'Primary assigned task; never deliver to diagnostic')
        self.join(self.thread, 'claude')
        self.join(self.thread, 'codex')

    def git(self, *args):
        subprocess.run(['git', *args], check=True, capture_output=True)

    def program(self):
        return self.command_prefix or [sys.executable, str(self.script)]

    def run_cli(self, *args, success=True):
        result = subprocess.run([*self.program(), *args], env=self.env, capture_output=True,
                                text=True, encoding='utf-8', timeout=30)
        self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
        return result

    def protected(self):
        paths = [self.paths.bindings_file, self.paths.app_file(self.home),
                 *(self.home / 'cursors').glob('*.json'), *(self.home / 'presence').glob('*.json')]
        return {str(path): path.read_bytes() for path in paths}

    def hook(self, *, session='new-claude', source='startup', project=None,
             agent_id=None, event='SessionStart', listen=False):
        payload = dict(hook_event_name=event, cwd=str(project or self.worktree),
                       session_id=session, source=source)
        if agent_id is not None:
            payload['agent_id'] = agent_id
        argv = [*self.program(), 'hook', '--timeout', '0']
        if listen:
            argv.append('--listen')
        result = subprocess.run(argv, input=json.dumps(payload), env=self.env,
                                capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        return result.stdout

    def generated(self, command, *, success=True):
        result = subprocess.run(command, shell=sys.platform != 'win32', env=self.env,
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def context_only(self, text):
        self.assertIn('TRAODOI_AUTONOMY=ON project=' + bridge.canonical_project(self.home), text)
        self.assertIn('revision=1 blocked=false', text)
        self.assertIn('TRAODOI_COMPOSE_COMMAND=', text)
        for grant in ('TRAODOI_DECISION=', 'TRAODOI_TASK=', 'TRAODOI_REWORK=',
                      'TRAODOI_REPORT_COMMAND=', 'TRAODOI_REVIEW_COMMAND=', 'TRAODOI_CONNECTION='):
            self.assertNotIn(grant, text)
        self.assertFalse(any(line.startswith('| ') for line in text.splitlines()))

    def test_startup_resume_and_nonbinding_join_deliver_root_context_only(self):
        before = self.protected()
        history = self.events(self.thread)
        for phase in ('startup', 'resume'):
            with self.subTest(agent='claude', phase=phase):
                output = self.hook(source=phase)
                self.assertTrue(output, 'SessionStart must return policy context')
                self.context_only(json.loads(output)['hookSpecificOutput']['additionalContext'])
            for agent in ('claude', 'codex'):
                with self.subTest(agent=agent, phase=phase):
                    run = self.run_cli('join', '--as', agent, '--project', str(self.worktree),
                                       '--session', 'new-' + agent)
                    self.context_only(run.stdout + run.stderr)
        self.assertEqual(before, self.protected())
        self.assertEqual(history, self.events(self.thread))

    def test_worktree_diagnostic_post_for_both_agents_preserves_pending_task_and_debt(self):
        before = self.protected()
        state = traodoi.fold(self.events(self.thread))
        workflow = traodoi.iterative_state(self.events(self.thread))
        debts = {agent: traodoi.reply_status(state, agent)['user_reply_due'] for agent in ('claude', 'codex')}
        for agent in ('claude', 'codex'):
            flags = metadata(self.run_cli('compose', '--as', agent, '--project', str(self.worktree),
                                         '--session', 'new-' + agent).stdout)
            Path(flags['TRAODOI_REPLY_FILE']).write_text('Grounded diagnostic; investigate only.', encoding='utf-8')
            saved = self.generated(flags['TRAODOI_POST_COMMAND'])
            self.assertIn('TRAODOI_POST_SAVED thread=' + self.thread + ' from=' + agent, saved)
            event = self.events(self.thread)[-1]
            self.assertTrue(event['diagnostic'])
            self.assertEqual('new-' + agent, event['source_session'])
            self.assertEqual('read_only', event['scope'])
        after = traodoi.fold(self.events(self.thread))
        self.assertEqual(workflow, traodoi.iterative_state(self.events(self.thread)))
        self.assertEqual(debts, {agent: traodoi.reply_status(after, agent)['user_reply_due'] for agent in debts})
        self.assertEqual(before, self.protected())

    def test_subagent_with_parent_session_gets_only_distinct_diagnostic_context(self):
        before = self.protected()
        output = self.hook(session='claude-1', agent_id='child-1')
        self.assertTrue(output, 'Subagent synchronous SessionStart needs policy context')
        context = json.loads(output)['hookSpecificOutput']['additionalContext']
        self.context_only(context)
        flags = metadata(self.generated(metadata(context)['TRAODOI_COMPOSE_COMMAND']))
        grant = self.events(self.thread)[-1]
        self.assertTrue(grant['diagnostic'], 'Child sharing parent session must not act as primary')
        self.assertNotEqual('claude-1', grant['session'])
        self.assertIn('TRAODOI_POST_COMMAND', flags)
        for event, listen in (('SessionStart', True), ('Stop', False), ('UserPromptSubmit', False)):
            self.assertEqual('', self.hook(session='claude-1', agent_id='child-1', event=event, listen=listen))
        self.assertEqual(before, self.protected())

    def test_off_stop_and_missing_recipient_refuse_without_grant(self):
        for condition in ('off', 'stop', 'recipient'):
            with self.subTest(condition=condition):
                set_enabled(self.home, self.home, True)
                if condition == 'off':
                    set_enabled(self.home, self.home, False)
                elif condition == 'stop':
                    self.run_cli('allow', self.thread, '--by', 'user', '--off')
                else:
                    app = bridge.read_mapping(self.paths.app_file(self.home))
                    app['codex_session'] = None
                    bridge.write_mapping_atomic(self.paths.app_file(self.home), app)
                events = self.events(self.thread)
                before = self.protected()
                self.run_cli('compose', '--as', 'claude', '--project', str(self.worktree),
                             '--session', 'new-claude', success=False)
                self.assertEqual(events, self.events(self.thread))
                self.assertEqual(before, self.protected())

    def test_ambiguous_live_apps_refuse_alias_but_exact_app_still_works(self):
        second = self.home / '.worktrees' / 'other-app'
        self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(second))
        bridge.touch_app(self.paths, second, '', pid=1)
        bridge.bind_session(self.paths, 'claude', second, 'other-owner')
        before = self.protected()
        events = self.events(self.thread)
        self.run_cli('compose', '--as', 'claude', '--project', str(self.worktree),
                     '--session', 'new-claude', success=False)
        self.assertEqual(events, self.events(self.thread))
        self.assertIn('TRAODOI_POST_COMMAND=', self.run_cli('compose', '--as', 'claude',
                      '--project', str(self.home), '--session', 'new-claude').stdout)
        self.assertEqual(before, self.protected())

    def test_explicit_worktree_app_binding_and_policy_never_borrow_root_on(self):
        for identity in ('app-off', 'stale-app', 'offline-binding', 'policy-off'):
            with self.subTest(identity=identity):
                project = self.home / '.worktrees' / identity
                self.git('-C', str(self.home), 'worktree', 'add', '--detach', str(project))
                if identity in ('app-off', 'stale-app', 'offline-binding'):
                    bridge.touch_app(self.paths, project, '', pid=1, **({'now': 1} if identity == 'stale-app' else {}))
                if identity == 'offline-binding':
                    bridge.bind_session(self.paths, 'claude', project, 'own-session')
                    self.paths.app_file(project).unlink()
                if identity in ('app-off', 'policy-off'):
                    set_enabled(self.home, project, False)
                for session in ('new-claude', 'claude-1'):
                    output = self.hook(project=project, session=session)
                    self.assertTrue(output)
                    context = json.loads(output)['hookSpecificOutput']['additionalContext']
                    self.assertIn('TRAODOI_AUTONOMY=OFF project=' + bridge.canonical_project(project), context)
                self.run_cli('compose', '--as', 'claude', '--project', str(project),
                             '--session', 'new-claude', success=False)

    def test_non_git_exact_project_works_without_cross_repository_fallback(self):
        # A nested non-Git directory belongs to the parent repository; use a sibling.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp)
            self.run_cli('compose', '--as', 'claude', '--project', str(outside),
                         '--session', 'new-claude', success=False)
            bridge.touch_app(self.paths, outside, '', pid=1)
            before = self.protected()
            output = self.hook(project=outside)
            context = json.loads(output)['hookSpecificOutput']['additionalContext']
            self.assertIn('TRAODOI_AUTONOMY=OFF project=' + bridge.canonical_project(outside), context)
            self.assertEqual(before, self.protected())

    def test_wake_context_resolves_policy_without_mutating_routing(self):
        before = self.protected()
        text = bridge._autonomy_wake_context(self.paths, self.worktree, 'codex', 'new-codex')
        self.context_only(text)
        self.assertEqual(before, self.protected())


if __name__ == '__main__':
    unittest.main()
