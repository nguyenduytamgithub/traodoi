"""Issuer checks use only temporary external fixture keys and output files."""
import contextlib
from datetime import datetime, timezone
import importlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from test_traodoi_keys import DEVICE, NOW


class IssuerTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.issue_license'), 'D1 issuer is missing')
        self.issuer = importlib.import_module('tools.issue_license')
        self.keys = importlib.import_module('traodoi_keys')
        self.temporary = tempfile.TemporaryDirectory(prefix='traodoi-ephemeral-key-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.private, self.public = self.root / 'private.pem', self.root / 'public.raw'
        self.output = self.root / 'license.json'

    def initialized(self):
        self.issuer.init_keypair(self.private, self.public)

    def issue(self, **kwargs):
        options = dict(key_id='fixture-license-001', device_id=DEVICE,
                       issued_at='2026-09-08T19:00:00+07:00',
                       expires_at='2026-10-08T19:00:00+07:00', now=NOW)
        options.update(kwargs)
        return self.issuer.issue_license(self.private, self.output, **options)

    def test_init_and_issue_roundtrip_with_explicit_dates_no_secret_stdout(self):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            self.initialized()
            entitlement = self.issue()
        self.assertEqual('', captured.getvalue())
        self.assertTrue(self.private.read_bytes().startswith(b'-----BEGIN PRIVATE KEY-----'))
        self.assertEqual(32, len(self.public.read_bytes()))
        verified = self.keys.verify_license(self.output.read_bytes(), trusted_public_key=self.public.read_bytes(),
                                            device_id=DEVICE, now=NOW)
        self.assertEqual(entitlement, verified)
        self.assertEqual(datetime(2026, 10, 8, 12, tzinfo=timezone.utc), verified.expires_at)

    def test_init_never_overwrites_either_existing_file_or_starts_partial_pair(self):
        for occupied in (self.private, self.public):
            with self.subTest(occupied=occupied.name):
                occupied.write_bytes(b'preserve')
                with self.assertRaises(self.issuer.IssuerError):
                    self.initialized()
                self.assertEqual(b'preserve', occupied.read_bytes())
                self.assertFalse((self.public if occupied == self.private else self.private).exists())
                occupied.unlink()

    def test_private_paths_inside_any_repository_or_known_distribution_are_blocked(self):
        locations = [Path(self.issuer.REPO_ROOT) / 'must-not-create-private.pem']
        for name, marker in (('other-repo', '.git'), ('customer-runtime', 'runtime-manifest.json')):
            folder = self.root / name; folder.mkdir()
            (folder / marker).write_text('fixture', encoding='utf-8')
            locations.append(folder / 'nested' / 'private.pem')
        for name in ('dist', 'build', 'app.dist', 'app.onefile-build'):
            folder = self.root / name; folder.mkdir()
            locations.append(folder / 'private.pem')
        for path in locations:
            with self.subTest(path=path.name), self.assertRaises(self.issuer.IssuerError):
                self.issuer.init_keypair(path, self.public)
            self.assertFalse(path.exists())
            self.assertFalse(self.public.exists())

    def test_explicit_arbitrarily_named_distribution_root_is_blocked(self):
        dist = self.root / 'release-to-customer'; dist.mkdir()
        private = dist / 'private.pem'
        with self.assertRaises(self.issuer.IssuerError):
            self.issuer.init_keypair(private, self.public, distribution_roots=[dist])
        self.assertFalse(private.exists())

    def test_relative_paths_same_outputs_and_nonexistent_parent_are_rejected(self):
        for private, public in ((Path('private.pem'), self.public),
                                (self.private, self.private),
                                (self.root / 'missing' / 'private.pem', self.public)):
            with self.subTest(private=str(private)), self.assertRaises(self.issuer.IssuerError):
                self.issuer.init_keypair(private, public)
        self.assertFalse(self.private.exists())

    def test_issue_never_overwrites_output_or_private_key(self):
        self.initialized()
        before = self.private.read_bytes()
        self.output.write_bytes(b'preserve')
        with self.assertRaises(self.issuer.IssuerError):
            self.issue()
        self.assertEqual(b'preserve', self.output.read_bytes())
        self.assertEqual(before, self.private.read_bytes())
        with self.assertRaises(self.issuer.IssuerError):
            self.issuer.issue_license(self.private, self.private, key_id='one', device_id=DEVICE,
                                      issued_at='2026-09-08T12:00:00Z',
                                      expires_at='2027-09-08T12:00:00Z', now=NOW)
        self.assertEqual(before, self.private.read_bytes())

    def test_malformed_oversized_wrong_algorithm_and_trailing_private_data_fail(self):
        wrong = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        for value in (b'', b'bad pem', b'x'*17000, wrong):
            self.private.write_bytes(value)
            with self.subTest(length=len(value)), self.assertRaises(self.issuer.IssuerError):
                self.issue()
            self.assertFalse(self.output.exists())
        self.private.unlink()
        self.initialized()
        self.private.write_bytes(self.private.read_bytes() + b'trailing garbage')
        with self.assertRaises(self.issuer.IssuerError):
            self.issue()

    def test_invalid_naive_expired_and_future_dates_leave_no_output(self):
        self.initialized()
        for options in ({'expires_at': '2026-10-08'}, {'expires_at': '2026-09-08T12:00:00Z'},
                        {'issued_at': '2026-09-09T12:00:00Z'}, {'expires_at': '2026-02-30T00:00:00Z'}):
            with self.subTest(options=options), self.assertRaises((self.issuer.IssuerError, self.keys.LicenseKeyError)):
                self.issue(**options)
            self.assertFalse(self.output.exists())

    def test_cli_init_then_explicit_issue_does_not_print_secret(self):
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture):
            self.assertEqual(0, self.issuer.main(['init', '--private-out', str(self.private),
                                                '--public-out', str(self.public)]))
            self.assertEqual(0, self.issuer.main(['issue', '--private-key', str(self.private),
                '--output', str(self.output), '--key-id', 'cli-fixture', '--device-id', DEVICE,
                '--issued-at', '2020-01-01T00:00:00Z', '--expires-at', '2099-01-01T00:00:00Z']))
        text = capture.getvalue()
        self.assertNotIn('PRIVATE KEY', text)
        self.assertNotIn(self.private.read_text(), text)
        self.assertEqual(['initialized', 'issued'], [json.loads(line)['status'] for line in text.splitlines()])

    def test_cli_requires_expiry_and_never_defaults_to_monthly_duration(self):
        self.initialized()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            self.issuer.main(['issue', '--private-key', str(self.private), '--output', str(self.output),
                '--key-id', 'one', '--device-id', DEVICE, '--issued-at', '2026-09-08T12:00:00Z'])
        self.assertEqual(2, caught.exception.code)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
