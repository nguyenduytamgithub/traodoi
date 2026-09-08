"""Lifetime tests use injected backends or fresh acceptance mutex namespaces only."""
import ctypes
import importlib
import importlib.util
import os
import queue
import subprocess
import sys
import threading
import unittest
from unittest import mock
import uuid


class FakeBackend:
    def __init__(self):
        self.calls = []
        self.wait = 258
        self.release_ok = self.close_ok = True
        self.open_error = None

    def create(self, name):
        self.calls.append(('create', name))
        return 100

    def open(self, name):
        self.calls.append(('open', name))
        if self.open_error:
            error = OSError('fixture open error')
            error.winerror = self.open_error
            raise error
        return 200

    def wait_zero(self, handle):
        self.calls.append(('wait', handle))
        return self.wait

    def release(self, handle):
        self.calls.append(('release', handle))
        return self.release_ok

    def close(self, handle):
        self.calls.append(('close', handle))
        return self.close_ok


class LifetimeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_lifetime'), 'C2 lifetime module is missing')
        self.module = importlib.import_module('traodoi_lifetime')
        self.backend = FakeBackend()
        self.fixture = uuid.uuid4().hex
        self.lifetimes = self.module.fixture_factory(self.fixture, backend=self.backend)

    def test_fixture_construction_and_invalid_identifiers_never_open_native_api(self):
        with mock.patch.object(self.module, '_api') as api:
            self.module.fixture_factory(uuid.uuid4().hex)
            api.assert_not_called()
        self.assertEqual([], self.backend.calls)
        for fixture in ('x', 'A'*32, '', None):
            with self.subTest(fixture=fixture), self.assertRaises(ValueError):
                self.module.fixture_factory(fixture, backend=self.backend)
        for nonce in ('x', 'A'*32, None, 123):
            self.assertEqual('unknown', self.lifetimes.observe(nonce))
        self.assertEqual([], self.backend.calls)

    def test_create_owns_actual_thread_and_local_observe_never_recursively_waits(self):
        lease = self.lifetimes.create()
        self.addCleanup(lease.close)
        self.assertRegex(lease.nonce, r'^[0-9a-f]{32}$')
        self.assertTrue(lease.is_owned())
        self.assertEqual('alive', self.lifetimes.observe(lease.nonce))
        self.assertEqual([('create', 'Global\\TraoDoi-Acceptance-Usage-' + self.fixture + '-' + lease.nonce)],
                         self.backend.calls)

    def test_wrong_thread_cannot_claim_or_release_live_ownership(self):
        lease = self.lifetimes.create()
        self.addCleanup(lease.close)
        results = []
        def other():
            results.append(lease.is_owned())
            results.append(self.lifetimes.observe(lease.nonce))
            try:
                lease.close()
            except self.module.LifetimeError:
                results.append('rejected')
        thread = threading.Thread(target=other); thread.start(); thread.join()
        self.assertEqual([False, 'alive', 'rejected'], results)
        self.assertTrue(lease.is_owned())
        self.assertEqual(['create'], [call[0] for call in self.backend.calls])

    def test_same_numeric_thread_id_is_not_same_owner_object(self):
        lease = self.lifetimes.create()
        self.addCleanup(lease.close)
        imposter = mock.Mock(ident=threading.get_ident(), native_id=threading.get_native_id())
        imposter.is_alive.return_value = True
        with mock.patch.object(threading, 'current_thread', return_value=imposter):
            self.assertFalse(lease.is_owned())
            with self.assertRaises(self.module.LifetimeError):
                lease.close()
        self.assertTrue(lease.is_owned())

    def test_close_is_idempotent_retired_nonce_never_appears_alive(self):
        lease = self.lifetimes.create()
        lease.close(); lease.close()
        self.assertFalse(lease.is_owned())
        self.backend.wait = 258
        self.assertEqual('dead', self.lifetimes.observe(lease.nonce))
        self.assertEqual(['create', 'release', 'close'], [call[0] for call in self.backend.calls])

    def test_lease_nonce_cannot_change_after_registration(self):
        lease = self.lifetimes.create()
        self.addCleanup(lease.close)
        original = lease.nonce
        with self.assertRaises(AttributeError):
            lease.nonce = uuid.uuid4().hex
        self.assertEqual(original, lease.nonce)
        self.assertEqual('alive', self.lifetimes.observe(original))

    def test_alien_dummy_thread_cannot_publish_reusable_thread_identity(self):
        # Do not initialize/register a dummy as the real main thread.
        dummy = object.__new__(threading._DummyThread)
        with mock.patch.object(threading, 'current_thread', return_value=dummy):
            with self.assertRaises(self.module.LifetimeError):
                self.lifetimes.create()
        self.assertEqual([], self.backend.calls)

    def test_dead_owner_thread_cleans_handle_without_releasing_as_wrong_thread(self):
        leases = []
        thread = threading.Thread(target=lambda: leases.append(self.lifetimes.create()))
        thread.start(); thread.join()
        lease = leases[0]
        self.assertFalse(lease.is_owned())
        self.assertEqual('dead', self.lifetimes.observe(lease.nonce))
        self.assertEqual(['create', 'close'], [call[0] for call in self.backend.calls])
        lease.close()

    def test_nonlocal_wait_timeout_alive_and_acquired_mutexes_released_dead(self):
        for wait, result in ((258, 'alive'), (0, 'dead'), (128, 'dead')):
            with self.subTest(wait=wait):
                self.backend.calls.clear(); self.backend.wait = wait
                self.assertEqual(result, self.lifetimes.observe(uuid.uuid4().hex))
                operations = [call[0] for call in self.backend.calls]
                self.assertEqual(['open', 'wait', 'close'] if wait == 258
                                 else ['open', 'wait', 'release', 'close'], operations)

    def test_open_missing_only_is_dead_and_never_recreated(self):
        for error, result in ((2, 'dead'), (5, 'unknown'), (6, 'unknown'), (87, 'unknown')):
            self.backend.open_error = error; self.backend.calls.clear()
            with self.subTest(error=error):
                self.assertEqual(result, self.lifetimes.observe(uuid.uuid4().hex))
                self.assertEqual(['open'], [call[0] for call in self.backend.calls])

    def test_failed_or_unexpected_wait_is_unknown_and_handle_closed(self):
        for wait in (0xffffffff, 1, 259):
            self.backend.wait = wait; self.backend.calls.clear()
            self.assertEqual('unknown', self.lifetimes.observe(uuid.uuid4().hex))
            self.assertEqual(['open', 'wait', 'close'], [call[0] for call in self.backend.calls])

    def test_observer_release_failure_stays_unknown_cannot_masquerade_as_owner(self):
        nonce = uuid.uuid4().hex
        self.backend.wait = 128; self.backend.release_ok = False
        self.assertEqual('unknown', self.lifetimes.observe(nonce))
        self.assertEqual('close', self.backend.calls[-1][0])
        self.backend.release_ok = True; self.backend.wait = 258; self.backend.calls.clear()
        self.assertEqual('unknown', self.lifetimes.observe(nonce))
        self.assertEqual([], self.backend.calls)

    def test_observer_close_failure_never_returns_alive(self):
        self.backend.close_ok = False
        nonce = uuid.uuid4().hex
        self.assertEqual('unknown', self.lifetimes.observe(nonce))
        self.backend.close_ok = True
        self.assertEqual('unknown', self.lifetimes.observe(nonce))

    def test_lease_release_error_is_unknown_and_successful_retry_restores_cleanup(self):
        lease = self.lifetimes.create()
        self.backend.release_ok = False
        with self.assertRaises(self.module.LifetimeError):
            lease.close()
        self.assertFalse(lease.is_owned())
        self.assertEqual('unknown', self.lifetimes.observe(lease.nonce))
        self.backend.release_ok = True
        lease.close()
        self.assertEqual('dead', self.lifetimes.observe(lease.nonce))

    def test_lease_close_retry_does_not_release_twice(self):
        lease = self.lifetimes.create()
        self.backend.close_ok = False
        with self.assertRaises(self.module.LifetimeError):
            lease.close()
        self.assertFalse(lease.is_owned())
        self.assertEqual('unknown', self.lifetimes.observe(lease.nonce))
        self.backend.close_ok = True
        lease.close()
        self.assertEqual(1, sum(call[0] == 'release' for call in self.backend.calls))
        self.assertEqual('dead', self.lifetimes.observe(lease.nonce))

    def test_nonce_generation_collision_cannot_recreate_or_adopt(self):
        nonce = uuid.uuid4()
        with mock.patch.object(uuid, 'uuid4', return_value=nonce):
            lease = self.lifetimes.create()
            self.addCleanup(lease.close)
            with self.assertRaises(self.module.LifetimeError):
                self.lifetimes.create()
        self.assertEqual(1, sum(call[0] == 'create' for call in self.backend.calls))
        self.assertTrue(lease.is_owned())

    def test_native_creation_failure_does_not_publish_a_lease(self):
        with mock.patch.object(self.backend, 'create', side_effect=PermissionError('fixture')):
            with self.assertRaises(self.module.LifetimeError):
                self.lifetimes.create()

    def test_observer_native_exception_closes_handle_and_blocks(self):
        with mock.patch.object(self.backend, 'wait_zero', side_effect=OSError('fixture')):
            self.assertEqual('unknown', self.lifetimes.observe(uuid.uuid4().hex))
        self.assertEqual('close', self.backend.calls[-1][0])


@unittest.skipUnless(os.name == 'nt', 'Native tests require Windows')
class NativeLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_lifetime'), 'C2 lifetime module is missing')
        self.module = importlib.import_module('traodoi_lifetime')
        self.fixture = uuid.uuid4().hex
        self.backend = self.module.NativeMutexBackend()
        self.lifetimes = self.module.fixture_factory(self.fixture, backend=self.backend)

    def test_native_own_thread_and_graceful_close(self):
        lease = self.lifetimes.create()
        self.assertTrue(lease.is_owned())
        self.assertEqual('alive', self.lifetimes.observe(lease.nonce))
        lease.close()
        self.assertFalse(lease.is_owned())
        with self.assertRaises(OSError) as caught:
            self.backend.open(self.lifetimes._name(lease.nonce))
        self.assertEqual(2, caught.exception.winerror)

    def test_native_existing_name_is_rejected_without_adopting_or_releasing_owner(self):
        lease = self.lifetimes.create()
        try:
            with self.assertRaises(self.module.LifetimeError):
                self.backend.create(self.lifetimes._name(lease.nonce))
            self.assertTrue(lease.is_owned())
        finally:
            lease.close()
        with self.assertRaises(OSError) as caught:
            self.backend.open(self.lifetimes._name(lease.nonce))
        self.assertEqual(2, caught.exception.winerror)

    def test_native_thread_exit_abandons_before_process_exit_and_cleanup_is_safe(self):
        leases = []
        held, finish = threading.Event(), threading.Event()
        def participant():
            leases.append(self.lifetimes.create())
            held.set(); finish.wait(5)
        thread = threading.Thread(target=participant); thread.start()
        self.assertTrue(held.wait(5))
        lease = leases[0]
        handle = self.backend.open(self.lifetimes._name(lease.nonce))
        try:
            self.assertEqual(258, self.backend.wait_zero(handle))
            finish.set(); thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(128, self.backend.wait_zero(handle))
            self.assertTrue(self.backend.release(handle))
            self.assertFalse(lease.is_owned())
            self.assertEqual('dead', self.lifetimes.observe(lease.nonce))
        finally:
            finish.set(); thread.join(5)
            self.backend.close(handle)
            lease.close()

    def test_genuine_child_owned_then_crash_retained_object_abandoned_then_missing(self):
        source = ('import os,sys; from traodoi_lifetime import fixture_factory; '
                  'lease=fixture_factory(sys.argv[1]).create(); '
                  'print(lease.nonce,flush=True); sys.stdin.readline(); os._exit(23)')
        process = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', source, self.fixture],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', creationflags=subprocess.CREATE_NO_WINDOW)
        handle = None
        try:
            output = queue.Queue()
            threading.Thread(target=lambda: output.put(process.stdout.readline()), daemon=True).start()
            nonce = output.get(timeout=5).strip()
            self.assertRegex(nonce, r'^[0-9a-f]{32}$')
            self.assertEqual('alive', self.lifetimes.observe(nonce))
            handle = self.backend.open(self.lifetimes._name(nonce))
            process.stdin.write('finish\n'); process.stdin.flush(); process.wait(5)
            self.assertEqual(23, process.returncode)
            with mock.patch.object(self.backend, 'wait_zero', wraps=self.backend.wait_zero) as wait:
                self.assertEqual('dead', self.lifetimes.observe(nonce))
                wait.assert_called_once()
            self.assertEqual(0, self.backend.wait_zero(handle))
            self.assertTrue(self.backend.release(handle))
            self.backend.close(handle); handle = None
            self.assertEqual('dead', self.lifetimes.observe(nonce))
        finally:
            if process.poll() is None:
                process.kill(); process.wait(5)
            if handle is not None:
                self.backend.close(handle)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()


if __name__ == '__main__':
    unittest.main()
