import copy
import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock


class LivenessContractTests(unittest.TestCase):
    def probe(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.windows_liveness_probe'),
                             'A1 needs the isolated liveness/awake-union probe')
        return importlib.import_module('tools.windows_liveness_probe')

    def member(self, name='a', pid=100, creation=1000):
        return {'instance': name * 32, 'pid': pid, 'creation': creation,
                'actor': name * 64}

    def test_staggered_members_bill_union_once_and_one_can_close(self):
        p = self.probe()
        a, b = self.member(), self.member('b', 101, 1001)
        state = p.fresh_state('f' * 64, 'process', 100)
        state = p.transition(state, 100, 'f' * 64, {}, add=a)
        state = p.transition(state, 200, 'f' * 64, {a['instance']: 'ALIVE'}, add=b)
        both = {a['instance']: 'ALIVE', b['instance']: 'ALIVE'}
        state = p.transition(state, 300, 'f' * 64, both, remove=a['instance'])
        state = p.transition(state, 500, 'f' * 64, {b['instance']: 'ALIVE'}, remove=b['instance'])
        self.assertEqual(state['total_ms'], 400)
        self.assertEqual(state['members'], {})

    def test_delayed_heartbeat_does_not_make_a_live_member_dead(self):
        p = self.probe()
        a = self.member()
        state = p.transition(p.fresh_state('f' * 64, 'process', 100), 100, 'f' * 64, {}, add=a)
        state = p.transition(state, 10_000_100, 'f' * 64, {a['instance']: 'ALIVE'})
        self.assertEqual(state['total_ms'], 10_000_000)

    def test_all_crashed_members_stop_at_last_checkpoint_and_new_instance_has_no_gap(self):
        p = self.probe()
        a, b = self.member(), self.member('b', 101, 1001)
        state = p.transition(p.fresh_state('f' * 64, 'process', 100), 100, 'f' * 64, {}, add=a)
        state = p.transition(state, 200, 'f' * 64, {a['instance']: 'ALIVE'})
        state = p.transition(state, 900, 'f' * 64, {a['instance']: 'DEAD'}, add=b)
        self.assertEqual(state['total_ms'], 100)
        state = p.transition(state, 1000, 'f' * 64, {b['instance']: 'ALIVE'})
        self.assertEqual(state['total_ms'], 200)

    def test_unknown_or_missing_observation_preserves_original_state(self):
        p = self.probe()
        a = self.member()
        state = p.transition(p.fresh_state('f' * 64, 'process', 100), 100, 'f' * 64, {}, add=a)
        before = copy.deepcopy(state)
        for observations in ({a['instance']: 'UNKNOWN'}, {}, {a['instance']: 'TTL_EXPIRED'}):
            with self.subTest(observations=observations), self.assertRaises(ValueError):
                p.transition(state, 1000, 'f' * 64, observations)
            self.assertEqual(state, before)

    def test_reboot_does_not_connect_old_uptime_even_when_new_clock_is_larger(self):
        p = self.probe()
        a = self.member()
        state = p.transition(p.fresh_state('f' * 64, 'process', 100), 100, 'f' * 64, {}, add=a)
        state = p.transition(state, 200, 'f' * 64, {a['instance']: 'ALIVE'})
        state = p.transition(state, 5000, 'e' * 64, {a['instance']: 'DEAD'})
        self.assertEqual(state['total_ms'], 100)
        self.assertEqual(state['members'], {})

    def test_apparent_boot_change_with_live_or_unknown_old_instance_blocks(self):
        p = self.probe()
        a = self.member()
        state = p.transition(p.fresh_state('f' * 64, 'process', 100), 100, 'f' * 64, {}, add=a)
        before = copy.deepcopy(state)
        for status in ('ALIVE', 'UNKNOWN'):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, 'boot'):
                p.transition(state, 5000, 'e' * 64, {a['instance']: status})
            self.assertEqual(state, before)

    def test_clock_regression_same_boot_and_bad_state_never_reset(self):
        p = self.probe()
        initial = p.fresh_state('f' * 64, 'process', 100)
        for change in ({'members': []}, {'members': False}, {'total_ms': True},
                       {'last_ms': -1}, {'boot': ''}, {'schema': False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                p.transition(initial | change, 200, 'f' * 64, {})
        with self.assertRaisesRegex(ValueError, 'regress'):
            p.transition(initial, 99, 'f' * 64, {})

    def test_process_access_denied_never_means_dead(self):
        p = self.probe()
        kernel = mock.Mock()
        kernel.OpenProcess.return_value = 0
        for error, expected in ((5, 'UNKNOWN'), (87, 'DEAD'), (6, 'UNKNOWN')):
            with self.subTest(error=error), mock.patch.object(p, '_kernel', return_value=kernel), \
                    mock.patch.object(p.ctypes, 'get_last_error', return_value=error):
                self.assertEqual(p.process_status(self.member())['status'], expected)

    def test_sync_access_denied_and_wait_failure_remain_unknown_and_close_handles(self):
        p = self.probe()
        for wait_handle in (0, 222):
            kernel = mock.Mock()
            kernel.OpenProcess.side_effect = [111, wait_handle]
            kernel.WaitForSingleObject.return_value = 0xFFFFFFFF
            with self.subTest(wait_handle=wait_handle), mock.patch.object(p, '_kernel', return_value=kernel), \
                    mock.patch.object(p, '_creation', return_value=1000), \
                    mock.patch.object(p.ctypes, 'get_last_error', return_value=5):
                result = p.process_status(self.member())
            self.assertEqual(result['status'], 'UNKNOWN')
            self.assertEqual(result['query_limited'], 'OK')
            self.assertEqual(kernel.CloseHandle.call_count, 2 if wait_handle else 1)

    def test_pid_reuse_is_dead_for_the_original_creation(self):
        p = self.probe()
        with mock.patch.object(p, '_process_observation', return_value={'status': 'ALIVE', 'creation': 2000}):
            result = p.process_status(self.member())
        self.assertEqual(result['status'], 'DEAD')
        self.assertEqual(result['reason'], 'PID_REUSED')

    def test_guard_rejects_elevation_and_non_acceptance_paths(self):
        p = self.probe()
        with mock.patch.object(p, 'is_elevated', return_value=True):
            with self.assertRaisesRegex(ValueError, 'unelevated'):
                p.guard_runtime()
        for root in ('C:/Users/Admin/.traodoi', 'C:/ProgramData/TraoDoi',
                     'C:/ProgramData/TraoDoi-Acceptance-' + '0' * 32 + '/nested'):
            with self.subTest(root=root), self.assertRaises(ValueError):
                p.guarded_root(root)

    def test_lifetime_lock_only_os_lock_conflict_is_alive(self):
        p = self.probe()
        for code, expected in ((33, 'ALIVE'), (5, 'UNKNOWN'), (2, 'UNKNOWN'), (0, 'DEAD')):
            with self.subTest(code=code), mock.patch.object(p, '_try_lifetime_lock', return_value=code):
                self.assertEqual(p.lock_status(Path('unused'))['status'], expected)


@unittest.skipUnless(os.name == 'nt', 'Windows API checks')
class WindowsLivenessApiTests(unittest.TestCase):
    def probe(self):
        return LivenessContractTests().probe()

    def test_self_process_is_alive_and_changed_creation_is_reused(self):
        p = self.probe()
        observation = p._process_observation(os.getpid())
        self.assertEqual(observation['status'], 'ALIVE', observation)
        member = {'pid': os.getpid(), 'creation': observation['creation'] + 1}
        self.assertEqual(p.process_status(member)['reason'], 'PID_REUSED')

    def test_actual_child_exit_is_dead_including_exit_code_259(self):
        p = self.probe()
        child = subprocess.Popen([sys.executable, '-c', 'import time,sys; time.sleep(2); sys.exit(259)'])
        try:
            observation = p._process_observation(child.pid)
            self.assertEqual(observation['status'], 'ALIVE', observation)
            member = {'pid': child.pid, 'creation': observation['creation']}
            child.wait(timeout=10)
            self.assertEqual(p.process_status(member)['status'], 'DEAD')
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)

    def test_boot_digest_stable_and_not_a_raw_identifier(self):
        p = self.probe()
        first = p.boot_digest()
        self.assertRegex(first, r'^[0-9a-f]{64}$')
        self.assertEqual(first, p.boot_digest())

    def test_boot_digest_works_without_powershell_on_path(self):
        p = self.probe()
        with mock.patch.dict(os.environ, {'PATH': 'C:\\Windows\\System32'}):
            self.assertRegex(p.boot_digest(), r'^[0-9a-f]{64}$')

    def test_cli_refuses_real_paths_before_touching_files(self):
        p = self.probe()
        result = subprocess.run([sys.executable, '-m', 'tools.windows_liveness_probe',
                                 'init', '--root', 'C:/ProgramData/TraoDoi'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['status'], 'BLOCKED')

    def cli(self, *args):
        result = subprocess.run([sys.executable, '-m', 'tools.windows_liveness_probe', *args],
                                capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def child(self, root, seconds, end='graceful'):
        return subprocess.Popen([sys.executable, '-m', 'tools.windows_liveness_probe',
                                 'participant', '--root', str(root), '--seconds', str(seconds),
                                 '--heartbeat-ms', '0', '--end', end],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_real_overlapping_processes_bill_union_in_process_and_lock_modes(self):
        p = self.probe()
        if p.is_elevated():
            self.skipTest('Acceptance CLI deliberately rejects elevation')
        for mode in ('process', 'lock'):
            with self.subTest(mode=mode):
                root = Path(self.cli('init', '--mode', mode)['root'])
                a = self.child(root, 3)
                b = None
                try:
                    a_ready = json.loads(a.stdout.readline())
                    self.assertEqual(a_ready['status'], 'READY', a_ready)
                    b = self.child(root, 4)
                    b_ready = json.loads(b.stdout.readline())
                    self.assertEqual(b_ready['status'], 'READY', b_ready)
                    self.assertEqual(len(b_ready['state']['members']), 2)
                    a_output, a_error = a.communicate(timeout=15)
                    self.assertEqual(a.returncode, 0, a_output + a_error)
                    inspected = self.cli('inspect', '--root', str(root))
                    self.assertEqual(len(inspected['state']['members']), 1)
                    self.assertEqual(next(iter(inspected['observations'].values()))['effective']['status'], 'ALIVE')
                    b_output, b_error = b.communicate(timeout=15)
                    self.assertEqual(b.returncode, 0, b_output + b_error)
                    closed = json.loads(b_output)
                    self.assertEqual(closed['status'], 'CLOSED')
                    self.assertEqual(closed['state']['members'], {})
                    self.assertEqual(closed['state']['total_ms'], closed['awake_ms'] - a_ready['awake_ms'])
                    self.assertLess(closed['state']['total_ms'], 6500)
                finally:
                    for child in (a, b):
                        if child is not None and child.poll() is None:
                            child.kill()
                            child.communicate(timeout=10)

    def test_real_crash_releases_lifetime_lock_and_preserves_last_checkpoint(self):
        p = self.probe()
        if p.is_elevated():
            self.skipTest('Acceptance CLI deliberately rejects elevation')
        root = Path(self.cli('init', '--mode', 'lock')['root'])
        child = self.child(root, 2, 'crash')
        try:
            ready = json.loads(child.stdout.readline())
            self.assertEqual(ready['status'], 'READY', ready)
            member = ready['member']
            path = root / ('instance-' + member['instance'] + '.lock')
            self.assertEqual(p.lock_status(path)['status'], 'ALIVE')
            child.communicate(timeout=10)
            self.assertEqual(child.returncode, 23)
            self.assertEqual(p.lock_status(path)['status'], 'DEAD')
            checked = self.cli('checkpoint', '--root', str(root))
            self.assertEqual(checked['state']['total_ms'], ready['state']['total_ms'])
            self.assertEqual(checked['state']['members'], {})
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=10)

    def test_unknown_checkpoint_does_not_replace_durable_state(self):
        p = self.probe()
        if p.is_elevated():
            self.skipTest('Acceptance CLI deliberately rejects elevation')
        root = Path(self.cli('init')['root'])
        state = p.read_state(root)
        member = LivenessContractTests().member()
        with mock.patch.object(p, 'observations_for', return_value={}):
            p.checkpoint(root, state['boot'], add=member)
        before = (root / 'liveness.bin').read_bytes()
        unknown = {member['instance']: {'effective': {'status': 'UNKNOWN'}}}
        with mock.patch.object(p, 'observations_for', return_value=unknown):
            with self.assertRaisesRegex(ValueError, 'UNKNOWN'):
                p.checkpoint(root, state['boot'])
        self.assertEqual((root / 'liveness.bin').read_bytes(), before)

    def test_paused_startup_readers_serialize_with_a_concurrent_checkpoint(self):
        p = self.probe()
        if p.is_elevated():
            self.skipTest('Acceptance CLI deliberately rejects elevation')
        # Hold a real Windows read handle at the initial marker and mode reads.
        # A concurrent os.replace must wait for our shared lock, not fail with
        # WinError 5 because this reader forgot to participate in that lock.
        reader_code = r'''
import sys
from pathlib import Path
from unittest import mock
from tools import windows_liveness_probe as p
root, step, pause_at = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
original = Path.read_bytes
count = 0
def paused_read(path):
    global count
    if path == root / 'liveness.bin':
        count += 1
        if count == pause_at:
            with path.open('rb') as stream:
                print('READER_OPEN', flush=True)
                assert sys.stdin.readline().strip() == 'RELEASE'
                return stream.read()
    return original(path)
with mock.patch.object(Path, 'read_bytes', paused_read):
    raise SystemExit(p.main([step, '--root', str(root), '--seconds', '1', '--heartbeat-ms', '0']))
'''
        writer_code = r'''
import sys
from contextlib import contextmanager
from tools import windows_liveness_probe as p
original = p.state_lock
@contextmanager
def observed_lock(root):
    print('WRITER_REQUEST', flush=True)
    with original(root):
        yield
p.state_lock = observed_lock
raise SystemExit(p.main(['checkpoint', '--root', sys.argv[1]]))
'''
        for step, pause_at in (('inspect', 1), ('participant', 2)):
            with self.subTest(step=step, pause_at=pause_at):
                root = Path(self.cli('init')['root'])
                reader = subprocess.Popen([sys.executable, '-c', reader_code, str(root), step, str(pause_at)],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True)
                writer = None
                try:
                    self.assertEqual(reader.stdout.readline().strip(), 'READER_OPEN')
                    writer = subprocess.Popen([sys.executable, '-c', writer_code, str(root)],
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    self.assertEqual(writer.stdout.readline().strip(), 'WRITER_REQUEST')
                    try:
                        writer.wait(timeout=0.75)
                    except subprocess.TimeoutExpired:
                        pass  # The fixed writer is waiting behind the reader's lock.
                    reader.stdin.write('RELEASE\n')
                    reader.stdin.flush()
                    reader_output, reader_error = reader.communicate(timeout=15)
                    writer_output, writer_error = writer.communicate(timeout=15)
                    self.assertEqual(reader.returncode, 0, reader_output + reader_error)
                    self.assertEqual(writer.returncode, 0, writer_output + writer_error)
                    p.validate_state(p.read_state(root))
                finally:
                    for child in (reader, writer):
                        if child is not None and child.poll() is None:
                            child.kill()
                            child.communicate(timeout=10)


if __name__ == '__main__':
    unittest.main()
