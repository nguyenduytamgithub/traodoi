"""A human turn inside an audit recipient never makes it the project's primary.

Native incident 2026-11-08 21:14 (SPEC V9.2, V9-A): an approval typed into a
retired Claude auditor reached cmd_hook's direct-prompt path, which bound the
auditor as kiem4's primary and previewed ordinary channel history to it.
"""
import argparse
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import test_audit_dispatch as fixtures
import traodoi as core
import traodoi_bridge as bridge


class AuditHookRecipientTests(unittest.TestCase):
    setUp = fixtures.AuditDispatchTests.setUp
    events = fixtures.AuditDispatchTests.events
    stage = fixtures.AuditDispatchTests.stage
    begin_round = fixtures.AuditDispatchTests.begin_round
    ready = fixtures.AuditDispatchTests.ready
    cli = fixtures.AuditDispatchTests.cli

    SECRET = 'PRIVATE_PRIMARY_CHANNEL_HISTORY'

    def hook(self, payload):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(core.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = core.cmd_hook(argparse.Namespace(timeout=0, listen=False))
        return code, out.getvalue(), err.getvalue()

    def human(self, session, prompt_id, *, written=True):
        path = Path(self.temp.name) / ('transcript-' + prompt_id + '.jsonl')
        row = dict(type='user', sessionId=session, promptId=prompt_id, promptSource='sdk',
                   turnOrigin='human', origin={'kind': 'human'}, isMeta=False,
                   message={'role': 'user', 'content': 'Cho chạy một lần'})
        path.write_text(json.dumps(row) + '\n' if written else '', encoding='utf-8')
        return path, row, dict(hook_event_name='UserPromptSubmit', cwd=str(self.project),
                               session_id=session, prompt_id=prompt_id,
                               transcript_path=str(path), prompt='Cho chạy một lần')

    def primary(self):
        return bridge.read_mapping(self.paths.app_file(self.project))['claude_session']

    def state(self):
        cursors = {p.name: p.read_bytes() for p in (self.home / 'cursors').glob('*.json')}
        return (self.paths.app_file(self.project).read_bytes(), self.paths.bindings_file.read_bytes(),
                cursors, len(self.events()))

    def with_history(self):
        core._append(core._thread_path('test'), dict(kind='message', **{'from': 'codex'}, text=self.SECRET))
        return self.state()

    def assert_untouched(self, before, *outputs):
        self.assertEqual('primary-claude', self.primary(), 'audit recipient became the primary')
        self.assertEqual(before, self.state(), 'binding, cursor or channel history changed')
        for text in outputs:
            self.assertNotIn(self.SECRET, text, 'ordinary channel history leaked to an audit recipient')
            self.assertNotIn('TRAODOI_CONNECTION=', text)
            self.assertNotIn('TRAODOI_JOIN_COMMAND=', text)

    def direct(self, session='audit-claude-1', prompt_id='direct'):
        before = self.with_history()
        code, out, err = self.hook(self.human(session, prompt_id)[2])
        self.assertEqual(0, code)
        self.assert_untouched(before, out, err)
        return out

    def test_direct_human_turn_in_prepared_recipient_neither_binds_nor_previews(self):
        # Control: a pending preparation is already protected by binding_reserved.
        self.ready()
        self.direct()

    def issue(self):
        self.ready()
        offer = self.dispatch.prepared(self.project, 'test', 'claude', 'audit-claude-1', freeze=True)
        self.dispatch.activate(self.project, 'test', offer['task'])

    def retire(self):
        record = self.ready()
        stop = self.owner.prepare(str(self.project), 'test', 'audit_stop', audit_scope='review')
        self.assertEqual('saved', self.owner.execute(stop)['status'])
        self.dispatch.manager.cancel(self.project, record['request_id'])
        self.dispatch.manager.prepare(self.project, 'later-new-request', 'later-work', ['codex'],
                                      owner_action_hash='a' * 64)
        self.dispatch.manager.cancel(self.project, 'later-new-request')

    def test_direct_human_turn_in_issued_recipient_neither_binds_nor_previews(self):
        self.issue()
        self.direct()

    def test_direct_human_turn_in_retired_recipient_neither_binds_nor_previews(self):
        self.retire()
        self.direct()

    def test_deferred_human_turn_in_retired_recipient_neither_binds_nor_previews(self):
        self.retire()
        before = self.with_history()
        path, row, payload = self.human('audit-claude-1', 'deferred', written=False)
        with patch('traodoi_prompt.time.sleep'):
            first = self.hook(payload)
        path.write_text(json.dumps(row) + '\n', encoding='utf-8')
        for event in ('PreToolUse', 'Stop'):
            later = dict(payload, hook_event_name=event, prompt=None)
            if event == 'Stop':
                later['stop_hook_active'] = False
            code, out, err = self.hook(later)
            self.assert_untouched(before, *first[1:], out, err)

    def test_deferred_human_stop_in_prepared_recipient_gets_no_primary_join_wake(self):
        self.ready()
        before = self.with_history()
        path, row, payload = self.human('audit-claude-1', 'deferred-stop', written=False)
        with patch('traodoi_prompt.time.sleep'):
            self.hook(payload)
        path.write_text(json.dumps(row) + '\n', encoding='utf-8')
        code, out, err = self.hook(dict(payload, hook_event_name='Stop', prompt=None, stop_hook_active=False))
        self.assert_untouched(before, out, err)
        self.assertNotIn('join --as claude', err, 'auditor was told to run the primary join')

    def test_corrupt_audit_identity_fails_safe_without_bind_or_preview(self):
        self.issue()
        core._append(core._thread_path('test'), dict(kind='audit_round', **{'from': 'app'}, contexts='damaged'))
        self.direct()

    def other_project(self):
        other = Path(self.temp.name) / 'other-project'
        other.mkdir()
        with redirect_stdout(io.StringIO()):
            core.cmd_new(argparse.Namespace(title='Khác', sender='user', id='other-work', max_rounds=3,
                decider='user', debate=False, text='Việc dự án khác', file=None, project=str(other), from_gui=True))
        bridge.touch_app(self.paths, other, 'other-work')
        bridge.bind_session(self.paths, 'claude', other, 'other-primary')
        return other

    def cross_project_human_turn(self, other):
        before = (self.paths.app_file(other).read_bytes(), self.paths.bindings_file.read_bytes())
        payload = self.human('audit-claude-1', 'cross')[2]
        payload['cwd'] = str(other)
        code, out, err = self.hook(payload)
        self.assertEqual('other-primary', bridge.read_mapping(self.paths.app_file(other))['claude_session'],
            'an audit recipient became the primary of another project')
        self.assertEqual(before, (self.paths.app_file(other).read_bytes(), self.paths.bindings_file.read_bytes()))
        self.assertNotIn('TRAODOI_CONNECTION=', out)

    def test_retired_auditor_with_cwd_in_another_project_never_becomes_its_primary(self):
        # Codex early review P1: recognition must cover the registry, not the cwd project only.
        self.retire()
        self.cross_project_human_turn(self.other_project())

    def test_auditor_of_a_closed_scope_with_cwd_in_another_project_never_becomes_its_primary(self):
        self.issue()
        close = self.owner.prepare(str(self.project), 'test', 'close')
        self.assertEqual('saved', self.owner.execute(close, confirmation=close['confirmation'])['status'])
        self.cross_project_human_turn(self.other_project())

    def corrupt_requests(self):
        for path in (self.home / 'launches').rglob('requests/*.json'):
            path.write_text('{}', encoding='utf-8')

    def test_auditor_of_a_corrupt_own_audit_project_never_becomes_another_projects_primary(self):
        # Codex review r2 P1: contexts still prove the SID even when the request is broken.
        self.issue()
        close = self.owner.prepare(str(self.project), 'test', 'close')
        self.assertEqual('saved', self.owner.execute(close, confirmation=close['confirmation'])['status'])
        other = self.other_project()
        self.corrupt_requests()
        self.cross_project_human_turn(other)

    def test_unrelated_corrupt_audit_project_does_not_block_an_ordinary_primary(self):
        self.issue()
        other = self.other_project()
        self.corrupt_requests()
        payload = self.human('new-human-session', 'ordinary')[2]
        payload['cwd'] = str(other)
        code, out, err = self.hook(payload)
        self.assertEqual('new-human-session', bridge.read_mapping(self.paths.app_file(other))['claude_session'])
        self.assertIn('TRAODOI_CONNECTION=', out)

    def test_issued_auditor_with_cwd_in_another_project_never_becomes_its_primary(self):
        self.issue()
        self.cross_project_human_turn(self.other_project())

    def test_ordinary_parent_human_turn_still_reconnects(self):
        self.ready()
        bridge.bind_session(self.paths, 'claude', self.project, 'other-parent')
        code, out, err = self.hook(self.human('primary-claude', 'parent')[2])
        self.assertEqual(0, code)
        self.assertEqual('primary-claude', self.primary())
        self.assertIn('TRAODOI_CONNECTION=', out)


if __name__ == '__main__':
    unittest.main()
