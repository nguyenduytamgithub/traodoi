import json
import os
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

import traodoi_mac_bundle as bundle


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name) / "Bản thử có dấu.app"
        (self.app / 'Contents/MacOS').mkdir(parents=True)
        (self.app / 'Contents/Resources').mkdir()
        (self.app / 'Contents/MacOS/TraoDoi').write_bytes(b'fixture-native-image')
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': bundle.BUNDLE_ID, 'CFBundleExecutable': 'TraoDoi',
            'CFBundleShortVersionString': '4.0.11', 'CFBundleVersion': '4.0.11',
            'LSMinimumSystemVersion': '13.0'}))
        self.info = {'schema': 1, 'product': 'TraoDoi', 'version': '4.0.11',
                     'source_sha': 'a' * 40, 'build_id': 'b' * 24, 'architecture': 'arm64',
                     'signing_certificate_sha1': 'c' * 40, 'minimum_os': '13.0', 'symlinks': {}}
        self.write_info()

    def write_info(self):
        (self.app / bundle.BUILD_INFO).write_text(json.dumps(self.info), encoding='utf-8')

    def inspect(self):
        with patch.object(bundle, 'verify_signature') as verify:
            result = bundle.inspect_bundle(self.app)
        verify.assert_called_once_with(self.app, self.info['signing_certificate_sha1'])
        return result

    def test_manifest_covers_every_file_and_detects_changed_or_extra_bytes(self):
        observed = self.inspect()
        self.assertEqual(3, len(observed['files']))
        (self.app / 'Contents/MacOS/TraoDoi').write_bytes(b'changed')
        with patch.object(bundle, 'verify_signature'):
            with self.assertRaises(bundle.BundleError):
                bundle.inspect_bundle(self.app, expected=observed)
        (self.app / 'Contents/Resources/foreign').write_bytes(b'new')
        self.assertNotEqual(observed['files'], self.inspect()['files'])

    def symlink(self, target, path):
        try:
            path.symlink_to(target)
        except OSError as error:
            self.skipTest('Symlink privilege unavailable: ' + str(error))

    def test_declared_relative_internal_symlink_is_verified(self):
        name = 'Contents/MacOS/tool'
        self.symlink('TraoDoi', self.app / name)
        self.info['symlinks'] = {name: 'TraoDoi'}
        self.write_info()
        observed = self.inspect()
        self.assertEqual(self.info['symlinks'], observed['symlinks'])
        self.assertNotIn(name, observed['files'])

    def test_undeclared_symlink_is_rejected(self):
        self.symlink('TraoDoi', self.app / 'Contents/MacOS/tool')
        with self.assertRaises(bundle.BundleError):
            self.inspect()

    def test_absolute_or_escaping_symlink_is_rejected_even_when_declared(self):
        outside = Path(self.temp.name) / 'outside'
        outside.write_bytes(b'outside')
        for target in (str(outside), '../../../outside'):
            with self.subTest(target=target):
                name = 'Contents/MacOS/tool'
                self.symlink(target, self.app / name)
                self.info['symlinks'] = {name: target}
                self.write_info()
                with self.assertRaises(bundle.BundleError):
                    self.inspect()
                (self.app / name).unlink()

    def test_missing_signing_identity_and_wrong_bundle_identifier_fail_closed(self):
        self.info['signing_certificate_sha1'] = ''
        self.write_info()
        with self.assertRaises(bundle.BundleError):
            self.inspect()
        self.info['signing_certificate_sha1'] = 'c' * 40
        self.write_info()
        data = plistlib.loads((self.app / 'Contents/Info.plist').read_bytes())
        data['CFBundleIdentifier'] = 'foreign.app'
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(data))
        with self.assertRaises(bundle.BundleError):
            self.inspect()

    def test_signature_failure_never_returns_a_verified_manifest(self):
        with patch.object(bundle, 'verify_signature', side_effect=bundle.BundleError('signature failed')):
            with self.assertRaisesRegex(bundle.BundleError, 'signature failed'):
                bundle.inspect_bundle(self.app)


if __name__ == '__main__':
    unittest.main()
