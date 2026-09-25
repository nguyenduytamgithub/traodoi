"""Official worktree fixes must retain every DEMO admission boundary."""
import io
from contextlib import redirect_stdout
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
from test_demo_helpers import FakeTrial
import test_hook_worktree as worktree_fixture


class DemoHookParityTests(unittest.TestCase):
    setUp = worktree_fixture.HookWorktreeTests.setUp
    append = worktree_fixture.HookWorktreeTests.append
    git = worktree_fixture.HookWorktreeTests.git
    hook = worktree_fixture.HookWorktreeTests.hook

    def inactive_trials(self):
        return [FakeTrial('expired'), FakeTrial('unavailable'), FakeTrial(has_gui=False)]

    def join(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = traodoi.main(['--home', str(self.home), 'join', '--as', 'claude',
                '--project', str(self.worktree), '--session', 'session', '--bind'])
        return code, output.getvalue()

    def test_inactive_worktree_never_binds_wakes_or_consumes(self):
        before = self.paths.bindings_file.read_bytes()
        for trial in self.inactive_trials():
            with self.subTest(mode=trial.status_value), patch.object(traodoi, 'get_demo_trial', return_value=trial):
                self.assertEqual((0, '', ''), self.hook())
                self.assertEqual((0, '', ''), self.hook(event='UserPromptSubmit', prompt='hello'))
                code, output = self.join()
                self.assertEqual(0, code)
                self.assertNotIn('USER_REPLY_DUE=YES', output)
                self.assertFalse(self.paths.claude_wake_file(self.home).exists())
                self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_loss_during_resolution_prevents_prompt_and_join_admission(self):
        for trial in self.inactive_trials():
            for action in ('prompt', 'join'):
                active = FakeTrial()
                before = self.paths.bindings_file.read_bytes()
                def resolve(*args):
                    project = bridge.session_project(*args)
                    active.status_value = trial.status_value
                    return project
                with self.subTest(mode=trial.status_value, action=action), \
                     patch.object(traodoi, 'get_demo_trial', return_value=active), \
                     patch.object(traodoi, 'session_project', side_effect=resolve):
                    result = self.join() if action == 'join' else self.hook(event='UserPromptSubmit', prompt='hi')
                    self.assertEqual((0, ''), result[:2])
                    self.assertEqual(before, self.paths.bindings_file.read_bytes())

    def test_loss_after_wait_does_not_save_receipt_or_emit_wake(self):
        for trial in self.inactive_trials():
            active = FakeTrial()
            def wait(*args, **kwargs):
                wake = bridge.wait_for_unread(*args, **kwargs)
                self.assertIsNotNone(wake)
                active.status_value = trial.status_value
                return wake
            with self.subTest(mode=trial.status_value), \
                 patch.object(traodoi, 'get_demo_trial', return_value=active), \
                 patch.object(traodoi, 'wait_for_unread', side_effect=wait):
                self.assertEqual((0, '', ''), self.hook())
                self.assertFalse(self.paths.claude_wake_file(self.home).exists())

    def test_loss_during_receipt_flush_preserves_prior_marker_and_allows_later_delivery(self):
        for trial in self.inactive_trials():
            for prior in (False, True):
                active = FakeTrial()
                marker = self.paths.claude_wake_file(self.home)
                if marker.exists():
                    marker.unlink()
                if prior:
                    bridge.save_claude_wake(self.paths, self.home, 'session', bridge.ClaudeWake('work', 0))
                before = marker.read_bytes() if marker.exists() else None
                native_fsync = bridge.os.fsync
                def flush_then_lose_authority(fd):
                    native_fsync(fd)
                    active.status_value = trial.status_value
                with self.subTest(mode=trial.status_value, prior=prior), \
                     patch.object(traodoi, 'get_demo_trial', return_value=active):
                    with patch.object(bridge.os, 'fsync', side_effect=flush_then_lose_authority):
                        self.assertEqual((0, '', ''), self.hook())
                    self.assertEqual(before, marker.read_bytes() if marker.exists() else None)
                    active.status_value = FakeTrial().status_value
                    self.assertEqual(2, self.hook()[0])

    def test_receipt_error_cannot_bypass_trial_loss(self):
        for trial in self.inactive_trials():
            active = FakeTrial()
            def fail_write(*args, **kwargs):
                active.status_value = trial.status_value
                raise PermissionError('fixture')
            with self.subTest(mode=trial.status_value), \
                 patch.object(traodoi, 'get_demo_trial', return_value=active), \
                 patch.object(traodoi, 'save_claude_wake', side_effect=fail_write):
                code, output, error = self.hook()
                self.assertEqual(0, code)
                self.assertEqual('', output)
                self.assertNotIn('[TRAODOI_WAKE]', error)
                self.assertFalse(self.paths.claude_wake_file(self.home).exists())


if __name__ == '__main__':
    unittest.main()
