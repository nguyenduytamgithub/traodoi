import base64
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_traodoi_license import MemoryAdapter, UUID_A
from test_trial_meter import FakeLifetimes
from traodoi_keys import canonical_payload, LicenseKeyError
from traodoi_license import TRIAL_MS, LicenseStateError

if importlib.util.find_spec('traodoi_runtime'):
    from traodoi_runtime import RuntimeContext
else:
    RuntimeContext = None


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(RuntimeContext, 'runtime licensing integration is missing')
        self.io = MemoryAdapter()
        self.awake = 1000
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes_raw()
        self.runtime = RuntimeContext(self.io, FakeLifetimes(), trusted_public_key=self.public,
                                      awake_clock=lambda: self.awake, now=lambda: self.now,
                                      identity_provider=lambda: {'uuid': UUID_A})

    def signed(self, *, key=None, device=None, expires=None, issued=None):
        state = self.runtime.store.load(create=True).state
        payload = dict(schema=1, product='TraoDoi', key_id='fixture-1',
                       device_id=device or state['identity']['digest'],
                       issued_at=(issued or self.now - timedelta(minutes=1)).isoformat(),
                       expires_at=(expires or self.now + timedelta(days=2)).isoformat())
        plain = canonical_payload(payload)
        signature = (key or self.key).sign(plain)
        return json.dumps({'payload': json.loads(plain), 'signature': base64.b64encode(signature).decode()}).encode()

    def test_constructor_is_inert_and_gate_has_no_gui_lease(self):
        self.assertIsNone(self.io.shared)
        captured = self.runtime.gate(lambda snapshot: (snapshot, self.io.locked))
        self.assertTrue(captured[0].active)
        self.assertTrue(captured[1])
        self.assertRegex(captured[0].entitlement_epoch, r'^[a-f0-9]{64}$')
        self.assertIsNone(self.runtime.meter.lease)

    def test_open_tick_close_share_trial_time_and_status(self):
        self.runtime.open()
        self.awake += 5000
        self.runtime.tick()
        status = self.runtime.status()
        self.assertEqual(5000, status['used_ms'])
        self.assertFalse(status['trial_expired'])
        self.assertIsNone(status['activation_expires'])
        self.assertIsNone(status['error'])
        self.runtime.close()
        self.awake += 90000
        self.assertEqual(5000, self.runtime.status()['used_ms'])

    def expire_trial(self):
        self.runtime.open()
        self.awake += TRIAL_MS
        self.runtime.tick()

    def test_gate_checks_threshold_before_user_callback(self):
        self.runtime.open()
        self.awake += TRIAL_MS
        snapshot = self.runtime.gate(lambda snapshot: snapshot)
        self.assertFalse(snapshot.active)
        self.assertEqual(TRIAL_MS, self.runtime.store.load().state['used_ms'])

    def test_valid_key_activates_expired_trial_without_changing_usage(self):
        self.expire_trial()
        trial_epoch = self.runtime.gate(lambda snapshot: snapshot.entitlement_epoch)
        self.runtime.activate_key(self.signed())
        snapshot = self.runtime.gate(lambda snapshot: snapshot)
        self.assertTrue(snapshot.active)
        self.assertNotEqual(trial_epoch, snapshot.entitlement_epoch)
        status = self.runtime.status()
        self.assertEqual(TRIAL_MS, status['used_ms'])
        self.assertTrue(status['trial_expired'])
        self.assertIsNotNone(status['activation_expires'])
        self.assertTrue(status.get('activation_active'), 'valid paid activation must be explicit in status')

    def test_reimport_same_key_never_adds_duration_or_changes_epoch(self):
        self.expire_trial()
        data = self.signed()
        self.runtime.activate_key(data)
        first = self.runtime.status()['activation_expires']
        epoch = self.runtime.gate(lambda snapshot: snapshot.entitlement_epoch)
        self.now += timedelta(hours=12)
        self.runtime.activate_key(data)
        self.assertEqual(first, self.runtime.status()['activation_expires'])
        self.assertEqual(epoch, self.runtime.gate(lambda snapshot: snapshot.entitlement_epoch))

    def test_key_expiry_becomes_inactive_with_readable_status_and_preserved_key(self):
        self.expire_trial()
        self.runtime.activate_key(self.signed(expires=self.now + timedelta(hours=1)))
        stored = self.runtime.store.load().state['activation']
        self.now += timedelta(hours=1)
        self.assertFalse(self.runtime.gate(lambda snapshot: snapshot.active))
        self.assertIsNotNone(self.runtime.status()['activation_expires'])
        self.assertIs(self.runtime.status().get('activation_active'), False)
        self.assertEqual(stored, self.runtime.store.load().state['activation'])

    def test_wrong_device_signature_future_and_expired_import_do_not_replace_state(self):
        self.expire_trial()
        variants = (self.signed(device='a' * 64), self.signed(key=Ed25519PrivateKey.generate()),
                    self.signed(issued=self.now + timedelta(hours=1)),
                    self.signed(issued=self.now - timedelta(days=2), expires=self.now - timedelta(days=1)))
        for data in variants:
            before = self.io.shared, self.io.mirror
            with self.subTest(data_length=len(data)), self.assertRaises(LicenseKeyError):
                self.runtime.activate_key(data)
            self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_mirror_failure_blocks_gate_before_callback_and_keeps_committed_state(self):
        self.runtime.open()
        self.awake += 1000
        self.io.failure['write_mirror'] = OSError('mirror denied')
        with self.assertRaises(LicenseStateError):
            self.runtime.gate(lambda _: self.fail('unconfirmed checkpoint granted work'))
        self.io.failure.clear()
        self.assertEqual(1000, self.runtime.status()['used_ms'])

    def test_unavailable_state_is_unknown_in_ui_and_never_a_fresh_trial(self):
        self.runtime.open()
        original = self.io.shared
        self.io.failure['read_shared'] = PermissionError('denied')
        status = self.runtime.status()
        self.assertIsNone(status['used_ms'])
        self.assertIsNone(status['device_id'])
        self.assertTrue(status['error'])
        self.assertEqual(original, self.io.shared)

    def test_stored_tampered_key_does_not_grant_trial_fallback(self):
        self.runtime.open()
        data = self.signed()
        self.runtime.activate_key(data)
        envelope = json.loads(data)
        envelope['payload']['expires_at'] = '2099-01-01T00:00:00Z'
        self.runtime.store.update(lambda state: state.update(activation=json.dumps(envelope)))
        with self.assertRaises(LicenseKeyError):
            self.runtime.gate(lambda _: self.fail('tampered key granted access'))
        self.assertTrue(self.runtime.status()['error'])


if __name__ == '__main__':
    unittest.main()
