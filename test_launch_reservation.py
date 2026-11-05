"""Real BUS checks: partial or late Desktop launch must never steal ownership."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import traodoi_bridge as bridge
try:
    import traodoi_launch as launch
except ModuleNotFoundError:
    launch = None


class LaunchReservationTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(launch, 'Desktop launch reservation is not implemented')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / 'Dự án kiểm tra'
        self.project.mkdir()
        self.paths = bridge.RuntimePaths(Path(self.tmp.name) / 'bus')
        bridge.touch_app(self.paths, self.project, 'old-work')
        bridge.bind_session(self.paths, 'claude', self.project, 'old-claude')
        bridge.bind_session(self.paths, 'codex', self.project, 'old-codex')
        self.before = bridge._read_app(self.paths, self.project)
        self.manager = launch.LaunchManager(self.paths)
        self.request = self.manager.prepare(self.project, 'request-1', 'new-work',
            ['claude', 'codex'], owner_action_hash='a' * 64)

    def ready(self, agent, *, request=None, **overrides):
        req = request or self.manager.read(self.project)
        params = dict(work_id='new-work', binding_revision=self.before['binding_revision'])
        params.update(overrides)
        return self.manager.ready(self.project, req['request_id'], agent,
            'fresh-' + agent, req['agents'][agent]['attempt_id'], **params)

    def test_one_ready_agent_never_transfers_current_bindings_or_publishes(self):
        self.ready('claude')
        with self.assertRaisesRegex(ValueError, 'sẵn sàng'):
            self.manager.require_ready(self.project, 'request-1', owner_action_hash='a' * 64)
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))
        self.assertFalse((self.paths.home / 'threads').exists())
        self.ready('codex')
        checked = self.manager.require_ready(self.project, 'request-1', owner_action_hash='a' * 64)
        self.assertEqual('ready', checked['status'])
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))

    def test_normal_join_cannot_steal_a_preparing_reservation(self):
        for agent in ('claude', 'codex'):
            self.assertIsNone(bridge.bind_session(self.paths, agent, self.project, 'late-' + agent))
            self.assertEqual('old-work', bridge.bind_session(self.paths, agent,
                self.project, 'old-' + agent))
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))
        self.ready('claude')
        self.ready('codex')
        self.assertIsNone(bridge.bind_session(self.paths, 'codex', self.project, 'fresh-codex'))

    def test_ready_requires_exact_work_revision_attempt_and_fresh_session(self):
        for replacement in ({'work_id': 'another-work'}, {'binding_revision': 0}):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                self.ready('codex', **replacement)
        attempt = self.request['agents']['codex']['attempt_id']
        for session, nonce in (('old-codex', attempt), ('fresh-codex', 'stale-attempt')):
            with self.subTest(session=session, nonce=nonce), self.assertRaises(ValueError):
                self.manager.ready(self.project, 'request-1', 'codex', session, nonce,
                    work_id='new-work', binding_revision=self.before['binding_revision'])
        self.assertEqual('pending', self.manager.read(self.project)['agents']['codex']['status'])

    def test_retry_only_failed_agent_rejects_late_receipt_and_preserves_other_ready(self):
        self.ready('claude')
        before_retry = self.manager.read(self.project)
        old_attempt = before_retry['agents']['codex']['attempt_id']
        self.manager.fail(self.project, 'request-1', 'codex', old_attempt, 'App chưa sẵn sàng')
        retried = self.manager.retry(self.project, 'request-1', 'codex')
        self.assertEqual(before_retry['agents']['claude'], retried['agents']['claude'])
        self.assertNotEqual(old_attempt, retried['agents']['codex']['attempt_id'])
        with self.assertRaises(ValueError):
            self.ready('codex', request=before_retry)
        self.ready('codex', request=retried)
        self.assertEqual('ready', self.manager.read(self.project)['status'])

    def test_uncertain_send_never_becomes_an_automatic_retry(self):
        attempt = self.request['agents']['codex']['attempt_id']
        self.manager.fail(self.project, 'request-1', 'codex', attempt, 'Không rõ đã gửi', uncertain=True)
        with self.assertRaisesRegex(ValueError, 'chưa rõ'):
            self.manager.retry(self.project, 'request-1', 'codex')
        self.assertEqual(attempt, self.manager.read(self.project)['agents']['codex']['attempt_id'])
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))

    def test_cancel_rejects_late_ready_and_keeps_old_work_and_bindings(self):
        self.manager.cancel(self.project, 'request-1')
        with self.assertRaises(ValueError):
            self.ready('codex', request=self.request)
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))
        self.assertEqual('old-work', bridge.bind_session(self.paths, 'codex', self.project, 'intentional-human'))

    def test_restart_and_heartbeat_preserve_reservation_without_recounting_receipts(self):
        accepted = self.ready('claude')
        bridge.touch_app(self.paths, self.project, 'old-work', pid=12345)
        restarted = launch.LaunchManager(self.paths)
        self.assertEqual(accepted, restarted.read(self.project))
        self.assertIsNone(bridge.bind_session(self.paths, 'codex', self.project, 'late-codex'))
        self.assertEqual(accepted, self.ready('claude'))
        with self.assertRaises(ValueError):
            restarted.prepare(self.project, 'request-2', 'different-work',
                ['codex'], owner_action_hash='b' * 64)

    def test_fingerprint_change_and_expiry_prevent_publication(self):
        self.ready('claude')
        self.ready('codex')
        with self.assertRaises(ValueError):
            self.manager.require_ready(self.project, 'request-1', owner_action_hash='b' * 64)
        with self.assertRaisesRegex(ValueError, 'hết hạn'):
            self.manager.require_ready(self.project, 'request-1', owner_action_hash='a' * 64,
                now=self.request['deadline'] + 1)
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))

    def test_damaged_active_record_fails_closed_without_ownership_change(self):
        path = self.manager.request_file(self.project, 'request-1')
        damaged = copy.deepcopy(self.request)
        damaged['agents']['codex']['attempt_id'] = ''
        bridge.write_mapping_atomic(path, damaged)
        with self.assertRaises(bridge.InvalidStateError):
            self.manager.read(self.project)
        with self.assertRaises(bridge.InvalidStateError):
            bridge.bind_session(self.paths, 'codex', self.project, 'late-codex')
        self.assertEqual(self.before, bridge._read_app(self.paths, self.project))

    def test_request_named_active_cannot_overwrite_its_own_pointer(self):
        self.manager.cancel(self.project, 'request-1')
        prepared = self.manager.prepare(self.project, 'active', 'new-work',
            ['codex'], owner_action_hash='a' * 64)
        self.assertEqual(prepared, self.manager.read(self.project))

    def test_repeat_prepare_keeps_nonce_and_deadline_and_never_resurrects_cancel(self):
        repeated = self.manager.prepare(self.project, 'request-1', 'new-work',
            ['codex', 'claude'], owner_action_hash='a' * 64, timeout=100000)
        self.assertEqual(self.request, repeated)
        self.manager.cancel(self.project, 'request-1')
        repeated = self.manager.prepare(self.project, 'request-1', 'new-work',
            ['codex', 'claude'], owner_action_hash='a' * 64)
        self.assertEqual('cancelled', repeated['status'])

    def test_new_owner_work_selection_invalidates_ready_receipt(self):
        bridge.touch_app(self.paths, self.project, 'another-existing-work')
        with self.assertRaisesRegex(ValueError, 'thay đổi'):
            self.ready('codex')
        self.assertEqual('pending', self.manager.read(self.project)['agents']['codex']['status'])

    def test_old_request_cannot_cancel_or_claim_a_replacement_request(self):
        self.manager.cancel(self.project, 'request-1')
        replacement = self.manager.prepare(self.project, 'request-2', 'new-work',
            ['codex'], owner_action_hash='a' * 64)
        with self.assertRaises(ValueError):
            self.manager.cancel(self.project, 'request-1')
        with self.assertRaises(ValueError):
            self.ready('codex', request=self.request)
        self.assertEqual(replacement, self.manager.read(self.project))

    def test_corrupt_ready_session_cannot_be_accepted_as_a_valid_receipt(self):
        self.ready('claude')
        self.ready('codex')
        valid = self.manager.read(self.project)
        for change in ('old-session', 'duplicate-session', 'boolean-version', 'broken-status'):
            damaged = copy.deepcopy(valid)
            if change == 'old-session':
                damaged['agents']['codex']['session'] = 'old-codex'
            elif change == 'duplicate-session':
                damaged['agents']['codex']['session'] = 'fresh-claude'
            elif change == 'boolean-version':
                damaged['version'] = True
            else:
                damaged['agents']['codex']['status'] = []
            bridge.write_mapping_atomic(self.manager.request_file(self.project, 'request-1'), damaged)
            with self.subTest(change=change), self.assertRaises(bridge.InvalidStateError):
                self.manager.require_ready(self.project, 'request-1', owner_action_hash='a' * 64)

    def test_source_installer_runtime_can_bind_without_the_repository_on_sys_path(self):
        import install
        runtime = Path(self.tmp.name) / 'installed runtime'
        runtime.mkdir()
        for name in install.RUNTIME_FILES:
            (runtime / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(__file__).parent / name, runtime / name)
        script = '''import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from traodoi_bridge import RuntimePaths,touch_app,bind_session
paths=RuntimePaths(Path(sys.argv[2]))
touch_app(paths,sys.argv[3],'fixture-work')
print(json.dumps({'channel':bind_session(paths,'codex',sys.argv[3],'fixture-session')}))
'''
        proc = subprocess.run([sys.executable, '-I', '-c', script, str(runtime),
            str(Path(self.tmp.name) / 'packaged-bus'), str(self.project)],
            cwd=runtime, capture_output=True, text=True, timeout=20)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual({'channel': 'fixture-work'}, json.loads(proc.stdout))


if __name__ == '__main__':
    unittest.main()
