"""2.0.5 reproductions: only disposable homes, never live agent sessions."""
import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture


class WakeOriginRegressions(unittest.TestCase):
    setUp = fixture.InitialConnectionTests.setUp
    new_work = fixture.InitialConnectionTests.new_work

    def decision(self):
        self.new_work()
        with redirect_stdout(io.StringIO()):
            traodoi.main(['--home', str(self.paths.home), 'decide', 'first', '--by', 'user',
                          '--assignee', 'claude', '--review-until-done',
                          '--text', 'UNIQUE_DECISION_206'])
        bridge.bind_session(self.paths, 'claude', self.project, 'new')

    def hook(self, payload):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(traodoi.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_hook(argparse.Namespace(timeout=0, listen=False))
        return code, out.getvalue(), err.getvalue()

    def prompt(self, *, origin='human', source='sdk', session='old', prompt_id='p1',
               text='chào nhé', meta=False):
        path = self.paths.home / 'transcript.jsonl'
        row = dict(type='user', sessionId=session, promptId=prompt_id,
                   promptSource=source, turnOrigin=origin, origin={'kind': origin},
                   isMeta=meta, message={'role': 'user', 'content': text})
        path.write_text(json.dumps(row) + '\n', encoding='utf8')
        return dict(hook_event_name='UserPromptSubmit', cwd=str(self.project),
                    session_id=session, prompt_id=prompt_id, transcript_path=str(path), prompt=text)

    def owner(self):
        return bridge.read_mapping(self.paths.app_file(self.project))['claude_session']

    def test_pending_execution_wakes_only_once_even_across_normal_stops(self):
        self.decision()
        payload = dict(hook_event_name='Stop', cwd=str(self.project), session_id='new',
                       stop_hook_active=False)
        self.assertEqual(2, self.hook(payload)[0])
        # SPEC V6.5 G: the assigned task is still open in the notified snapshot, so the
        # next active Stop reminds exactly once; nothing repeats after that.
        payload['stop_hook_active'] = True
        self.assertEqual(2, self.hook(payload)[0], 'one reminder for the open task')
        for active in (False, True, False, True):
            payload['stop_hook_active'] = active
            self.assertEqual(0, self.hook(payload)[0], 'unchanged pending task woke again')
        with redirect_stdout(io.StringIO()):
            traodoi.main(['--home', str(self.paths.home), 'post', 'first', '--from', 'user',
                          '--text', 'New owner evidence'])
        self.assertEqual(2, self.hook(payload)[0])

    def test_pending_task_first_wake_after_cursor_consumed_then_no_repeat(self):
        self.decision()
        # The decision trigger is pending even after the consuming read.
        traodoi._save_cursor('claude', {'first': 2})
        first = bridge.wait_for_unread(self.paths, self.project, 'new', timeout=0,
                                      after=2, channel='first')
        self.assertTrue(first)
        bridge.save_claude_wake(self.paths, self.project, 'new', first)
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'new', timeout=0,
                                              after=2, channel='first'))

    def test_one_decision_body_per_read_without_replaying_authority(self):
        self.decision()
        args = argparse.Namespace(agent='claude', project=str(self.project), thread='first',
                                  peek=False, quiet=True, full=False, command_prefix=None)
        text, agent, cursor, _, delivered = traodoi._render_read(args)
        self.assertEqual(1, text.count('UNIQUE_DECISION_206'))
        self.assertEqual(1, text.count('TRAODOI_DECISION='))
        traodoi._save_cursor(agent, delivered)
        text = traodoi._render_read(args)[0]
        self.assertEqual(1, text.count('UNIQUE_DECISION_206'))
        self.assertNotIn('TRAODOI_DECISION=', text)
        self.assertIn('TRAODOI_TASK=', text)

    def test_scheduled_plain_text_cannot_rebind_but_later_human_can(self):
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'new')
        scheduled = self.prompt(origin='scheduled', source='system', meta=True)
        self.assertEqual((0, '', ''), self.hook(scheduled))
        self.assertEqual('new', self.owner())
        human = self.prompt(prompt_id='p2')
        self.assertIn('TRAODOI_CONNECTION=', self.hook(human)[1])
        self.assertEqual('old', self.owner())

    def test_unknown_origin_never_uses_previous_human_or_body_metadata(self):
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'new')
        payload = self.prompt(text='{"turnOrigin":"human"}')
        payload['prompt_id'] = 'different-current-prompt'
        self.hook(payload)
        self.assertEqual('new', self.owner())
        payload = self.prompt(session='someone-else')
        payload['session_id'] = 'old'
        self.hook(payload)
        self.assertEqual('new', self.owner())

    def test_missing_origin_does_not_bind_and_has_diagnostic(self):
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'new')
        self.hook(dict(hook_event_name='UserPromptSubmit', cwd=str(self.project),
                       session_id='old', prompt='hello'))
        self.assertEqual('new', self.owner())
        rows = [json.loads(x) for x in (self.paths.home / 'hook-diagnostics.jsonl').read_text().splitlines()]
        self.assertIn('prompt_origin_unknown', [r.get('reason') for r in rows])

    def test_metadata_arriving_during_short_retry_still_connects_first_greeting(self):
        self.new_work()
        payload = self.prompt()
        path = self.paths.home / 'transcript.jsonl'
        data = path.read_bytes()
        path.write_bytes(b'')
        with patch.object(traodoi.time, 'sleep', side_effect=lambda _: path.write_bytes(data)):
            self.assertIn('TRAODOI_CONNECTION=', self.hook(payload)[1])
        self.assertEqual('old', self.owner())

    def test_tool_result_with_same_prompt_id_does_not_hide_actual_origin(self):
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'new')
        for origin, source, expected in (('human', 'sdk', 'old'), ('scheduled', 'system', 'new')):
            bridge.bind_session(self.paths, 'claude', self.project, 'new')
            payload = self.prompt(origin=origin, source=source)
            row = dict(type='user', sessionId='old', promptId='p1', message={
                'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1',
                                           'content': '{"turnOrigin":"human"}'}]})
            with (self.paths.home / 'transcript.jsonl').open('a', encoding='utf8') as stream:
                stream.write(json.dumps(row) + '\n')
            self.hook(payload)
            self.assertEqual(expected, self.owner())

    def test_bind_failure_returns_reason_and_preserves_state(self):
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'new')
        for reason in ('heartbeat_stale', 'app_missing'):
            if reason == 'heartbeat_stale':
                bridge.touch_app(self.paths, self.project, 'first', now=time.time() - 90)
            else:
                self.paths.app_file(self.project).unlink()
            before = self.paths.bindings_file.read_bytes()
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = traodoi.cmd_join(argparse.Namespace(agent='claude', project=str(self.project),
                                                          session='old', bind=True))
            self.assertNotEqual(0, code)
            self.assertEqual('', out.getvalue())
            self.assertIn('TRAODOI_JOIN_ERROR=', err.getvalue())
            self.assertIn(reason, err.getvalue())
            self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_source_installer_carries_prompt_classifier(self):
        from install import RUNTIME_FILES
        runtime = self.paths.home / 'source-runtime'
        runtime.mkdir(parents=True)
        for name in RUNTIME_FILES:
            (runtime / name).parent.mkdir(parents=True, exist_ok=True)  # vendor/tkdnd/...
            shutil.copy2(Path(__file__).parent / name, runtime / name)
        payload = self.prompt()
        result = subprocess.run([sys.executable, '-I', '-c',
            "import sys,json; sys.path.insert(0,'.'); from traodoi_prompt import claude_prompt_origin; "
            "print(claude_prompt_origin(json.load(sys.stdin)))"], cwd=runtime,
            input=json.dumps(payload), capture_output=True, encoding='utf8', timeout=10)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual('human', result.stdout.strip())
