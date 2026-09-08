"""Offline trial policy with explicitly injected Windows I/O.

Importing or constructing this module never opens a production license store.
Every reconciliation keeps one complete checkpoint: usage, clock anchor and
members must never be assembled from different revisions.
"""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import re
import uuid

PRODUCT = 'TraoDoi'
TRIAL_MS = 172800000
MAX_STATE_BYTES = 1024 * 1024
_HEX32 = re.compile(r'[0-9a-f]{32}\Z')
_HEX64 = re.compile(r'[0-9a-f]{64}\Z')
_FIELDS = frozenset(('schema', 'product', 'ledger_id', 'identity', 'revision',
                     'commit_id', 'used_ms', 'trial_expired', 'last_awake_ms',
                     'members', 'activation'))


class LicenseStateError(RuntimeError):
    """State must be preserved and new licensed work cannot proceed."""
    def __init__(self, code, *, observed_used_ms=None):
        super().__init__(code)
        self.code = code
        self.observed_used_ms = observed_used_ms


@dataclass(frozen=True)
class LedgerResult:
    state: dict | None
    sync_pending: bool = False


def _normalized_uuid(raw):
    if not isinstance(raw, str):
        return None
    try:
        value = uuid.UUID(raw.strip().strip('{}'))
    except (ValueError, AttributeError):
        return None
    if value.int in (0, (1 << 128) - 1):
        return None
    return str(value)


def _observed_value(observations, source):
    if isinstance(observations, dict):
        return observations.get(source)
    # WindowsIOAdapter caches independent observations, not a policy choice.
    field = 'smbios_uuid' if source == 'uuid' else 'machine_guid'
    observation = getattr(observations, field, None)
    if observation is None or getattr(observation, 'error', None) is not None:
        return None
    return getattr(observation, 'value', None)


def _identity(source, normalized):
    digest = hashlib.sha256(
        ('TraoDoi:device:v1:' + source + ':' + normalized).encode('ascii')
    ).hexdigest()
    return {'source': source, 'digest': digest}


def select_identity(observations):
    """Choose a source only for a genuinely new ledger."""
    for source in ('uuid', 'machine_guid'):
        normalized = _normalized_uuid(_observed_value(observations, source))
        if normalized is not None:
            return _identity(source, normalized)
    raise LicenseStateError('identity_unavailable')


def _validate_identity(identity):
    if (not isinstance(identity, dict) or set(identity) != {'source', 'digest'}
            or identity['source'] not in ('uuid', 'machine_guid')
            or not isinstance(identity['digest'], str)
            or not _HEX64.fullmatch(identity['digest'])):
        raise LicenseStateError('invalid_identity')


def verify_identity(registered, observations):
    _validate_identity(registered)
    source = registered['source']
    normalized = _normalized_uuid(_observed_value(observations, source))
    if normalized is None:
        raise LicenseStateError('registered_identity_unavailable')
    if _identity(source, normalized) != registered:
        raise LicenseStateError('registered_identity_changed')
    return deepcopy(registered)


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def validate_state(state):
    if not isinstance(state, dict) or set(state) != _FIELDS:
        raise LicenseStateError('invalid_state_fields')
    if type(state['schema']) is not int or state['schema'] != 1 or state['product'] != PRODUCT:
        raise LicenseStateError('unsupported_state_schema')
    for field in ('ledger_id', 'commit_id'):
        if not isinstance(state[field], str) or not _HEX32.fullmatch(state[field]):
            raise LicenseStateError('invalid_' + field)
    _validate_identity(state['identity'])
    if (not _integer(state['revision'], 1, (1 << 63) - 1)
            or not _integer(state['used_ms'], 0, TRIAL_MS)
            or not _integer(state['last_awake_ms'], 0, (1 << 64) - 1)):
        raise LicenseStateError('invalid_state_counter')
    if (type(state['trial_expired']) is not bool
            or state['trial_expired'] != (state['used_ms'] == TRIAL_MS)):
        raise LicenseStateError('invalid_trial_expiry')
    members = state['members']
    if not isinstance(members, list) or len(members) > 128:
        raise LicenseStateError('invalid_members')
    nonces = set()
    for member in members:
        if (not isinstance(member, dict) or set(member) != {'nonce'}
                or not isinstance(member['nonce'], str)
                or not _HEX32.fullmatch(member['nonce']) or member['nonce'] in nonces):
            raise LicenseStateError('invalid_member')
        nonces.add(member['nonce'])
    # Store the signed public envelope intact. Runtime verifies signature/device
    # and validity dates; an expired key remains readable persisted evidence.
    activation = state['activation']
    if activation is not None and (type(activation) is not str or not activation
                                   or len(activation.encode('utf-8')) > 16384):
        raise LicenseStateError('invalid_activation')
    return state


def _canonical(state):
    return json.dumps(state, sort_keys=True, ensure_ascii=True,
                      separators=(',', ':'), allow_nan=False).encode('ascii')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise LicenseStateError('duplicate_state_field')
        result[key] = value
    return result


def _new_state(identity):
    return dict(schema=1, product=PRODUCT, ledger_id=uuid.uuid4().hex,
                identity=identity, revision=1, commit_id=uuid.uuid4().hex,
                used_ms=0, trial_expired=False, last_awake_ms=0, members=[],
                activation=None)


def reconcile_states(shared, mirror):
    """Select a whole monotonic checkpoint; do not mutate or repair here."""
    if shared is None:
        return deepcopy(mirror)
    if mirror is None:
        return deepcopy(shared)
    maximum = max(shared['used_ms'], mirror['used_ms'])
    for field in ('ledger_id', 'identity', 'schema', 'product'):
        if shared[field] != mirror[field]:
            raise LicenseStateError('conflicting_ledgers', observed_used_ms=maximum)
    if shared['revision'] == mirror['revision']:
        if shared != mirror:
            raise LicenseStateError('conflicting_revision', observed_used_ms=maximum)
        return deepcopy(shared)
    newer, older = sorted((shared, mirror), key=lambda item: item['revision'], reverse=True)
    if newer['used_ms'] < older['used_ms'] or (older['trial_expired'] and not newer['trial_expired']):
        raise LicenseStateError('usage_rollback', observed_used_ms=maximum)
    return deepcopy(newer)


class LedgerStore:
    """Serialize, validate, reconcile and persist a machine-wide trial ledger.

    The adapter owns fixed storage locations and Windows APIs. The optional
    identity provider makes policy tests independent of real machine identity.
    `sync_pending` means the shared checkpoint committed but the current user's
    mirror could not be confirmed. Callers must show that condition accurately.
    """
    def __init__(self, adapter, *, identity_provider=None):
        self.adapter = adapter
        self.identity_provider = identity_provider or adapter.startup_identity

    def _decode(self, blob):
        if blob is None:
            return None
        if type(blob) is not bytes or not blob or len(blob) > MAX_STATE_BYTES:
            raise LicenseStateError('invalid_ciphertext')
        try:
            plain = self.adapter.unprotect(blob)
            if type(plain) is not bytes or len(plain) > MAX_STATE_BYTES:
                raise LicenseStateError('invalid_plaintext')
            state = json.loads(plain.decode('utf-8'), object_pairs_hook=_unique_object)
            return validate_state(state)
        except LicenseStateError:
            raise
        except (ValueError, TypeError, OSError, UnicodeError) as exc:
            raise LicenseStateError('state_unreadable') from exc

    def _confirmed_write(self, writer, reader, blob):
        try:
            writer(blob)
        except Exception as exc:
            try:
                if reader() == blob:
                    return
            except Exception:
                pass
            raise LicenseStateError('state_write_unconfirmed') from exc
        try:
            if reader() != blob:
                raise LicenseStateError('state_write_readback_mismatch')
        except LicenseStateError:
            raise
        except Exception as exc:
            raise LicenseStateError('state_write_readback_unavailable') from exc

    def _persist(self, state, *, write_shared=True, write_mirror=True):
        validate_state(state)
        blob = self.adapter.protect(_canonical(state))
        if write_shared:
            # Never start a per-user history if the authoritative shared write fails.
            self._confirmed_write(self.adapter.write_shared_atomic,
                                  self.adapter.read_shared, blob)
        if write_mirror:
            try:
                self._confirmed_write(self.adapter.write_mirror,
                                      self.adapter.read_mirror, blob)
            except LicenseStateError:
                return LedgerResult(deepcopy(state), sync_pending=True)
        return LedgerResult(deepcopy(state))

    def _load_locked(self, create=False):
        shared = self._decode(self.adapter.read_shared())
        mirror = self._decode(self.adapter.read_mirror())
        state = reconcile_states(shared, mirror)
        if state is None:
            if not create:
                return LedgerResult(None)
            state = _new_state(select_identity(self.identity_provider()))
            return self._persist(state)
        verify_identity(state['identity'], self.identity_provider())
        if shared != state or mirror != state:
            return self._persist(state, write_shared=shared != state,
                                 write_mirror=mirror != state)
        return LedgerResult(deepcopy(state))

    def load(self, *, create=False):
        try:
            with self.adapter.transaction_lock():
                return self._load_locked(create)
        except LicenseStateError:
            raise
        except Exception as exc:
            raise LicenseStateError('storage_unavailable') from exc

    def _update_locked(self, mutator):
        loaded = self._load_locked(create=True)
        previous = loaded.state
        candidate = deepcopy(previous)
        mutator(candidate)
        for field in ('ledger_id', 'identity', 'schema', 'product', 'revision', 'commit_id'):
            if candidate.get(field) != previous[field]:
                raise LicenseStateError('immutable_state_field')
        validate_state(candidate)
        if candidate['used_ms'] < previous['used_ms']:
            raise LicenseStateError('usage_rollback', observed_used_ms=previous['used_ms'])
        if candidate == previous:
            return loaded
        candidate['revision'] += 1
        candidate['commit_id'] = uuid.uuid4().hex
        return self._persist(candidate)

    def update(self, mutator):
        """Reread and recompute under one lock; mutator receives a private copy."""
        try:
            with self.adapter.transaction_lock():
                return self._update_locked(mutator)
        except LicenseStateError:
            raise
        except Exception as exc:
            raise LicenseStateError('storage_unavailable') from exc

    def update_and_call(self, mutator, callback):
        """Confirm settlement, then authorize an append while still serialized.

        Lock order is thread/history lock, then this machine lock. Callback must
        not reacquire the machine lock or enter another thread/history lock.
        A failed callback leaves the confirmed usage checkpoint intact. It does
        not mean a failed history append succeeded, and is propagated unchanged.
        """
        callback_error = None
        try:
            with self.adapter.transaction_lock():
                result = self._update_locked(mutator)
                if result.sync_pending:
                    raise LicenseStateError('mirror_sync_pending',
                                            observed_used_ms=result.state['used_ms'])
                try:
                    return callback(result)
                except BaseException as exc:
                    callback_error = exc
                    raise
        except LicenseStateError:
            raise
        except Exception as exc:
            if exc is callback_error:
                raise
            raise LicenseStateError('storage_unavailable') from exc
