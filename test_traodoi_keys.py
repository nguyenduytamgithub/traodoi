"""Real Ed25519 verification with ephemeral in-memory test keys only."""
import base64
from datetime import datetime, timedelta, timezone
import importlib
import importlib.util
import json
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


NOW = datetime(2026, 9, 8, 12, tzinfo=timezone.utc)
DEVICE = 'a' * 64


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_keys'), 'D1 verifier is missing')
        self.keys = importlib.import_module('traodoi_keys')
        self.private = Ed25519PrivateKey.generate()
        self.public = self.private.public_key().public_bytes_raw()
        self.payload = dict(schema=1, product='TraoDoi', key_id='test-license-001',
                            device_id=DEVICE, issued_at='2026-09-08T12:00:00Z',
                            expires_at='2026-10-08T12:00:00Z')

    def signed(self, payload=None, *, private=None):
        payload = self.payload.copy() if payload is None else payload
        plain = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        signature = (private or self.private).sign(plain)
        return json.dumps({'payload': payload, 'signature': base64.b64encode(signature).decode()}).encode()

    def verify(self, data=None, **kwargs):
        options = dict(trusted_public_key=self.public, device_id=DEVICE, now=NOW)
        options.update(kwargs)
        return self.keys.verify_license(self.signed() if data is None else data, **options)

    def test_valid_signature_returns_fixed_utc_entitlement_and_reimport_is_identical(self):
        blob = self.signed()
        first, second = self.verify(blob), self.verify(blob, now=NOW + timedelta(days=3))
        self.assertEqual(first, second)
        self.assertEqual('test-license-001', first.key_id)
        self.assertEqual(datetime(2026, 10, 8, 12, tzinfo=timezone.utc), first.expires_at)
        self.assertEqual(NOW, first.issued_at)
        self.assertEqual(DEVICE, first.device_id)
        self.assertEqual(first, self.verify(first.canonical_key))

    def test_canonical_payload_normalizes_offsets_and_preserves_subsecond_precision(self):
        payload = self.payload.copy()
        payload.update(issued_at='2026-09-08T19:00:00.1234+07:00',
                       expires_at='2026-10-08T08:00:00.1234-04:00')
        normalized = json.loads(self.keys.canonical_payload(payload))
        self.assertEqual('2026-09-08T12:00:00.123400Z', normalized['issued_at'])
        self.assertEqual('2026-10-08T12:00:00.123400Z', normalized['expires_at'])
        canonical = self.keys.canonical_payload(payload)
        envelope = {'payload': payload, 'signature': base64.b64encode(self.private.sign(canonical)).decode()}
        result = self.verify(json.dumps(envelope).encode(), now=NOW + timedelta(seconds=1))
        self.assertEqual(123400, result.expires_at.microsecond)

    def test_tampered_payload_wrong_signature_and_wrong_trusted_key_are_rejected(self):
        envelope = json.loads(self.signed())
        envelope['payload']['expires_at'] = '2027-10-08T12:00:00Z'
        wrong = Ed25519PrivateKey.generate()
        cases = [json.dumps(envelope).encode(), self.signed(private=wrong)]
        for blob in cases:
            with self.subTest(blob=blob[:20]), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(blob)
        with self.assertRaises(self.keys.LicenseKeyError):
            self.verify(trusted_public_key=wrong.public_key().public_bytes_raw())

    def test_wrong_product_or_device_is_rejected_even_if_signed(self):
        for field, value in (('product', 'Other'), ('device_id', 'b' * 64)):
            payload = self.payload.copy(); payload[field] = value
            with self.subTest(field=field), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(self.signed(payload))

    def test_expiry_boundary_future_issue_and_naive_now_fail(self):
        for now in (NOW - timedelta(microseconds=1), datetime(2026, 10, 8, 12, tzinfo=timezone.utc),
                    NOW.replace(tzinfo=None), None, '2026-09-08T12:00:00Z'):
            with self.subTest(now=str(now)), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(now=now)

    def test_invalid_or_naive_dates_and_nonpositive_entitlement_fail(self):
        for value in ('2026-10-08', '2026-10-08T12:00:00', '2026-02-30T00:00:00Z',
                      '2026-10-08T12:00:00-00:00', '2026-10-08T12:00:60Z',
                      '2026-10-08T12:00:00+25:00', '2026-10-08T12:00:00+00:99',
                      '2026-10-08T12:00:00-01:60', '2026-09-08T12:00:00Z',
                      '2026-01-08T12:00:00Z', None, 100):
            payload = self.payload.copy(); payload['expires_at'] = value
            with self.subTest(value=value), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(self.signed(payload))

    def test_strict_payload_schema_and_types(self):
        for field, value in (('schema', True), ('schema', 2), ('product', None), ('key_id', ''),
                             ('key_id', 'x' * 65), ('key_id', '../secret'), ('device_id', 'A'*64),
                             ('device_id', 'a'*63), ('device_id', False), ('issued_at', [])):
            payload = self.payload.copy(); payload[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(self.signed(payload))
        for field in ('extra', 'public_key', 'algorithm'):
            payload = self.payload.copy(); payload[field] = 'ignored?'
            with self.subTest(field=field), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(self.signed(payload))
        payload = self.payload.copy(); del payload['device_id']
        with self.assertRaises(self.keys.LicenseKeyError):
            self.verify(self.signed(payload))

    def test_canonicalization_rejects_out_of_range_offset_minutes_before_signing(self):
        for offset in ('+00:99', '-01:60'):
            payload = self.payload.copy()
            payload['expires_at'] = '2026-10-08T12:00:00' + offset
            with self.subTest(offset=offset), self.assertRaises(self.keys.LicenseKeyError):
                self.keys.canonical_payload(payload)

    def test_envelope_never_trusts_embedded_key_or_unknown_fields(self):
        for field in ('public_key', 'algorithm', 'schema'):
            value = json.loads(self.signed()); value[field] = self.public.hex()
            with self.subTest(field=field), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(json.dumps(value).encode())
        for value in ([], None, {}, {'payload': self.payload}):
            with self.subTest(value=value), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(json.dumps(value).encode())

    def test_duplicate_json_fields_fail_at_envelope_and_payload(self):
        blob = self.signed().decode()
        cases = [blob.replace('"payload":', '"payload": {}, "payload":', 1),
                 blob.replace('"schema": 1', '"schema": 1, "schema": 1', 1)]
        for raw in cases:
            with self.subTest(raw=raw[:40]), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(raw.encode())

    def test_signature_requires_canonical_base64_of_exactly_64_bytes(self):
        for signature in ('', ' ', '!!!', 'a'*88, base64.b64encode(b'x'*63).decode(),
                          base64.b64encode(b'x'*65).decode(), 'eA==\n', 123, None):
            value = json.loads(self.signed()); value['signature'] = signature
            with self.subTest(signature=signature), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(json.dumps(value).encode())
        value = json.loads(self.signed())
        alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
        signature = value['signature']
        # 64-byte base64 has two significant bits in its last non-padding char.
        index = alphabet.index(signature[-3])
        value['signature'] = signature[:-3] + alphabet[index | 1] + '=='
        with self.assertRaises(self.keys.LicenseKeyError):
            self.verify(json.dumps(value).encode())

    def test_bounded_utf8_json_rejects_garbage_nan_and_deep_nesting(self):
        for data in (b'', b'\xff', b'{', b'{} garbage', b'\xef\xbb\xbf{}', b'NaN',
                     b'['*2000 + b']'*2000, b' '*16385, False, {}, bytearray(b'{}')):
            with self.subTest(data_type=type(data).__name__), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(data)

    def test_trusted_key_and_device_inputs_are_strict(self):
        for public in (b'', b'x'*31, b'x'*33, self.public.hex(), bytearray(self.public), None):
            with self.subTest(public_type=type(public).__name__), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(trusted_public_key=public)
        for device in ('A'*64, 'a'*63, None, 123):
            with self.subTest(device=device), self.assertRaises(self.keys.LicenseKeyError):
                self.verify(device_id=device)


if __name__ == '__main__':
    unittest.main()
