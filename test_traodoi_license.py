"""Policy tests use only memory stores; never instantiate Windows production I/O."""
from contextlib import contextmanager
from copy import deepcopy
import importlib.util
import json
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

if importlib.util.find_spec('traodoi_license'):
    import traodoi_license as license
else:
    license = None

UUID_A = '1c4fbf42-73a9-4f4e-8e91-486384e9bb7c'
UUID_B = 'a592ac46-dc73-4cfc-9780-dba5ec0b19a6'
GUID_A = '6627c4b8-36dd-4d83-919f-94e62d7bf4d9'


class MemoryAdapter:
    def __init__(self):
        self.shared = self.mirror = None
        self.failure = {}
        self.writes = []
        self.lock = threading.RLock()
        self.locked = False
        self.crypto_serial = 0

    @contextmanager
    def transaction_lock(self):
        with self.lock:
            assert not self.locked
            self.locked = True
            try:
                yield
            finally:
                self.locked = False

    def _check(self, operation):
        assert self.locked
        if operation in self.failure:
            raise self.failure[operation]

    def read_shared(self):
        self._check('read_shared')
        return self.shared

    def read_mirror(self):
        self._check('read_mirror')
        return self.mirror

    def protect(self, plain):
        self._check('protect')
        self.crypto_serial += 1
        return b'encrypted:' + str(self.crypto_serial).encode() + b':' + plain

    def unprotect(self, blob):
        self._check('unprotect')
        if not isinstance(blob, bytes) or not blob.startswith(b'encrypted:'):
            raise ValueError('damaged ciphertext')
        return blob.split(b':', 2)[2]

    def write_shared_atomic(self, blob):
        self._check('write_shared_atomic')
        self.shared = blob
        self.writes.append('shared')
        if 'after_shared' in self.failure:
            raise self.failure['after_shared']

    def write_mirror(self, blob, *, flush=False):
        self._check('write_mirror')
        self.mirror = blob
        self.writes.append('mirror')
        if 'after_mirror' in self.failure:
            raise self.failure['after_mirror']


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(license, 'offline trial policy has not been implemented')

    def test_uuid_preferred_normalized_and_hashed_without_raw_identifier(self):
        chosen = license.select_identity({'uuid': ' {' + UUID_A.upper() + '} ', 'machine_guid': GUID_A})
        self.assertEqual('uuid', chosen['source'])
        self.assertRegex(chosen['digest'], r'^[a-f0-9]{64}$')
        self.assertNotIn(UUID_A, str(chosen))
        self.assertEqual(chosen, license.select_identity({'uuid': UUID_A, 'machine_guid': UUID_B}))

    def test_initial_uuid_missing_invalid_or_query_failed_can_choose_guid(self):
        for raw in (None, '', 'Default string', '0' * 32, 'f' * 32, PermissionError('denied')):
            with self.subTest(raw=type(raw).__name__):
                chosen = license.select_identity({'uuid': raw, 'machine_guid': GUID_A})
                self.assertEqual('machine_guid', chosen['source'])

    def test_both_sources_invalid_fail_instead_of_shared_default_id(self):
        for raw in (None, '', 'To be filled by O.E.M.', 'unknown', '0' * 32, 'f' * 32, 123):
            with self.subTest(raw=raw), self.assertRaises(license.LicenseStateError):
                license.select_identity({'uuid': raw, 'machine_guid': raw})

    def test_registered_source_cannot_fallback_after_loss_or_change(self):
        old = license.select_identity({'uuid': UUID_A})
        for raw in (None, PermissionError('denied'), UUID_B):
            with self.subTest(raw=type(raw).__name__), self.assertRaises(license.LicenseStateError):
                license.verify_identity(old, {'uuid': raw, 'machine_guid': GUID_A})

    def test_registered_fallback_does_not_switch_when_uuid_later_appears(self):
        old = license.select_identity({'uuid': None, 'machine_guid': GUID_A})
        self.assertEqual(old, license.verify_identity(old, {'uuid': UUID_A, 'machine_guid': GUID_A}))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(license, 'offline trial policy has not been implemented')
        self.io = MemoryAdapter()
        self.identity = {'uuid': UUID_A, 'machine_guid': GUID_A}
        self.store = license.LedgerStore(self.io, identity_provider=lambda: self.identity)

    def encode(self, state):
        with self.io.transaction_lock():
            return self.io.protect(json.dumps(state).encode())

    def fresh(self):
        result = self.store.load(create=True)
        self.assertFalse(result.sync_pending)
        return result.state

    def advance(self, ms):
        def change(state):
            state['used_ms'] = ms
            state['trial_expired'] = ms == license.TRIAL_MS
        return self.store.update(change).state

    def test_construct_and_noncreating_empty_read_have_no_writes(self):
        self.assertEqual([], self.io.writes)
        self.assertIsNone(self.store.load().state)
        self.assertEqual([], self.io.writes)

    def test_new_ledger_uses_shared_first_and_same_plaintext_mirror(self):
        state = self.fresh()
        self.assertEqual(0, state['used_ms'])
        self.assertEqual('TraoDoi', state['product'])
        self.assertEqual(['shared', 'mirror'], self.io.writes)
        self.assertEqual(state, self.store.load().state)
        self.assertEqual(['shared', 'mirror'], self.io.writes)

    def test_reinstall_and_new_adapter_keep_47_hours_and_expiry(self):
        self.fresh()
        self.advance(47 * 3600000)
        reopened = license.LedgerStore(self.io, identity_provider=lambda: self.identity)
        self.assertEqual(3600000, license.TRIAL_MS - reopened.load().state['used_ms'])
        self.advance(license.TRIAL_MS)
        self.assertTrue(reopened.load().state['trial_expired'])

    def test_missing_either_copy_recovers_same_ledger_without_reset(self):
        for which in ('shared', 'mirror'):
            with self.subTest(which=which):
                self.io = MemoryAdapter()
                self.store = license.LedgerStore(self.io, identity_provider=lambda: self.identity)
                self.fresh()
                expected = self.advance(12345)
                setattr(self.io, which, None)
                self.assertEqual(expected, self.store.load().state)
                self.assertIsNotNone(getattr(self.io, which))

    def test_newer_whole_checkpoint_wins_including_anchor_and_members(self):
        original = self.fresh()
        def change(state):
            state.update(used_ms=7000, last_awake_ms=9000,
                         members=[{'nonce': uuid.uuid4().hex}])
        expected = self.store.update(change).state
        new = self.io.shared
        old = self.encode(original)
        for shared, mirror in ((new, old), (old, new)):
            self.io.shared, self.io.mirror = shared, mirror
            self.assertEqual(expected, self.store.load().state)

    def test_reencryption_at_equal_revision_is_not_conflict(self):
        state = self.fresh()
        self.io.mirror = self.encode(state)
        self.assertNotEqual(self.io.shared, self.io.mirror)
        self.assertEqual(state, self.store.load().state)

    def test_conflicting_copies_preserve_bytes_and_max_usage_diagnostic(self):
        initial = self.fresh()
        current = self.advance(7000)
        variants = []
        conflict = deepcopy(current); conflict['last_awake_ms'] = 500
        variants.append(conflict)
        conflict = deepcopy(current); conflict['ledger_id'] = uuid.uuid4().hex
        variants.append(conflict)
        conflict = deepcopy(initial); conflict.update(revision=current['revision'] + 1, used_ms=1)
        variants.append(conflict)
        for conflict in variants:
            with self.subTest(conflict=conflict):
                self.io.shared, self.io.mirror = self.encode(current), self.encode(conflict)
                before = (self.io.shared, self.io.mirror)
                with self.assertRaises(license.LicenseStateError) as caught:
                    self.store.load(create=True)
                self.assertEqual(7000, caught.exception.observed_used_ms)
                self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_denied_corrupt_wrong_type_and_unknown_schema_never_enroll(self):
        current = self.fresh()
        for which in ('shared', 'mirror'):
            for bad in (b'', b'corrupt', False, [], 0):
                with self.subTest(which=which, bad=bad):
                    self.io.shared = self.io.mirror = self.encode(current)
                    setattr(self.io, which, bad)
                    before = (self.io.shared, self.io.mirror)
                    with self.assertRaises(license.LicenseStateError):
                        self.store.load(create=True)
                    self.assertEqual(before, (self.io.shared, self.io.mirror))
        self.io.shared = self.io.mirror = self.encode(current)
        for operation in ('read_shared', 'read_mirror', 'unprotect'):
            self.io.failure = {operation: PermissionError('denied')}
            with self.subTest(operation=operation), self.assertRaises(license.LicenseStateError):
                self.store.load(create=True)

    def test_malformed_fields_fail_before_mutation(self):
        state = self.fresh()
        for field, value in (('schema', 9), ('schema', True), ('used_ms', False),
                             ('used_ms', -1), ('used_ms', license.TRIAL_MS + 1),
                             ('revision', True), ('members', {}), ('members', [None]),
                             ('last_awake_ms', -1), ('trial_expired', True),
                             ('identity', {}), ('activation', [])):
            with self.subTest(field=field, value=value):
                invalid = deepcopy(state); invalid[field] = value
                self.io.shared = self.encode(invalid)
                self.io.mirror = None
                before = self.io.shared
                with self.assertRaises(license.LicenseStateError):
                    self.store.load(create=True)
                self.assertEqual(before, self.io.shared)

    def test_device_change_or_unavailable_preserves_both_copies(self):
        self.fresh(); self.advance(9000)
        for raw in (UUID_B, None, PermissionError('identity denied')):
            self.identity['uuid'] = raw
            before = (self.io.shared, self.io.mirror)
            with self.subTest(raw=type(raw).__name__), self.assertRaises(license.LicenseStateError):
                self.store.load(create=True)
            self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_usage_and_ledger_identity_cannot_rollback_through_update(self):
        self.fresh(); self.advance(12000)
        for field, value in (('used_ms', 10), ('ledger_id', uuid.uuid4().hex),
                             ('identity', license.select_identity({'uuid': UUID_B})),
                             ('revision', 0), ('commit_id', uuid.uuid4().hex)):
            before = (self.io.shared, self.io.mirror)
            with self.subTest(field=field), self.assertRaises(license.LicenseStateError):
                self.store.update(lambda state: state.update({field: value}))
            self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_expired_trial_cannot_be_unlatched(self):
        self.fresh(); self.advance(license.TRIAL_MS)
        with self.assertRaises(license.LicenseStateError):
            self.store.update(lambda state: state.update(trial_expired=False))

    def test_shared_write_failure_never_writes_mirror_or_returns_committed(self):
        old = self.fresh()
        self.io.writes.clear()
        self.io.failure['write_shared_atomic'] = OSError('disk full')
        with self.assertRaises(license.LicenseStateError):
            self.advance(4000)
        self.assertEqual([], self.io.writes)
        self.io.failure.clear()
        self.assertEqual(old, self.store.load().state)

    def test_lost_shared_write_response_is_resolved_by_exact_readback(self):
        self.fresh()
        self.io.failure['after_shared'] = OSError('response lost')
        result = self.store.update(lambda state: state.update(used_ms=4000))
        self.assertFalse(result.sync_pending)
        self.assertEqual(4000, result.state['used_ms'])

    def test_committed_shared_and_failed_mirror_returns_pending_not_rollback(self):
        self.fresh()
        self.io.failure['write_mirror'] = PermissionError('registry denied')
        result = self.store.update(lambda state: state.update(used_ms=4000))
        self.assertTrue(result.sync_pending)
        self.assertEqual(4000, result.state['used_ms'])
        self.io.failure.clear()
        recovered = self.store.load()
        self.assertFalse(recovered.sync_pending)
        self.assertEqual(result.state, recovered.state)

    def test_lost_mirror_response_is_confirmed_by_readback(self):
        self.fresh()
        self.io.failure['after_mirror'] = OSError('response lost')
        result = self.store.update(lambda state: state.update(used_ms=4000))
        self.assertFalse(result.sync_pending)

    def test_recovery_write_failure_preserves_newer_mirror(self):
        self.fresh(); expected = self.advance(9000)
        self.io.shared = None
        mirror = self.io.mirror
        self.io.failure['write_shared_atomic'] = PermissionError('shared denied')
        with self.assertRaises(license.LicenseStateError):
            self.store.load()
        self.assertEqual(mirror, self.io.mirror)
        self.assertIsNone(self.io.shared)
        self.io.failure.clear()
        self.assertEqual(expected, self.store.load().state)

    def test_update_rereads_durable_state_on_each_retry(self):
        self.fresh()
        other = license.LedgerStore(self.io, identity_provider=lambda: self.identity)
        self.store.update(lambda state: state.update(used_ms=state['used_ms'] + 2000))
        other.update(lambda state: state.update(used_ms=state['used_ms'] + 3000))
        self.assertEqual(5000, self.store.load().state['used_ms'])

    def test_independent_stores_serialize_concurrent_updates(self):
        self.fresh()
        def add_one(_):
            store = license.LedgerStore(self.io, identity_provider=lambda: self.identity)
            store.update(lambda state: state.update(used_ms=state['used_ms'] + 1))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(add_one, range(40)))
        self.assertEqual(40, self.store.load().state['used_ms'])

    def test_uncertain_shared_write_with_unreadable_readback_keeps_mirror(self):
        self.fresh()
        old_mirror = self.io.mirror
        original_write = self.io.write_shared_atomic
        def lose_response(blob):
            original_write(blob)
            self.io.failure['read_shared'] = PermissionError('readback denied')
            raise OSError('write response lost')
        self.io.write_shared_atomic = lose_response
        with self.assertRaises(license.LicenseStateError):
            self.advance(4000)
        self.assertEqual(old_mirror, self.io.mirror)
        self.io.failure.clear()
        self.assertEqual(4000, self.store.load().state['used_ms'])

    def test_duplicate_json_fields_are_not_silently_resolved(self):
        state = self.fresh()
        raw = json.dumps(state).replace('"used_ms": 0', '"used_ms": 3000, "used_ms": 0')
        with self.io.transaction_lock():
            self.io.shared = self.io.protect(raw.encode())
        before = self.io.shared
        with self.assertRaises(license.LicenseStateError):
            self.store.load(create=True)
        self.assertEqual(before, self.io.shared)

    def test_authorized_callback_runs_after_confirmed_checkpoint_under_same_lock(self):
        self.assertTrue(hasattr(self.store, 'update_and_call'), 'post-commit access callback missing')
        self.fresh()
        def receive(result):
            self.assertTrue(self.io.locked)
            self.assertEqual(5000, result.state['used_ms'])
            for blob in (self.io.shared, self.io.mirror):
                self.assertEqual(result.state, json.loads(self.io.unprotect(blob)))
            return 'appended'
        self.assertEqual('appended', self.store.update_and_call(
            lambda state: state.update(used_ms=5000), receive))

    def test_no_callback_when_checkpoint_or_mirror_is_unconfirmed(self):
        self.assertTrue(hasattr(self.store, 'update_and_call'), 'post-commit access callback missing')
        for operation in ('write_shared_atomic', 'write_mirror'):
            with self.subTest(operation=operation):
                self.setUp(); self.fresh()
                self.io.failure[operation] = OSError('write failed')
                with self.assertRaises(license.LicenseStateError):
                    self.store.update_and_call(lambda state: state.update(used_ms=5000),
                                               lambda _: self.fail('unconfirmed access callback'))

    def test_failed_callback_keeps_confirmed_usage(self):
        self.assertTrue(hasattr(self.store, 'update_and_call'), 'post-commit access callback missing')
        self.fresh()
        def fail(_):
            raise OSError('history append failed')
        with self.assertRaises(OSError):
            self.store.update_and_call(lambda state: state.update(used_ms=5000), fail)
        self.assertFalse(self.io.locked)
        self.assertEqual(5000, self.store.load().state['used_ms'])

    def test_access_lock_acquisition_failure_is_typed_and_never_calls_back(self):
        @contextmanager
        def denied():
            raise PermissionError('lock denied')
            yield
        self.io.transaction_lock = denied
        with self.assertRaises(license.LicenseStateError) as caught:
            self.store.update_and_call(lambda _: None, lambda _: self.fail('callback ran'))
        self.assertEqual('storage_unavailable', caught.exception.code)


if __name__ == '__main__':
    unittest.main()
