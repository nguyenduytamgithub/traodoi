"""SPEC V6.5r2 section C: an expired preparation stops blocking new work.

Before: LaunchManager.prepare refused any active _OPEN record even past its deadline and
binding_reserved kept the fence, so one late Start blocked every later request until an owner
Stop (incidents #415/#428/#452). Only pending/ready/failed/uncertain past deadline become
'expired'; 'publishing' stays for journal recovery; activated/published are never expired.
"""
import time
import unittest
from pathlib import Path
import tempfile

import traodoi_bridge as bridge
import traodoi_launch as launch


class LaunchExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / 'Dự án hết hạn'
        self.project.mkdir()
        self.paths = bridge.RuntimePaths(Path(self.tmp.name) / 'bus')
        bridge.touch_app(self.paths, self.project, 'old-work')
        bridge.bind_session(self.paths, 'claude', self.project, 'old-claude')
        bridge.bind_session(self.paths, 'codex', self.project, 'old-codex')
        self.manager = launch.LaunchManager(self.paths)

    def old_request(self, request_id='request-1'):
        # Created 700 s ago with the default 600 s timeout: already past its deadline.
        return self.manager.prepare(self.project, request_id, 'new-work', ['claude', 'codex'],
            owner_action_hash='a' * 64, now=time.time() - 700)

    def test_expired_pending_request_releases_a_new_request(self):
        self.old_request()
        fresh = self.manager.prepare(self.project, 'request-2', 'new-work', ['claude'],
            owner_action_hash='b' * 64)
        self.assertEqual('pending', fresh['status'])
        self.assertEqual('expired', self.manager.read(self.project, 'request-1')['status'])

    def test_expired_request_no_longer_reserves_the_binding(self):
        self.old_request()
        with bridge._project_state_transaction(self.paths, self.project):
            self.assertFalse(launch.binding_reserved(self.paths, self.project))
        before = bridge._read_app(self.paths, self.project)['binding_revision']
        bridge.bind_session(self.paths, 'claude', self.project, 'old-claude')
        self.assertEqual(before + 1, bridge._read_app(self.paths, self.project)['binding_revision'])

    def test_late_ready_after_expiry_is_rejected(self):
        record = self.old_request()
        self.manager.expire_due(self.project)
        with self.assertRaises(ValueError):
            self.manager.ready(self.project, 'request-1', 'claude', 'late-claude',
                record['agents']['claude']['attempt_id'], work_id='new-work',
                binding_revision=record['binding_revision'])
        self.assertEqual('expired', self.manager.read(self.project, 'request-1')['status'])

    def test_expire_due_is_idempotent_and_keeps_a_live_request(self):
        self.old_request()
        self.assertEqual('expired', self.manager.expire_due(self.project)['status'])
        self.assertEqual('expired', self.manager.expire_due(self.project)['status'])
        live = launch.LaunchManager(self.paths)
        other = tempfile.TemporaryDirectory(); self.addCleanup(other.cleanup)
        project = Path(other.name) / 'live'; project.mkdir()
        bridge.touch_app(self.paths, project, 'w')
        live.prepare(project, 'request-live', 'w', ['claude'], owner_action_hash='c' * 64)
        self.assertEqual('pending', live.expire_due(project)['status'])

    def test_only_preparation_states_are_expirable(self):
        stamp = time.time()
        for status, due in (('pending', True), ('ready', True), ('failed', True), ('uncertain', True),
                            ('publishing', False), ('published', False), ('activated', False),
                            ('cancelled', False), ('expired', False)):
            with self.subTest(status=status):
                self.assertEqual(due, launch._due(dict(status=status, deadline=stamp - 1), stamp))
        self.assertFalse(launch._due(dict(status='pending', deadline=stamp + 1), stamp))


if __name__ == '__main__':
    unittest.main()
