"""Exact expiry-drain evidence, independent of OS storage and command rendering.

Callers hold the history lock before entering the injected machine access gate.
The gate must confirm current settlement and hold the machine lock while grants
or new-work events are appended. A returned grant is only a proposal until its
event append succeeds. Output follows that append; consumption is the existing
message/ACK/report append carrying ``license_grant_id``, never a second file.

These helpers do not override protocol eligibility, decision cursor freshness,
once-per-report-status rules, or current counterpart-review eligibility.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
import re
import uuid


class AccessDenied(RuntimeError):
    """No current entitlement or exact remaining retained grant."""


class AccessEvidenceError(AccessDenied):
    """Persisted access evidence is malformed or no longer matches its history."""


def _hex(value, length):
    return type(value) is str and re.fullmatch(r'[0-9a-f]{' + str(length) + r'}', value) is not None


def _index(value):
    return type(value) is int and 1 <= value < (1 << 63)


def _canonical(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=True,
                          separators=(',', ':'), allow_nan=False).encode('ascii')
    except (TypeError, ValueError, UnicodeError) as error:
        raise AccessEvidenceError('Invalid history evidence') from error


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


@dataclass(frozen=True)
class AccessSnapshot:
    active: bool
    ledger_id: str
    revision: int
    entitlement_epoch: str

    def __post_init__(self):
        if (type(self.active) is not bool or not _hex(self.ledger_id, 32)
                or not _index(self.revision) or not _hex(self.entitlement_epoch, 64)):
            raise AccessEvidenceError('Invalid settled access snapshot')

    def stamp(self):
        return {key: value for key, value in asdict(self).items() if key != 'active'}


@dataclass(frozen=True)
class ThreadScope:
    home: str
    project: str
    thread: str
    history_id: str

    def __post_init__(self):
        if (any(type(value) is not str or not value or '\x00' in value for value in (self.home, self.project))
                or type(self.thread) is not str
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', self.thread)
                or not _hex(self.history_id, 64)):
            raise AccessEvidenceError('Invalid history scope')


_GRANT_FIELDS = frozenset(('kind', 'schema', 'grant_id', 'grant_type', 'scope',
                           'agent', 'source_index', 'source_hash', 'snapshot',
                           'obligation_id', 'prefix_hash', 'access'))
_PREFIX_START = hashlib.sha256(b'TraoDoi:access-history:v1').hexdigest()


def _history(events):
    if type(events) is not list or any(type(event) is not dict for event in events):
        raise AccessEvidenceError('History must be an event list')
    for event in events:
        if ('license_drain' in event and type(event['license_drain']) is not bool
                or 'license_grant_id' in event and not _hex(event['license_grant_id'], 32)):
            raise AccessEvidenceError('Malformed license receipt')
    return events


def _prefix(events):
    value = _PREFIX_START
    for event in _history(events):
        value = hashlib.sha256(bytes.fromhex(value) + _canonical(event)).hexdigest()
    return value


def _messages(events):
    return [event for event in events if event.get('kind') in ('message', 'decision')]


def _source_hash(event):
    return _digest({key: value for key, value in event.items() if key != 'license_assignment'})


def _obligation(grant):
    return _digest({key: grant[key] for key in ('scope', 'grant_type', 'agent', 'source_index', 'source_hash')})


def _source(events, source_index):
    messages = _messages(events)
    if not _index(source_index) or source_index > len(messages):
        raise AccessEvidenceError('Source index does not identify a history message')
    return messages[source_index - 1]


def _check_source(event, kind, agent):
    if kind == 'reply':
        if (agent not in ('claude', 'codex') or event.get('kind') != 'message'
                or event.get('from') not in ('user', 'claude', 'codex') or event.get('from') == agent):
            raise AccessEvidenceError('Reply grant requires an external source message')
        if event.get('license_drain') is True:
            raise AccessDenied('A late drain cannot create a new reply obligation')
    elif kind == 'assignment':
        if (event.get('kind') != 'decision' or event.get('from') != 'user'
                or agent not in ('claude', 'codex', 'both') or event.get('assignee') != agent):
            raise AccessEvidenceError('Assignment requires the exact assigned owner decision')
    else:
        raise AccessEvidenceError('Unknown grant type')


def _consumed(events, grant, grants=()):
    related = {item['grant_id'] for item in grants if item['obligation_id'] == grant['obligation_id']}
    related.add(grant['grant_id'])
    for event in events:
        if event.get('kind') not in ('message', 'reply_ack') or event.get('from') != grant['agent']:
            continue
        through = event.get('reply_through')
        if event.get('license_grant_id') in related or (type(through) is int and through >= grant['source_index']):
            return True
    return False


def _make(events, scope, kind, agent, source_index, snapshot, access, grant_id, *, prefix=None):
    _history(events)
    if type(scope) is not ThreadScope or type(access) is not AccessSnapshot or not _hex(grant_id, 32):
        raise AccessEvidenceError('Invalid grant construction inputs')
    if not access.active:
        raise AccessDenied('New licensed work is unavailable')
    source = _source(events, source_index)
    _check_source(source, kind, agent)
    if not _index(snapshot) or not source_index <= snapshot <= len(_messages(events)):
        raise AccessEvidenceError('Frozen snapshot does not cover the source')
    grant = dict(kind='license_grant', schema=1, grant_id=grant_id, grant_type=kind,
                 scope=asdict(scope), agent=agent, source_index=source_index,
                 source_hash=_source_hash(source), snapshot=snapshot,
                 prefix_hash=_prefix(events) if prefix is None else prefix, access=access.stamp())
    grant['obligation_id'] = _obligation(grant)
    if kind == 'reply' and _consumed(events, grant):
        raise AccessDenied('Source obligation has already been consumed')
    return grant


def reply_grant(events, scope, agent, source_index, snapshot, access, grant_id):
    return _make(events, scope, 'reply', agent, source_index, snapshot, access, grant_id)


def assignment_grant(events, scope, source_index, access, grant_id):
    decision = _source(_history(events), source_index)
    return _make(events, scope, 'assignment', decision.get('assignee'), source_index, source_index, access, grant_id)


def assigned_decision(events, scope, decision, access, grant_id):
    """Build one decision event containing its proof, for one atomic append."""
    if type(decision) is not dict or 'license_assignment' in decision:
        raise AccessEvidenceError('Expected an unstamped owner decision')
    original = deepcopy(decision)
    virtual = _history(events) + [original]
    source_index = len(_messages(virtual))
    proof = _make(virtual, scope, 'assignment', decision.get('assignee'), source_index,
                  source_index, access, grant_id, prefix=_prefix(events))
    return original | {'license_assignment': proof}


def _validated_grants(events, scope):
    _history(events)
    grants, prefix, identifiers = [], _PREFIX_START, set()
    for position, event in enumerate(events):
        inline = event.get('kind') == 'decision' and 'license_assignment' in event
        grant = event['license_assignment'] if inline else event if event.get('kind') == 'license_grant' else None
        if grant is not None:
            if (type(grant) is not dict or set(grant) != _GRANT_FIELDS
                    or grant['kind'] != 'license_grant' or type(grant['schema']) is not int or grant['schema'] != 1
                    or not _hex(grant['grant_id'], 32) or not _hex(grant['source_hash'], 64)
                    or not _hex(grant['prefix_hash'], 64) or not _hex(grant['obligation_id'], 64)
                    or type(grant['scope']) is not dict or type(grant['access']) is not dict):
                raise AccessEvidenceError('Malformed license grant')
            try:
                stored_scope = ThreadScope(**grant['scope'])
                AccessSnapshot(active=True, **grant['access'])
            except (TypeError, AccessEvidenceError) as error:
                raise AccessEvidenceError('Malformed grant scope/access stamp') from error
            if grant['grant_id'] in identifiers:
                raise AccessEvidenceError('Duplicate grant id')
            identifiers.add(grant['grant_id'])
            if stored_scope == scope:
                available = events[:position + 1] if inline else events[:position]
                source = _source(available, grant['source_index'])
                _check_source(source, grant['grant_type'], grant['agent'])
                if (grant['prefix_hash'] != prefix or grant['source_hash'] != _source_hash(source)
                        or grant['obligation_id'] != _obligation(grant) or not _index(grant['snapshot'])
                        or not grant['source_index'] <= grant['snapshot'] <= len(_messages(available))
                        or (grant['grant_type'] == 'assignment' and grant['snapshot'] != grant['source_index'])
                        or (inline and (grant['grant_type'] != 'assignment' or source is not event))):
                    raise AccessEvidenceError('License grant no longer matches its source history')
                grants.append(grant)
        prefix = hashlib.sha256(bytes.fromhex(prefix) + _canonical(event)).hexdigest()
    return grants


def find_reply_grant(events, scope, agent, snapshot):
    grants = _validated_grants(events, scope)
    return next((deepcopy(grant) for grant in grants
                 if grant['grant_type'] == 'reply' and grant['agent'] == agent
                 and type(snapshot) is int and grant['snapshot'] == snapshot
                 and not _consumed(events, grant, grants)), None)


def find_assignment_grant(events, scope, agent, source_index):
    return next((deepcopy(grant) for grant in _validated_grants(events, scope)
                 if grant['grant_type'] == 'assignment' and grant['agent'] in (agent, 'both')
                 and agent in ('claude', 'codex') and type(source_index) is int
                 and grant['source_index'] == source_index), None)


def receipt_fields(grant, *, drained):
    if type(grant) is not dict or not _hex(grant.get('grant_id'), 32) or type(drained) is not bool:
        raise AccessEvidenceError('Invalid grant receipt')
    return {'license_grant_id': grant['grant_id'], 'license_drain': drained}


class _GateClosed(AccessDenied):
    def __init__(self, message, *, unavailable=False):
        self.unavailable = unavailable
        super().__init__(message)


class AccessController:
    """Injected confirmed-checkpoint gate plus exact retained evidence.

    The caller serializes each operation with its history lock. ``gate`` calls
    its callback at most once under the machine lock, after confirmed settlement.
    Storage failure can drain existing proof but never mint proof. Exceptions
    from an append callback propagate unchanged and are never retried here.
    """
    def __init__(self, gate):
        if not callable(gate):
            raise TypeError('A confirmed-checkpoint access gate is required')
        self.gate = gate

    def _active(self, operation):
        called = False

        def checked(snapshot):
            nonlocal called
            if called:
                raise AccessEvidenceError('Access callback was invoked twice')
            if type(snapshot) is not AccessSnapshot:
                raise _GateClosed('Access checkpoint is invalid', unavailable=True)
            if not snapshot.active:
                raise _GateClosed('New licensed work is unavailable')
            called = True
            return operation(snapshot)

        try:
            result = self.gate(checked)
            if not called:
                raise _GateClosed('Access gate did not confirm a checkpoint', unavailable=True)
            return result
        except Exception as error:
            if called:
                raise
            if isinstance(error, _GateClosed):
                raise
            raise _GateClosed('New licensed work is unavailable', unavailable=True) from error

    def new_work(self, operation):
        return self._active(operation)

    @staticmethod
    def _remaining_replies(events, scope, agent, source_index):
        grants = _validated_grants(events, scope)
        return [grant for grant in grants if grant['grant_type'] == 'reply'
                and grant['agent'] == agent and grant['source_index'] == source_index
                and not _consumed(events, grant, grants)]

    def reply_offer(self, events, scope, agent, source_index, snapshot, append, *, allow_issue=True):
        remaining = self._remaining_replies(events, scope, agent, source_index)
        exact = next((grant for grant in remaining if grant['snapshot'] == snapshot), None)
        if exact is not None:
            return deepcopy(exact)
        if allow_issue:
            def issue(access):
                grant = reply_grant(events, scope, agent, source_index, snapshot, access, uuid.uuid4().hex)
                append(grant)
                return grant
            try:
                return self._active(issue)
            except _GateClosed:
                pass
        return deepcopy(max(remaining, key=lambda item: item['snapshot'])) if remaining else None

    def assignment_offer(self, events, scope, agent, source_index, append, *, allow_issue=True):
        existing = find_assignment_grant(events, scope, agent, source_index)
        if existing is not None or not allow_issue:
            return existing

        def issue(access):
            decision = _source(events, source_index)
            if decision.get('assignee') not in (agent, 'both'):
                raise AccessEvidenceError('Assignment is not for this agent')
            proof = assignment_grant(events, scope, source_index, access, uuid.uuid4().hex)
            append(proof)
            return proof
        try:
            return self._active(issue)
        except _GateClosed:
            return None

    def new_decision(self, events, scope, decision, append):
        def save(access):
            if decision.get('from') == 'user' and decision.get('assignee') in ('claude', 'codex', 'both'):
                record = assigned_decision(events, scope, decision, access, uuid.uuid4().hex)
            else:
                record = deepcopy(decision)
            append(record)
            return record
        return self._active(save)

    def record_reply(self, events, scope, agent, source_index, snapshot, record, append):
        retained = find_reply_grant(events, scope, agent, snapshot)

        def save(access):
            grant = retained
            if grant is None and source_index is None:
                # Existing active discussion may post without new source debt.
                # This creates no grant that could survive expiry.
                result = deepcopy(record) | {'license_drain': False}
            else:
                if grant is None:
                    grant = reply_grant(events, scope, agent, source_index, snapshot, access, uuid.uuid4().hex)
                    append(grant)
                result = deepcopy(record) | receipt_fields(grant, drained=False)
            append(result)
            return result
        try:
            return self._active(save)
        except _GateClosed as error:
            if retained is None:
                raise error
            result = deepcopy(record) | receipt_fields(retained, drained=True)
            append(result)
            return result

    def record_report(self, events, scope, proof_agent, source_index, record, append):
        retained = find_assignment_grant(events, scope, proof_agent, source_index)

        def save(access):
            grant = retained
            if grant is None:
                decision = _source(events, source_index)
                if decision.get('assignee') not in (proof_agent, 'both'):
                    raise AccessEvidenceError('Assignment is not for this agent')
                grant = assignment_grant(events, scope, source_index, access, uuid.uuid4().hex)
                append(grant)
            result = deepcopy(record) | receipt_fields(grant, drained=False)
            append(result)
            return result
        try:
            return self._active(save)
        except _GateClosed as error:
            if retained is None:
                raise error
            result = deepcopy(record) | receipt_fields(retained, drained=True)
            append(result)
            return result
