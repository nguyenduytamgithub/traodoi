"""CHỐT 150 native finding: Việc mới in a project that has no work yet.

Installed 4.0.1, main machine, project traodoi-kiem4 (app channel ''), 15:55:22:
the parent's Stop listener logged launch_wake_ready, then exited
ownership_changed_after_wait with code 0, so the parent never received the
Desktop launch offer. active_channel() turns the empty channel into None and
the post-wait check compared None with the wake's ''.
"""
import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture


class LaunchWakeEmptyChannelTests(unittest.TestCase):
    setUp_base = fixture.InitialConnectionTests.setUp

    def setUp(self):
        self.setUp_base()
        bridge.touch_app(self.paths, self.project, '', pid=os.getpid())  # live app, no work yet
        bridge.bind_session(self.paths, 'claude', self.project, 'parent')

    def hook(self, session='parent', active=True):
        payload = dict(hook_event_name='Stop', cwd=str(self.project), session_id=session,
                       stop_hook_active=active)
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_hook(argparse.Namespace(timeout=1, listen=False))
        return code, out.getvalue(), err.getvalue()

    def test_launch_offer_wakes_parent_when_project_has_no_work_yet(self):
        self.assertEqual('', bridge.read_mapping(self.paths.app_file(self.project))['channel'])
        with patch.object(traodoi, '_take_desktop_launch_notification', return_value=True):
            code, out, err = self.hook()
        self.assertEqual(2, code, err)
        self.assertIn('[TRAODOI_WAKE]', err)

    def test_other_session_still_cannot_take_the_offer(self):
        with patch.object(traodoi, '_take_desktop_launch_notification', return_value=True):
            code, _, err = self.hook(session='intruder')
        self.assertNotIn('[TRAODOI_WAKE]', err)

    def test_owner_change_during_wait_still_stops_the_wake(self):
        def take(*_):
            bridge.bind_session(self.paths, 'claude', self.project, 'replacement')
            return True
        with patch.object(traodoi, '_take_desktop_launch_notification', side_effect=take):
            code, _, err = self.hook()
        self.assertNotIn('[TRAODOI_WAKE]', err)


if __name__ == '__main__':
    unittest.main()
