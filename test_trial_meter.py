import importlib.util
import unittest
import uuid

from test_traodoi_license import MemoryAdapter, UUID_A
from traodoi_license import LedgerStore, LicenseStateError, TRIAL_MS

if importlib.util.find_spec('traodoi_meter'):
    from traodoi_meter import TrialMeter
else:
    TrialMeter = None


class FakeLease:
    def __init__(self, owner):
        self.nonce = uuid.uuid4().hex
        self.owner = owner
        self.active = True
        owner.states[self.nonce] = 'alive'

    def is_owned(self):
        return self.active

    def close(self):
        self.active = False
        self.owner.states[self.nonce] = 'dead'


class FakeLifetimes:
    def __init__(self):
        self.states = {}
        self.observed = []

    def create(self):
        return FakeLease(self)

    def observe(self, nonce):
        self.observed.append(nonce)
        return self.states.get(nonce, 'dead')


class MeterTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(TrialMeter, 'trial union meter has not been implemented')
        self.io = MemoryAdapter()
        self.store = LedgerStore(self.io, identity_provider=lambda: {'uuid': UUID_A})
        self.lives = FakeLifetimes()
        self.now = 1000
        self.a = self.meter()
        self.b = self.meter()

    def meter(self):
        return TrialMeter(self.store, self.lives, clock=lambda: self.now)

    def used(self):
        return self.store.load().state['used_ms']

    def test_open_two_hours_close_ten_open_three_totals_five(self):
        self.a.open()
        self.now += 2 * 3600000
        self.a.close()
        self.now += 10 * 3600000
        self.b.open()
        self.now += 3 * 3600000
        result = self.b.close()
        self.assertEqual(5 * 3600000, result.state['used_ms'])
        self.assertEqual([], result.state['members'])

    def test_overlapping_windows_count_union_once(self):
        self.a.open()
        self.now += 10 * 60000
        self.b.open()
        self.now += 10 * 60000
        self.a.close()
        self.assertEqual(1, len(self.store.load().state['members']))
        self.now += 10 * 60000
        self.b.close()
        self.assertEqual(30 * 60000, self.used())

    def test_two_simultaneous_windows_two_hours_count_two(self):
        self.a.open(); self.b.open()
        self.now += 2 * 3600000
        self.a.tick(); self.b.tick()
        self.a.close(); self.b.close()
        self.assertEqual(2 * 3600000, self.used())

    def test_idle_minimized_and_help_have_no_activity_gate(self):
        self.a.open()
        self.now += 2 * 3600000
        self.a.tick()
        self.assertEqual(2 * 3600000, self.used())
        # Help windows never acquire or close a meter lease.
        self.now += 100
        self.a.tick()
        self.assertEqual(2 * 3600000 + 100, self.used())

    def test_sleep_excluded_by_injected_awake_clock(self):
        self.a.open()
        self.now += 1500
        self.a.tick()
        # Any wall clock sleep duration leaves QueryUnbiasedInterruptTime fixed.
        self.a.tick()
        self.now += 500
        self.a.close()
        self.assertEqual(2000, self.used())

    def test_alive_window_with_no_heartbeat_is_counted(self):
        self.a.open()
        self.now += 100000
        self.b.open()
        self.assertEqual(100000, self.used())

    def test_dead_only_checkpoint_discards_uncommitted_tail_and_closed_gap(self):
        self.a.open()
        self.now += 6000
        self.a.tick()
        self.a.lease.close()  # Simulated process death, no graceful ledger close.
        self.now += 100000
        self.b.open()
        self.assertEqual(6000, self.used())
        self.now += 3000
        self.b.close()
        self.assertEqual(9000, self.used())

    def test_reboot_reanchors_with_lower_or_higher_new_uptime(self):
        for new_uptime in (1, 100000000):
            with self.subTest(new_uptime=new_uptime):
                self.setUp()
                self.a.open(); self.now += 6000; self.a.tick()
                self.a.lease.close()
                self.now = new_uptime
                self.b.open()
                self.assertEqual(6000, self.used())
                self.now += 100
                self.b.close()
                self.assertEqual(6100, self.used())

    def test_access_denied_liveness_does_not_prune_or_mutate(self):
        self.a.open()
        self.lives.states[self.a.lease.nonce] = 'unknown'
        before = self.io.shared, self.io.mirror
        self.now += 1000
        with self.assertRaises(LicenseStateError):
            self.b.open()
        self.assertIsNone(self.b.lease)
        self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_self_lease_is_not_recursively_waited_on(self):
        self.a.open()
        self.now += 1000
        self.a.tick()
        self.assertNotIn(self.a.lease.nonce, self.lives.observed)

    def test_clock_rollback_with_any_live_window_blocks_without_write(self):
        self.a.open()
        before = self.io.shared, self.io.mirror
        self.now -= 1
        with self.assertRaises(LicenseStateError):
            self.a.tick()
        self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_at_threshold_latches_and_never_overflows(self):
        self.a.open()
        self.now += TRIAL_MS - 1
        self.assertFalse(self.a.tick().state['trial_expired'])
        self.now += 1
        self.assertTrue(self.a.tick().state['trial_expired'])
        self.now += 99999
        self.assertEqual(TRIAL_MS, self.a.close().state['used_ms'])

    def test_cli_checkpoint_does_not_create_a_gui_participant(self):
        self.a.tick()
        self.now += 10000
        self.a.tick()
        self.assertEqual(0, self.used())
        self.assertEqual([], self.store.load().state['members'])
        self.assertIsNone(self.a.lease)

    def test_cli_check_bills_existing_gui_once(self):
        self.a.open()
        self.now += 2000
        self.b.tick()
        self.a.tick()
        self.assertEqual(2000, self.used())
        self.assertEqual(1, len(self.store.load().state['members']))

    def test_final_close_persists_while_lifetime_is_still_held(self):
        self.a.open()
        lease = self.a.lease
        original_write = self.io.write_shared_atomic
        def assert_held(blob):
            self.assertTrue(lease.is_owned())
            original_write(blob)
        self.io.write_shared_atomic = assert_held
        self.now += 2000
        self.a.close()
        self.assertFalse(lease.is_owned())

    def test_failed_close_releases_owned_lease_and_preserves_checkpoint(self):
        self.a.open(); self.now += 1000; self.a.tick()
        lease = self.a.lease
        before = self.io.shared, self.io.mirror
        self.io.failure['write_shared_atomic'] = OSError('disk full')
        self.now += 1000
        with self.assertRaises(LicenseStateError):
            self.a.close()
        self.assertFalse(lease.is_owned())
        self.assertIsNone(self.a.lease)
        self.assertEqual(before, (self.io.shared, self.io.mirror))

    def test_partial_open_commit_retains_live_lease_for_recovery(self):
        self.store.load(create=True)
        self.io.failure['write_mirror'] = PermissionError('registry denied')
        result = self.a.open()
        self.assertTrue(result.sync_pending)
        self.assertTrue(self.a.lease.is_owned())
        self.io.failure.clear()
        self.now += 1000
        self.assertEqual(1000, self.a.close().state['used_ms'])

    def test_second_open_is_rejected_without_extra_participant(self):
        self.a.open()
        with self.assertRaises(LicenseStateError):
            self.a.open()
        self.assertEqual(1, len(self.store.load().state['members']))

    def test_access_callback_observes_settled_expiry_under_machine_lock(self):
        self.assertTrue(hasattr(self.a, 'with_checkpoint'), 'serialized access gate missing')
        self.a.open()
        self.now += TRIAL_MS
        def inspect(result):
            self.assertTrue(self.io.locked)
            self.assertTrue(result.state['trial_expired'])
            return result.state['used_ms']
        self.assertEqual(TRIAL_MS, self.a.with_checkpoint(inspect))


if __name__ == '__main__':
    unittest.main()
