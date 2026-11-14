"""Desktop writes the user envelope only after UserPromptSubmit returns."""
import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path, PureWindowsPath
import unittest
import sys as _sys_for_skip
from unittest.mock import patch

import install
import traodoi
import traodoi_bridge as bridge
import test_wake_origin_regressions as fixture
import test_hook_worktree as worktree_fixture


WINDOWS_ONLY = unittest.skipUnless(_sys_for_skip.platform == 'win32', 'Windows installer/EXE pipeline (install.py, Nuitka, .lnk); macOS installer is covered by test_install_mac')

class DeferredPromptOriginTests(unittest.TestCase):
    setUp = fixture.WakeOriginRegressions.setUp
    new_work = fixture.WakeOriginRegressions.new_work
    prompt = fixture.WakeOriginRegressions.prompt
    owner = fixture.WakeOriginRegressions.owner

    def hook(self, payload):
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_hook(argparse.Namespace(timeout=0, listen=False))
        return code, out.getvalue(), err.getvalue()

    def desktop_submit(self, **kwargs):
        payload = self.prompt(**kwargs)
        transcript = Path(payload['transcript_path'])
        row = transcript.read_bytes()
        transcript.write_bytes(b'')
        # No write is possible while the synchronous submit hook is running.
        with patch('traodoi_prompt.time.sleep'):
            result = self.hook(payload)
        self.assertNotIn('TRAODOI_CONNECTION=', result[1])
        self.assertEqual('new', self.owner())
        transcript.write_bytes(row)
        return payload

    def event(self, payload, event='PreToolUse', **changes):
        return dict(payload, hook_event_name=event, prompt=None, **changes)

    def prepare(self):
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'new')

    def test_desktop_human_is_verified_after_submit_returns_before_first_tool(self):
        self.prepare()
        payload = self.desktop_submit()
        code, out, err = self.hook(self.event(payload))
        self.assertEqual((0, ''), (code, err))
        self.assertEqual('old', self.owner())
        value = json.loads(out)['hookSpecificOutput']
        self.assertEqual('PreToolUse', value['hookEventName'])
        self.assertIn('TRAODOI_CONNECTION=', value['additionalContext'])
        self.assertIn('TRAODOI_JOIN_COMMAND=', value['additionalContext'])
        self.assertNotIn('TRAODOI_DECISION=', value['additionalContext'])
        bridge.bind_session(self.paths, 'claude', self.project, 'latest')
        self.hook(self.event(payload))
        self.assertEqual('latest', self.owner(), 'a consumed human envelope cannot replay')

    def test_verified_advisory_carries_the_pending_launch_reminder(self):
        # 4.0.7 P2: the verified UserPromptSubmit advisory also names a pending offer.
        self.prepare()
        payload = self.desktop_submit()
        mark = 'TRAODOI_DESKTOP_LAUNCH_DUE: fixture reminder\n'
        with patch.object(traodoi, '_launch_due_line', return_value=mark) as reminder:
            code, out, err = self.hook(self.event(payload))
        self.assertEqual((0, ''), (code, err))
        self.assertIn(mark, json.loads(out)['hookSpecificOutput']['additionalContext'])
        self.assertFalse(reminder.call_args.kwargs['join'], 'advisory already has its own join command')

    def test_no_tool_turn_verifies_at_stop_and_rewakes_for_join_once(self):
        self.prepare()
        payload = self.desktop_submit()
        code, out, err = self.hook(self.event(payload, 'Stop', stop_hook_active=False))
        self.assertEqual(2, code)
        self.assertEqual('', out)
        self.assertEqual('old', self.owner())
        self.assertIn('[TRAODOI_WAKE]', err)
        # SPEC V6.5 G: the ignored wake is reminded exactly once, then nothing repeats.
        code, _, err = self.hook(self.event(payload, 'Stop', stop_hook_active=True))
        self.assertEqual(2, code)
        self.assertTrue(err.startswith('[TRAODOI_WAKE] NHẮC MỘT LẦN'))
        self.assertEqual(0, self.hook(self.event(payload, 'Stop', stop_hook_active=True))[0])

    def test_background_envelope_after_submit_never_rebinds(self):
        self.prepare()
        payload = self.desktop_submit(origin='scheduled', source='system', text='ordinary words')
        self.assertEqual((0, '', ''), self.hook(self.event(payload)))
        self.assertEqual('new', self.owner())

    def test_mac_pasted_software_bootstrap_never_becomes_a_human_handover(self):
        self.prepare()
        text='\n\n<pasted_content id="c002">\n<task-notification>bootstrap only</task-notification>\n</pasted_content id="c002">\n'
        payload=self.prompt(text=text)
        from traodoi_prompt import claude_prompt_origin
        self.assertEqual('background',claude_prompt_origin(payload))
        for value in (payload,self.event(payload),self.event(payload,'Stop',stop_hook_active=False)):
            result=self.hook(value)
            self.assertNotIn('TRAODOI_CONNECTION=',result[1]+result[2])
            self.assertEqual('new',self.owner())

    def test_mac_pasted_actual_human_text_keeps_verified_handover(self):
        self.prepare()
        payload=self.prompt(text='\n\n<pasted_content id="c002">\nChào, tiếp tục giúp tôi\n</pasted_content id="c002">\n')
        from traodoi_prompt import claude_prompt_origin
        self.assertEqual('human',claude_prompt_origin(payload))
        self.hook(payload)
        self.assertEqual('old',self.owner())

    def test_exact_id_session_path_and_main_agent_are_required(self):
        self.prepare()
        payload = self.desktop_submit()
        for changes in ({'prompt_id': 'different'}, {'prompt_id': None},
                        {'session_id': 'foreign'}, {'transcript_path': 'elsewhere'},
                        {'agent_id': 'child-agent'}):
            with self.subTest(changes=changes):
                value = self.event(payload)
                value.update(changes)
                self.hook(value)
                self.assertEqual('new', self.owner())
        self.hook(self.event(payload))
        self.assertEqual('old', self.owner())

    def test_later_background_prompt_invalidates_pending_human(self):
        self.prepare()
        payload = self.desktop_submit()
        later = dict(payload, prompt_id='new-background', prompt='<task-notification>done')
        self.hook(later)
        self.hook(self.event(payload, 'Stop', stop_hook_active=False))
        self.assertEqual('new', self.owner())

    def test_pending_human_cannot_overtake_newer_session_binding(self):
        self.prepare()
        payload = self.desktop_submit()
        bridge.bind_session(self.paths, 'claude', self.project, 'newer-session')
        self.hook(self.event(payload))
        self.assertEqual('newer-session', self.owner())

    def test_owner_snapshot_precedes_submit_transcript_retry(self):
        self.prepare()
        payload = self.prompt()
        transcript = Path(payload['transcript_path'])
        row = transcript.read_bytes()
        transcript.write_bytes(b'')
        with patch('traodoi_prompt.time.sleep', side_effect=lambda _: bridge.bind_session(
                self.paths, 'claude', self.project, 'newer-during-hook')):
            self.hook(payload)
        transcript.write_bytes(row)
        self.hook(self.event(payload))
        self.assertEqual('newer-during-hook', self.owner())

    def test_new_background_submit_invalidates_a_deferred_hook_while_it_reads(self):
        self.prepare()
        payload = self.desktop_submit()
        transcript = Path(payload['transcript_path'])
        row = transcript.read_bytes()
        transcript.write_bytes(b'')
        def new_turn(_):
            self.hook(dict(payload, prompt_id='new-background', prompt='<task-notification>done'))
            transcript.write_bytes(row)
        with patch('traodoi_prompt.time.sleep', side_effect=new_turn):
            self.hook(self.event(payload))
        self.assertEqual('new', self.owner())

    def test_expired_pending_human_does_not_bind(self):
        self.prepare()
        with patch('traodoi_prompt.time.time', return_value=100):
            payload = self.desktop_submit()
        self.hook(self.event(payload))
        self.assertEqual('new', self.owner())

    def test_later_human_submission_wins_in_either_verification_order(self):
        self.prepare()
        for order in (('earlier', 'later'), ('later', 'earlier')):
            with self.subTest(order=order):
                bridge.bind_session(self.paths, 'claude', self.project, 'new')
                prompts = {}
                for session in ('earlier', 'later'):
                    payload = self.desktop_submit(session=session, prompt_id=session)
                    saved = Path(payload['transcript_path']).read_bytes()
                    unique = self.paths.home / (session + '.jsonl')
                    # Each Desktop session has its own file from the initial hook.
                    unique.write_bytes(b'')
                    payload['transcript_path'] = str(unique)
                    with patch('traodoi_prompt.time.sleep'):
                        self.hook(payload)
                    unique.write_bytes(saved)
                    prompts[session] = payload
                for session in order:
                    self.hook(self.event(prompts[session]))
                self.assertEqual('later', self.owner())

    def test_explicit_reconnect_even_same_owner_invalidates_older_pending(self):
        self.prepare()
        for intermediate in (None, 'replacement'):
            with self.subTest(intermediate=intermediate):
                bridge.bind_session(self.paths, 'claude', self.project, 'new')
                payload = self.desktop_submit()
                if intermediate:
                    bridge.bind_session(self.paths, 'claude', self.project, intermediate)
                bridge.bind_session(self.paths, 'claude', self.project, 'new')
                self.hook(self.event(payload))
                self.assertEqual('new', self.owner())

    @WINDOWS_ONLY
    def test_installer_adds_idempotent_synchronous_pretool_hook_and_preserves_other_hooks(self):
        command = install.command_spec(Path(r'C:\Users\Fixture\AppData\Local\TraoDoi\app\TraoDoi.exe'),
                                       self.paths.home)
        unrelated = {'type': 'command', 'command': 'unrelated.exe'}
        raw = json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [unrelated]}]}}).encode()
        merged = install.merge_claude_command(raw, command)
        self.assertEqual(merged, install.merge_claude_command(merged, command))
        groups = json.loads(merged)['hooks']['PreToolUse']
        owned = [hook for group in groups for hook in group['hooks'] if install.owned_claude_hook(hook)]
        self.assertEqual(1, len(owned))
        self.assertEqual(10, owned[0]['timeout'])
        self.assertNotIn('asyncRewake', owned[0])
        removed = json.loads(install.merge_claude_command(merged, command, remove=True))
        self.assertEqual([{'matcher': 'Bash', 'hooks': [unrelated]}], removed['hooks']['PreToolUse'])

    def test_installer_session_start_has_no_listener_and_drops_legacy_one(self):
        # Incident 2026-10-28: Claude Code holds a session's first prompt until every
        # SessionStart hook exits, asyncRewake included; Stop alone arms the listener.
        # This is the Windows ownership contract, even when the suite runs on Mac.
        # Native abspath would turn C:\\... into a POSIX child and invalidate it.
        command = install.CommandSpec(
            executable=PureWindowsPath(r'C:\Users\Fixture\AppData\Local\TraoDoi\app\TraoDoi.exe'),
            prefix_args=(), home=PureWindowsPath(r'C:\Users\Fixture\.traodoi'))
        legacy = {'type': 'command', 'command': str(command.executable),
                  'args': ['--home', str(command.home), 'hook', '--listen'],
                  'timeout': 32400, 'asyncRewake': True}
        self.assertTrue(install.owned_claude_hook(legacy), 'fixture must be an owned Windows hook')
        raw = json.dumps({'hooks': {'SessionStart': [{'hooks': [legacy]}]}}).encode()
        merged = json.loads(install.merge_claude_command(raw, command))
        start = [hook for group in merged['hooks']['SessionStart'] for hook in group['hooks']]
        self.assertEqual([['--home', str(command.home), 'hook']], [hook['args'] for hook in start])
        self.assertFalse(any(hook.get('asyncRewake') for hook in start))
        stop = [hook for group in merged['hooks']['Stop'] for hook in group['hooks']]
        self.assertEqual([True], [hook.get('asyncRewake') for hook in stop])


class DeferredWorktreeScopeTests(unittest.TestCase):
    setUp = worktree_fixture.HookWorktreeTests.setUp
    git = worktree_fixture.HookWorktreeTests.git
    append = worktree_fixture.HookWorktreeTests.append
    hook = DeferredPromptOriginTests.hook

    def test_validated_parent_target_cannot_be_replaced_by_new_child_app(self):
        transcript = self.home / 'delayed.jsonl'
        transcript.write_bytes(b'')
        payload = dict(hook_event_name='UserPromptSubmit', cwd=str(self.worktree), session_id='contender',
                       prompt_id='new-human', transcript_path=str(transcript), prompt='hello')
        with patch('traodoi_prompt.time.sleep'):
            self.hook(payload)
        transcript.write_text(json.dumps(dict(type='user', sessionId='contender', promptId='new-human',
            origin={'kind': 'human'}, turnOrigin='human', promptSource='sdk',
            message={'role': 'user', 'content': 'hello'})) + '\n', encoding='utf8')
        original = traodoi._is_scheduled_session
        def open_child(*args):
            bridge.touch_app(self.paths, self.worktree, '')
            bridge.bind_session(self.paths, 'claude', self.worktree, 'session')
            return original(*args)
        with patch.object(traodoi, '_is_scheduled_session', side_effect=open_child):
            self.hook(dict(payload, hook_event_name='PreToolUse', prompt=None))
        self.assertEqual('session', bridge.read_mapping(self.paths.app_file(self.worktree))['claude_session'])


if __name__ == '__main__':
    unittest.main()
