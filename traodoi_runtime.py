"""Explicit application bootstrap and offline entitlement integration.

No environment variable, HOME override or command-line argument can select an
unlicensed production mode. Tests supply their own RuntimeContext or controller.
"""
from datetime import datetime, timezone
import hashlib
import json
import threading

from traodoi_brand import STATE_UNAVAILABLE_MESSAGE
from traodoi_keys import LicenseKeyError, parse_timestamp, verify_license
from traodoi_license import LedgerStore, LicenseStateError
from traodoi_meter import TrialMeter


class RuntimeContext:
    def __init__(self, adapter, lifetimes, *, trusted_public_key,
                 awake_clock=None, now=None, identity_provider=None):
        if type(trusted_public_key) is not bytes or len(trusted_public_key) != 32:
            raise LicenseStateError('activation_trust_unavailable')
        self.trusted_public_key = trusted_public_key
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.store = LedgerStore(adapter, identity_provider=identity_provider)
        self.meter = TrialMeter(self.store, lifetimes, clock=awake_clock)
        self._controller = None

    @property
    def controller(self):
        if self._controller is None:
            from traodoi_access import AccessController
            self._controller = AccessController(self.gate)
        return self._controller

    def _signed_entitlement(self, state):
        key = state['activation']
        if key is None:
            return None
        data = key.encode('utf-8')
        try:
            issued = parse_timestamp(json.loads(data)['payload']['issued_at'])
        except (ValueError, TypeError, KeyError) as exc:
            raise LicenseKeyError('stored_key_invalid') from exc
        # Obtain signature-verified fixed dates even after expiry, so status can
        # display them. This is NOT an access decision: gate compares both dates
        # against the actual current time below. No unverified field grants work.
        return verify_license(data, trusted_public_key=self.trusted_public_key,
                              device_id=state['identity']['digest'], now=issued)

    def gate(self, callback):
        from traodoi_access import AccessSnapshot
        def settled(result):
            state = result.state
            entitlement = self._signed_entitlement(state)
            now = self.now()
            key_active = (entitlement is not None
                          and entitlement.issued_at <= now < entitlement.expires_at)
            active = not state['trial_expired'] or key_active
            epoch_source = ('key:' + hashlib.sha256(entitlement.canonical_key).hexdigest()
                            if key_active else 'trial')
            epoch = hashlib.sha256((state['ledger_id'] + ':' + epoch_source).encode('ascii')).hexdigest()
            return callback(AccessSnapshot(active, state['ledger_id'], state['revision'], epoch))
        return self.meter.with_checkpoint(settled)

    def open(self):
        return self.meter.open()

    def tick(self):
        return self.meter.tick()

    def close(self):
        return self.meter.close()

    def status(self):
        unknown = dict(device_id=None, used_ms=None, trial_expired=False,
                       activation_expires=None, activation_active=None,
                       error=STATE_UNAVAILABLE_MESSAGE)
        try:
            result = self.meter.tick()
            state = result.state
            entitlement = self._signed_entitlement(state)
            return dict(device_id=state['identity']['digest'], used_ms=state['used_ms'],
                        trial_expired=state['trial_expired'],
                        activation_expires=(entitlement.expires_at.isoformat()
                                            if entitlement is not None else None),
                        activation_active=(entitlement is not None
                                           and entitlement.issued_at <= self.now() < entitlement.expires_at),
                        error=STATE_UNAVAILABLE_MESSAGE if result.sync_pending else None)
        except Exception:
            # This is an informational surface. Action handlers use gate's typed
            # errors; a broken source is never presented as unused trial time.
            return unknown

    def activate_key(self, data):
        state = self.store.load(create=True).state
        entitlement = verify_license(data, trusted_public_key=self.trusted_public_key,
                                     device_id=state['identity']['digest'], now=self.now())
        def activate(current):
            # Recheck in the serialized update; an invalid key must not mutate
            # even the clock anchor or replace an existing signed entitlement.
            verified = verify_license(entitlement.canonical_key,
                                      trusted_public_key=self.trusted_public_key,
                                      device_id=current['identity']['digest'], now=self.now())
            self.meter._advance(current)
            current['activation'] = verified.canonical_key.decode('ascii')
        try:
            result = self.store.update(activate)
        except LicenseStateError as exc:
            if isinstance(exc.__cause__, LicenseKeyError):
                raise exc.__cause__ from exc
            raise
        if result.sync_pending:
            raise LicenseStateError('mirror_sync_pending', observed_used_ms=result.state['used_ms'])
        return result


_runtime = None
_runtime_lock = threading.Lock()


def get_runtime():
    """Lazily build the single production context, never an implicit test store."""
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            from traodoi_windows import production_factory as storage_factory
            from traodoi_lifetime import production_factory as lifetime_factory
            from traodoi_public_key import TRUSTED_PUBLIC_KEY
            _runtime = RuntimeContext(storage_factory(), lifetime_factory(),
                                      trusted_public_key=TRUSTED_PUBLIC_KEY)
        return _runtime
