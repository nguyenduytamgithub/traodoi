"""Isolated native mutex acceptance: no product store, accounts or power actions."""
import ctypes
import contextlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import unittest
from unittest import mock


class MutexProbeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.windows_mutex_probe'),
                             'The isolated mutex probe has not been implemented')
        self.p = importlib.import_module('tools.windows_mutex_probe')

    def test_namespace_rejects_product_names_and_reuse_input_before_native_calls(self):
        for name in ('Global\\TraoDoi', 'Local\\TraoDoi-Acceptance-Mutex-' + 'a'*32,
                     'Global\\TraoDoi-Acceptance-Mutex-' + 'A'*32, '', 'a'*32):
            with self.subTest(name=name), mock.patch.object(self.p, '_api') as api:
                with self.assertRaises(ValueError):
                    self.p.observe(name)
                api.assert_not_called()

    def test_unique_names_are_random_and_acceptance_only(self):
        first, second = self.p.new_name(), self.p.new_name()
        self.assertNotEqual(first, second)
        self.assertRegex(first, r'^Global\\TraoDoi-Acceptance-Mutex-[0-9a-f]{32}$')


@unittest.skipUnless(os.name == 'nt', 'Genuine Windows kernel-object tests')
class NativeMutexProbeTests(MutexProbeTests):
    def test_own_wait_is_rejected_and_does_not_add_recursive_ownership(self):
        with self.p.Owner.create() as owner:
            result = self.p.observe(owner.name)
            self.assertEqual('UNKNOWN', result['status'])
            self.assertEqual('SELF_WAIT_REJECTED', result['reason'])
            name = owner.name
        self.assertEqual('DEAD', self.p.observe(name)['status'])
        self.assertEqual('OBJECT_MISSING', self.p.observe(name)['reason'])

    def test_dacl_grants_only_builtin_users_minimal_mask(self):
        with self.p.Owner.create() as owner:
            self.assertEqual([{'type': 'allow', 'trustee': 'BU', 'mask': 0x100001}],
                             self.p.dacl_evidence(owner.name))
            kernel = self.p._api().kernel
            denied = kernel.OpenMutexW(0x10000, False, owner.name)  # DELETE is not granted.
            error = ctypes.get_last_error()
            if denied:
                kernel.CloseHandle(denied)
            self.assertFalse(denied)
            self.assertEqual(5, error)

    def test_missing_is_dead_but_denied_and_other_open_errors_are_unknown(self):
        for error, expected in ((2, 'DEAD'), (5, 'UNKNOWN'), (6, 'UNKNOWN'), (87, 'UNKNOWN')):
            api = mock.Mock()
            def opened(*args):
                ctypes.set_last_error(error)
                return 0
            api.kernel.OpenMutexW.side_effect = opened
            with self.subTest(error=error), mock.patch.object(self.p, '_api', return_value=api):
                self.assertEqual(expected, self.p.observe(self.p.new_name())['status'])
                api.kernel.CreateMutexExW.assert_not_called()

    def test_failed_wait_and_release_are_unknown_and_handle_is_closed(self):
        for wait, error, release_ok in ((0xffffffff, 6, True), (0x80, 288, False), (0, 288, False)):
            api = mock.Mock()
            api.kernel.OpenMutexW.return_value = 123
            def waited(*args):
                ctypes.set_last_error(error)
                return wait
            api.kernel.WaitForSingleObject.side_effect = waited
            api.kernel.ReleaseMutex.return_value = release_ok
            api.kernel.CloseHandle.return_value = True
            with self.subTest(wait=wait), mock.patch.object(self.p, '_api', return_value=api):
                self.assertEqual('UNKNOWN', self.p.observe(self.p.new_name())['status'])
                api.kernel.CloseHandle.assert_called_once_with(123)

    def test_observation_exception_still_closes_and_returns_unknown(self):
        api = mock.Mock()
        api.kernel.OpenMutexW.return_value = 123
        api.kernel.WaitForSingleObject.side_effect = OSError('injected native observation failure')
        api.kernel.CloseHandle.return_value = True
        with mock.patch.object(self.p, '_api', return_value=api):
            self.assertEqual('UNKNOWN', self.p.observe(self.p.new_name())['status'])
            api.kernel.CloseHandle.assert_called_once_with(123)

    def test_native_failure_keeps_api_and_win32_number_in_cli_evidence(self):
        api = mock.Mock()
        def conversion(*args):
            ctypes.set_last_error(5)
            return False
        api.security.ConvertStringSecurityDescriptorToSecurityDescriptorW.side_effect = conversion
        output = io.StringIO()
        with mock.patch.object(self.p, '_api', return_value=api), contextlib.redirect_stdout(output):
            self.assertEqual(2, self.p.main(['owner', '--seconds', '0.01']))
        result = json.loads(output.getvalue())
        self.assertEqual(5, result['error'])
        self.assertEqual('ConvertStringSecurityDescriptor', result['api'])

    def test_closed_owner_nonce_cannot_be_recreated_in_same_probe(self):
        with self.p.Owner.create() as owner:
            name = owner.name
        with self.assertRaisesRegex(ValueError, 'REUSE'):
            self.p.Owner._create_new(name)

    def test_wrong_thread_cannot_release_owner(self):
        with self.p.Owner.create() as owner:
            errors = []
            def wrong_thread():
                try:
                    owner.close()
                except ValueError as exc:
                    errors.append(str(exc))
            thread = threading.Thread(target=wrong_thread)
            thread.start()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(['OWNER_THREAD_MISMATCH'], errors)
            self.assertTrue(owner.active)

    def test_owner_thread_exit_is_abandoned_while_process_remains_alive(self):
        ready, finish = queue.Queue(), threading.Event()
        def owning_thread():
            owner = self.p.Owner.create()
            ready.put(owner)
            finish.wait(5)
            # Deliberately exit without ReleaseMutex; process and handle survive.
        thread = threading.Thread(target=owning_thread)
        thread.start()
        owner = ready.get(timeout=5)
        observer = self.p.Observer.open(owner.name)
        try:
            self.assertEqual('ALIVE', observer.inspect()['status'])
            finish.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            result = observer.inspect()
            self.assertEqual(('DEAD', 'WAIT_ABANDONED'), (result['status'], result['reason']))
            self.assertTrue(result['released'])
            self.assertEqual('UNOWNED', observer.inspect()['reason'])
        finally:
            finish.set()
            thread.join(5)
            observer.close()
            # Test-only cleanup: the original owner thread has already terminated.
            self.p._api().kernel.CloseHandle(owner.handle)
            self.p._owners.pop(owner.name, None)

    def start_owner(self, end='graceful'):
        script = Path(self.p.__file__).resolve()
        command = [sys.executable, '-X', 'utf8', str(script),
                   'owner', '--control-stdin', '--end', end]
        if end == 'thread-exit':
            command.extend(['--linger-seconds', '0.5'])
        process = subprocess.Popen(command,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding='utf-8',
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(self.clean_child, process)
        lines = queue.Queue()
        reader = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
        reader.start()
        line = lines.get(timeout=10)
        self.assertTrue(line, 'Owner exited before publishing readiness')
        ready = json.loads(line)
        self.assertEqual('READY', ready['event'])
        return process, ready

    @staticmethod
    def clean_child(process):
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream:
                stream.close()

    def finish_owner(self, process, expected):
        process.stdin.write('finish\n')
        process.stdin.flush()
        process.wait(timeout=10)
        self.assertEqual(expected, process.returncode, process.stderr.read())

    def test_real_child_stays_owned_across_repeated_cross_process_observations(self):
        process, ready = self.start_owner()
        for _ in range(3):
            result = self.p.observe(ready['name'])
            self.assertEqual(('ALIVE', 'WAIT_TIMEOUT'), (result['status'], result['reason']))
            self.assertFalse(result['released'])
            self.assertIsNone(process.poll())
        self.finish_owner(process, 0)
        self.assertEqual('OBJECT_MISSING', self.p.observe(ready['name'])['reason'])

    def test_real_child_crash_abandons_retained_object_then_observer_releases(self):
        process, ready = self.start_owner('crash')
        with self.p.Observer.open(ready['name']) as observer:
            self.assertEqual('ALIVE', observer.inspect()['status'])
            self.finish_owner(process, 23)
            result = observer.inspect()
            self.assertEqual(('DEAD', 'WAIT_ABANDONED'), (result['status'], result['reason']))
            self.assertTrue(result['released'])
            self.assertEqual('UNOWNED', observer.inspect()['reason'])
        self.assertEqual('OBJECT_MISSING', self.p.observe(ready['name'])['reason'])

    def test_real_child_graceful_release_is_unowned_with_retained_observer(self):
        process, ready = self.start_owner()
        with self.p.Observer.open(ready['name']) as observer:
            self.finish_owner(process, 0)
            self.assertEqual('UNOWNED', observer.inspect()['reason'])

    def test_thread_exit_cli_keeps_process_alive_until_abandonment_observed(self):
        process, ready = self.start_owner('thread-exit')
        with self.p.Observer.open(ready['name']) as observer:
            self.assertEqual('WAIT_TIMEOUT', observer.inspect()['reason'])
            process.stdin.write('finish\n')
            process.stdin.flush()
            received = queue.Queue()
            threading.Thread(target=lambda: received.put(process.stdout.readline()), daemon=True).start()
            event = json.loads(received.get(timeout=5))
            self.assertEqual('THREAD_EXITED', event['event'])
            self.assertIsNone(process.poll())
            self.assertEqual('WAIT_ABANDONED', observer.inspect()['reason'])
            process.wait(timeout=5)
            self.assertEqual(0, process.returncode, process.stderr.read())
        self.assertEqual('OBJECT_MISSING', self.p.observe(ready['name'])['reason'])

    def test_real_child_crash_without_observer_handle_leaves_missing_object(self):
        process, ready = self.start_owner('crash')
        self.finish_owner(process, 23)
        self.assertEqual('OBJECT_MISSING', self.p.observe(ready['name'])['reason'])

    def test_existing_cross_process_name_is_rejected_without_stealing_ownership(self):
        process, ready = self.start_owner()
        with self.assertRaisesRegex(ValueError, 'NAME_COLLISION'):
            self.p.Owner._create_new(ready['name'])
        self.assertEqual('ALIVE', self.p.observe(ready['name'])['status'])
        self.finish_owner(process, 0)

    def test_cli_bad_namespace_fails_before_observation(self):
        result = subprocess.run([sys.executable, '-X', 'utf8', self.p.__file__,
                                 'observe', '--name', 'Global\\TraoDoi'],
                                capture_output=True, text=True, encoding='utf-8', timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(2, result.returncode)
        self.assertEqual('BLOCKED', json.loads(result.stdout)['event'])

    def test_watch_cli_retains_observer_and_reports_only_native_observations(self):
        process, ready = self.start_owner()
        watched = subprocess.run([sys.executable, '-X', 'utf8', self.p.__file__,
                                  'watch', '--name', ready['name'], '--seconds', '0.1',
                                  '--interval-ms', '10'], capture_output=True, text=True,
                                 encoding='utf-8', timeout=10,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(0, watched.returncode, watched.stderr)
        rows = [json.loads(line) for line in watched.stdout.splitlines()]
        self.assertEqual('OBSERVER_READY', rows[0]['event'])
        self.assertEqual('OBSERVER_CLOSED', rows[-1]['event'])
        observations = [row for row in rows if row['event'] == 'OBSERVATION']
        self.assertGreaterEqual(len(observations), 2)
        self.assertTrue(all(row['reason'] == 'WAIT_TIMEOUT' for row in observations))
        self.finish_owner(process, 0)


if __name__ == '__main__':
    unittest.main()
