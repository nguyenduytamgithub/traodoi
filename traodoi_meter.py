"""GUI-open awake-time union; the clock and OS lifetime proofs are injected."""
from traodoi_license import LicenseStateError, TRIAL_MS


class TrialMeter:
    """One optional GUI lease and a shared, transactionally advanced anchor.

    CLI checks may tick existing GUI participants but never acquire a lease.
    Lifetime observations must be OS evidence: 'alive', 'dead', or 'unknown'.
    The caller schedules ticks; this class creates no thread, service or timer.
    """
    def __init__(self, store, lifetimes, *, clock=None):
        self.store = store
        self.lifetimes = lifetimes
        self.clock = clock or store.adapter.awake_ms
        self.lease = None

    def _advance(self, state, *, adding=None, removing=None):
        # Capture the clock before observing owners, while the store lock is held.
        now = self.clock()
        if type(now) is not int or not 0 <= now < (1 << 64):
            raise LicenseStateError('invalid_awake_clock')
        alive = []
        for member in state['members']:
            nonce = member['nonce']
            if self.lease is not None and nonce == self.lease.nonce and self.lease.is_owned():
                # Waiting on our own Windows mutex is recursive, not a liveness test.
                status = 'alive'
            else:
                status = self.lifetimes.observe(nonce)
            if status == 'alive':
                alive.append(member)
            elif status != 'dead':
                raise LicenseStateError('session_liveness_unknown')
        if alive:
            if now < state['last_awake_ms']:
                raise LicenseStateError('awake_clock_rollback')
            state['used_ms'] = min(TRIAL_MS, state['used_ms'] + now - state['last_awake_ms'])
        # All original OS leases dead proves no old open interval survives this
        # transaction. Discard its uncheckpointed tail, even across a new boot
        # whose uptime happens to be greater than the previous uptime.
        state['last_awake_ms'] = now
        state['trial_expired'] = state['used_ms'] == TRIAL_MS
        state['members'] = [member for member in alive if member['nonce'] != removing]
        if adding is not None:
            if any(member['nonce'] == adding for member in state['members']):
                raise LicenseStateError('duplicate_session_lease')
            state['members'].append({'nonce': adding})

    def open(self):
        if self.lease is not None:
            raise LicenseStateError('session_already_open')
        self.lease = self.lifetimes.create()
        try:
            if not self.lease.is_owned():
                raise LicenseStateError('session_lease_not_owned')
            return self.store.update(lambda state: self._advance(state, adding=self.lease.nonce))
        except BaseException:
            lease, self.lease = self.lease, None
            lease.close()
            raise

    def tick(self):
        return self.store.update(self._advance)

    def with_checkpoint(self, callback):
        """Run an access decision after settlement, before another meter tick."""
        return self.store.update_and_call(self._advance, callback)

    def close(self):
        if self.lease is None:
            return self.store.load()
        lease = self.lease
        try:
            return self.store.update(lambda state: self._advance(state, removing=lease.nonce))
        finally:
            self.lease = None
            lease.close()
