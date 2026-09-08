"""Offline Ed25519 verification only: no key generation, storage, I/O or clock read.

The caller supplies its trusted raw 32-byte public key, registered device digest,
and an aware current timestamp. Trust never comes from the input envelope.
Signatures cover sorted compact ASCII JSON of the UTC-normalized payload. The
envelope is exactly {payload, signature}; signature is canonical standard base64.
All datetimes preserve microseconds, and validity is issued_at <= now < expires_at.
Reimport returns the same fixed entitlement; it never adds a duration to today.

API checked with cryptography 49.0.0; primary documentation:
https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/
"""
import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


MAX_KEY_BYTES = 16384
PRODUCT = 'TraoDoi'
_PAYLOAD_FIELDS = frozenset(('schema', 'product', 'key_id', 'device_id', 'issued_at', 'expires_at'))
_DEVICE = re.compile(r'[0-9a-f]{64}\Z')
_KEY_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z')
_TIMESTAMP = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?'
    r'(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])\Z')


class LicenseKeyError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Entitlement:
    key_id: str
    device_id: str
    issued_at: datetime
    expires_at: datetime
    canonical_key: bytes


def _utc(value):
    if type(value) is not datetime or value.tzinfo is None:
        raise LicenseKeyError('aware_datetime_required')
    try:
        if value.utcoffset() is None:
            raise LicenseKeyError('aware_datetime_required')
        return value.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError) as exc:
        raise LicenseKeyError('invalid_datetime') from exc


def parse_timestamp(value):
    """Strict ISO timestamp with explicit known offset, returned in UTC."""
    if type(value) is not str or not _TIMESTAMP.fullmatch(value) or value.endswith('-00:00'):
        raise LicenseKeyError('explicit_timestamp_offset_required')
    try:
        return _utc(datetime.fromisoformat(value.replace('Z', '+00:00')))
    except (ValueError, OverflowError) as exc:
        raise LicenseKeyError('invalid_timestamp') from exc


def _timestamp(value):
    value = _utc(value)
    return value.isoformat(timespec='microseconds' if value.microsecond else 'seconds').replace('+00:00', 'Z')


def _device(value):
    if type(value) is not str or not _DEVICE.fullmatch(value):
        raise LicenseKeyError('invalid_device_id')


def _normalized_payload(payload):
    if type(payload) is not dict or set(payload) != _PAYLOAD_FIELDS:
        raise LicenseKeyError('invalid_payload_fields')
    if type(payload['schema']) is not int or payload['schema'] != 1:
        raise LicenseKeyError('unsupported_key_schema')
    if type(payload['product']) is not str or payload['product'] != PRODUCT:
        raise LicenseKeyError('wrong_product')
    if type(payload['key_id']) is not str or not _KEY_ID.fullmatch(payload['key_id']):
        raise LicenseKeyError('invalid_key_id')
    _device(payload['device_id'])
    issued, expires = parse_timestamp(payload['issued_at']), parse_timestamp(payload['expires_at'])
    if expires <= issued:
        raise LicenseKeyError('invalid_entitlement_interval')
    return {**payload, 'issued_at': _timestamp(issued), 'expires_at': _timestamp(expires)}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False).encode('ascii')


def canonical_payload(payload):
    """Shared public format contract used by the separately distributed issuer."""
    return _canonical(_normalized_payload(payload))


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise LicenseKeyError('duplicate_json_field')
        value[key] = item
    return value


def _reject_constant(value):
    raise LicenseKeyError('invalid_json_number')


def _decode(data):
    if type(data) is not bytes or not 0 < len(data) <= MAX_KEY_BYTES:
        raise LicenseKeyError('invalid_key_bytes')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
    except LicenseKeyError:
        raise
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise LicenseKeyError('invalid_key_json') from exc


def _signature(value):
    if type(value) is not str or len(value) != 88:
        raise LicenseKeyError('invalid_signature_encoding')
    try:
        signature = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise LicenseKeyError('invalid_signature_encoding') from exc
    if len(signature) != 64 or base64.b64encode(signature).decode('ascii') != value:
        raise LicenseKeyError('invalid_signature_encoding')
    return signature


def verify_license(data, *, trusted_public_key, device_id, now):
    """Return an immutable entitlement, or raise LicenseKeyError without I/O."""
    if type(trusted_public_key) is not bytes or len(trusted_public_key) != 32:
        raise LicenseKeyError('invalid_trusted_public_key')
    _device(device_id)
    now = _utc(now)
    envelope = _decode(data)
    if type(envelope) is not dict or set(envelope) != {'payload', 'signature'}:
        raise LicenseKeyError('invalid_envelope_fields')
    payload = _normalized_payload(envelope['payload'])
    signature = _signature(envelope['signature'])
    try:
        Ed25519PublicKey.from_public_bytes(trusted_public_key).verify(signature, _canonical(payload))
    except (InvalidSignature, ValueError) as exc:
        raise LicenseKeyError('invalid_signature') from exc
    except UnsupportedAlgorithm as exc:
        raise LicenseKeyError('crypto_unavailable') from exc
    if payload['device_id'] != device_id:
        raise LicenseKeyError('wrong_device')
    issued, expires = parse_timestamp(payload['issued_at']), parse_timestamp(payload['expires_at'])
    if issued > now:
        raise LicenseKeyError('key_not_yet_valid')
    if now >= expires:
        raise LicenseKeyError('key_expired')
    canonical_key = _canonical({'payload': payload, 'signature': envelope['signature']})
    return Entitlement(payload['key_id'], payload['device_id'], issued, expires, canonical_key)
