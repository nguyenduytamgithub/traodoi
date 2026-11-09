"""SPEC V6.5r2 F1: a current Claude auditor keeps its audit wake.

Native incident #456 (2026-11-09): the auditor cd'd into .worktrees\\v9-guard, so the
Stop hook resolved the worktree as project (unbound/app_missing); and a same-SID human
turn of the primary bumped binding_revision 82->83 after activation, so
claude_child_wait returned None for the rest of the round. Synthetic, not native proof.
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


class AuditWakeF1Tests(unittest.TestCase):
    setUp = fixtures.AuditDispatchTests.setUp
    events = fixtures.AuditDispatchTests.events
    stage = fixtures.AuditDispatchTests.stage
    begin_round = fixtures.AuditDispatchTests.begin_round
    ready = fixtures.AuditDispatchTests.ready
    cli = fixtures.AuditDispatchTests.cli

    def issue(self):
        self.ready()
        offer = self.dispatch.prepared(self.project, 'test', 'claude', 'audit-claude-1', freeze=True)
        self.dispatch.activate(self.project, 'test', offer['task'])

    def revision(self):
        return bridge.read_mapping(self.paths.app_file(self.project))['binding_revision']

    def hook(self, payload):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(core.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = core.cmd_hook(argparse.Namespace(timeout=0, listen=False))
        return code, out.getvalue(), err.getvalue()

    def diagnostics(self, session):
        path = Path(core.BUS) / 'hook-diagnostics.jsonl'
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] \
            if path.exists() else []
        return [row for row in rows if row.get('session') == session]

    def test_same_sid_primary_refresh_after_activation_keeps_the_auditor_waiter(self):
        self.issue()
        self.assertIsNotNone(self.dispatch.claude_child_wait(self.project, 'audit-claude-1'))
        before = self.revision()
        bridge.bind_session(self.paths, 'claude', self.project, 'primary-claude')  # same SID human refresh
        self.assertEqual(before + 1, self.revision())
        self.assertIsNotNone(self.dispatch.claude_child_wait(self.project, 'audit-claude-1'),
            'a same-SID revision bump after activation dropped the auditor listener')

    def test_primary_change_after_activation_ends_the_old_waiter(self):
        self.issue()
        bridge.bind_session(self.paths, 'claude', self.project, 'other-parent')
        self.assertIsNone(self.dispatch.claude_child_wait(self.project, 'audit-claude-1'))

    def test_stop_from_a_subfolder_cwd_still_arms_the_registered_audit_wait(self):
        self.issue()
        nested = self.project / '.worktrees' / 'v9-guard'
        nested.mkdir(parents=True)
        self.hook(dict(hook_event_name='Stop', cwd=str(nested), session_id='audit-claude-1',
                       stop_hook_active=False))
        phases = [row.get('phase') for row in self.diagnostics('audit-claude-1')]
        reasons = [row.get('reason') for row in self.diagnostics('audit-claude-1')]
        self.assertNotIn('app_missing', reasons, 'Stop resolved the nested folder instead of the request project')
        self.assertIn('launch_child_wait', phases)
        self.assertEqual('primary-claude', bridge.read_mapping(self.paths.app_file(self.project))['claude_session'])

    def test_auditor_that_already_answered_keeps_waiting_from_outside_cwd_without_a_wake(self):
        # SPEC F1: audit_task=None after its answer is not the end of the listener.
        # The fixture review has one auditor; model the two-sided comparing turn in which
        # Claude has already confirmed and Codex is still answering.
        import traodoi_audit_dispatch
        from traodoi_audit import audit_state as real_state, audit_task
        self.issue()
        def answered(events, kind):
            state = real_state(events, kind)
            if state and state['phase'] == 'scanning':
                state = dict(state, phase='comparing', participants=('claude', 'codex'),
                    findings={'claude': {}, 'codex': {}}, confirmations={'claude': {'status': 'accepted'}})
            return state
        self.enterContext(patch.object(traodoi_audit_dispatch, 'audit_state', side_effect=answered))
        state = answered(self.events(), 'review')
        self.assertIsNone(audit_task(state, 'claude', 'audit-claude-1'))
        self.assertIsNotNone(self.dispatch.claude_child_wait(self.project, 'audit-claude-1'))
        outside = Path(self.temp.name) / 'elsewhere'
        outside.mkdir()
        code, out, err = self.hook(dict(hook_event_name='Stop', cwd=str(outside), session_id='audit-claude-1',
                                        stop_hook_active=False))
        phases = [row.get('phase') for row in self.diagnostics('audit-claude-1')]
        self.assertIn('audit_project_located', phases)
        self.assertIn('launch_child_wait', phases)
        self.assertNotIn('[TRAODOI_WAKE]', err)
        self.assertEqual('primary-claude', bridge.read_mapping(self.paths.app_file(self.project))['claude_session'])

    def test_two_projects_claiming_one_auditor_is_ambiguous_and_never_wakes(self):
        self.issue()
        other = Path(self.temp.name) / 'other-project'
        other.mkdir()
        bridge.touch_app(self.paths, other, 'other-work')
        from traodoi_audit_dispatch import AuditDispatcher
        with patch.object(AuditDispatcher, 'claude_child_wait', return_value={'request_id': 'x'}):
            code, out, err = self.hook(dict(hook_event_name='Stop', cwd=str(Path(self.temp.name)),
                                            session_id='audit-claude-1', stop_hook_active=False))
        reasons = [row.get('reason') for row in self.diagnostics('audit-claude-1')]
        self.assertIn('audit_ambiguous', reasons)
        self.assertNotIn('[TRAODOI_WAKE]', err)

    def test_non_auditor_stop_from_a_subfolder_stays_unbound(self):
        self.issue()
        nested = self.project / 'sub'
        nested.mkdir()
        self.hook(dict(hook_event_name='Stop', cwd=str(nested), session_id='stranger-session',
                       stop_hook_active=False))
        phases = [row.get('phase') for row in self.diagnostics('stranger-session')]
        self.assertNotIn('launch_child_wait', phases)


if __name__ == '__main__':
    unittest.main()
