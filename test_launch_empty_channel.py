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


class JoinEmptyChannelOfferTests(unittest.TestCase):
    """Codex native finding (parent 01a1b512, 15:55:31): the woken parent's plain
    join printed no TRAODOI_DESKTOP_LAUNCH_OFFER because cmd_join also used
    active_channel(), so '' became None and join returned before the offer."""
    setUp_base = fixture.InitialConnectionTests.setUp

    def setUp(self):
        self.setUp_base()
        bridge.touch_app(self.paths, self.project, '', pid=os.getpid())
        bridge.bind_session(self.paths, 'claude', self.project, 'claude-parent')
        bridge.bind_session(self.paths, 'codex', self.project, 'codex-parent')

    def join(self, agent, session):
        out, err = io.StringIO(), io.StringIO()
        offer = 'TRAODOI_DESKTOP_LAUNCH_OFFER={"agent": "%s"}\n' % agent
        with patch.object(traodoi, '_desktop_launch_offer', return_value=offer) as offered, \
                redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_join(argparse.Namespace(agent=agent, project=str(self.project),
                                                       session=session, bind=False))
        return code, out.getvalue(), err.getvalue(), offered.call_count

    def test_both_parents_see_the_offer_in_a_project_without_work(self):
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                code, out, err, calls = self.join(agent, agent + '-parent')
                self.assertEqual(0, code, err)
                self.assertEqual(1, calls)
                self.assertIn('TRAODOI_DESKTOP_LAUNCH_OFFER=', out)
        self.assertFalse((self.paths.home / 'cursors' / 'claude.json').exists())
        self.assertFalse((self.paths.home / 'cursors' / 'codex.json').exists())

    def test_due_block_closes_join_in_a_project_without_work(self):
        # 4.0.7 P1: the closing launch summary also exists when join has no messages.
        def offer(args, project, due=None):
            due.append(dict(identity={'agent': 'claude'}, deadline=0, text='TRAODOI_DESKTOP_LAUNCH_DUE=YES\n'))
            return 'TRAODOI_DESKTOP_LAUNCH_OFFER={"agent": "claude"}\n'
        out = io.StringIO()
        with patch.object(traodoi, '_desktop_launch_offer', side_effect=offer), \
                patch.object(traodoi, '_launch_due_valid', return_value=True), redirect_stdout(out):
            self.assertEqual(0, traodoi.cmd_join(argparse.Namespace(agent='claude', project=str(self.project),
                                                                    session='claude-parent', bind=False)))
        self.assertTrue(out.getvalue().rstrip().endswith('TRAODOI_DESKTOP_LAUNCH_DUE=YES'), out.getvalue()[-300:])

    def test_foreign_session_gets_no_offer(self):
        code, out, err, calls = self.join('claude', 'intruder')
        self.assertEqual(0, calls)
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_OFFER=', out)

    def test_stale_app_still_gets_no_offer(self):
        bridge.touch_app(self.paths, self.project, '', pid=os.getpid(), now=0)
        code, out, err, calls = self.join('claude', 'claude-parent')
        self.assertEqual(0, calls)
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_OFFER=', out)


if __name__ == '__main__':
    unittest.main()
