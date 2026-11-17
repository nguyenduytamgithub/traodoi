"""Exercise bundle replacement and checked rollback on actual temporary trees."""
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import install_mac_app as installer
from traodoi_mac_bundle import BUNDLE_ID, BUNDLE_NAME, BUILD_INFO, EXECUTABLE, inspect_bundle
from traodoi_version import VERSION


class FakeSession:
    def __init__(self):
        self.views, self.attempts = [], []
        self.events = []
        self.promoted_at = None
        self.reopen_complete = False
    def capture(self): self.events.append('capture')
    def close_and_drain(self): self.events.append('close')
    def assert_quiet(self): self.events.append('quiet')
    def reopen(self, executable, fresh=False):
        self.events.append('reopen')
        self.reopen_complete = True
    def close_reopened(self): self.events.append('close-new')
    def restore_closed(self, executable): self.events.append('restore-old')
    def save_evidence(self, path): Path(path).write_text(json.dumps(self.events))


@unittest.skipUnless(sys.platform == 'darwin', 'real Mac symlinks and bundle transaction')
class BundleInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.paths = installer.layout(self.root/'Download'/BUNDLE_NAME,
                                      user=self.root/'Người dùng có dấu')
        self.paths['home'] = self.root/'Dữ liệu thử'
        self.make_bundle(self.paths['source'], 'a'*24, b'candidate')
        self.session = FakeSession()
        def verify(path, **kwargs):
            with patch('traodoi_mac_bundle.verify_signature'):
                return inspect_bundle(path, **kwargs)
        self.verify = verify
        self.native = Mock()
        self.probes = dict(verify_bundle=self.verify, dependencies=lambda: None,
                           verify_native=self.native, session=self.session)

    def make_bundle(self, path, build_id, content):
        executable = path/EXECUTABLE
        executable.parent.mkdir(parents=True)
        executable.write_bytes(content)
        executable.chmod(0o755)
        info = path/BUILD_INFO
        info.parent.mkdir(parents=True)
        info.write_text(json.dumps(dict(schema=1, product='TraoDoi', version=VERSION,
            source_sha='b'*40, build_id=build_id, architecture='arm64', minimum_os='13.0',
            signing_certificate_sha1='C'*40, symlinks={})), encoding='utf-8')
        (path/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier=BUNDLE_ID,
            CFBundleExecutable='TraoDoi', CFBundleShortVersionString=VERSION,
            CFBundleVersion=VERSION, LSMinimumSystemVersion='13.0')))

    def install(self, **kwargs):
        return installer.install(self.paths, **self.probes, **kwargs)

    def old(self):
        self.make_bundle(self.paths['target'], 'd'*24, b'old')
        self.paths['claude'].parent.mkdir(parents=True)
        self.paths['claude'].write_bytes(b'{"unrelated": true}')
        return self.verify(self.paths['target'])

    def test_fresh_and_same_build_preserve_data_and_do_not_close_again(self):
        self.paths['home'].mkdir(parents=True)
        sentinel = self.paths['home']/'bindings.json'
        sentinel.write_bytes(b'private-existing-data')
        first = self.install()
        self.assertTrue(first['completed'])
        self.assertEqual(self.verify(self.paths['target']), first['manifest'])
        self.assertEqual(sentinel.read_bytes(), b'private-existing-data')
        self.assertEqual(os.readlink(self.paths['desktop']), str(self.paths['target']))
        settings = self.paths['claude'].read_bytes()
        self.session.events.clear()
        self.session.reopen_complete = False
        second = self.install()
        self.assertTrue(second['same_build'])
        self.assertNotIn('close', self.session.events)
        self.assertEqual(settings, self.paths['claude'].read_bytes())

    def test_install_preserves_native_script_code_signature(self):
        script = self.paths['source']/'Contents/MacOS/signed-test.sh'
        script.write_bytes(b'#!/bin/sh\nexit 0\n')
        script.chmod(0o755)
        subprocess.run(['/usr/bin/codesign', '--sign', '-', str(script)],
                       check=True, capture_output=True, text=True, timeout=30)
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(script)],
                       check=True, capture_output=True, text=True, timeout=30)
        self.install()
        installed = self.paths['target']/'Contents/MacOS/signed-test.sh'
        verified = subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(installed)],
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(script.read_bytes(), installed.read_bytes())

    def test_upgrade_retires_whole_old_bundle_and_keeps_it_for_listeners(self):
        previous = self.old()
        result = self.install()
        self.assertEqual(self.verify(Path(result['previous_bundle'])), previous)
        self.assertIn('close', self.session.events)
        self.assertTrue(json.loads(self.paths['claude'].read_bytes())['unrelated'])
        retired = Path(result['previous_bundle'])
        self.assertTrue(retired.is_relative_to(self.paths['retired']))
        self.assertEqual(list(self.paths['target'].parent.glob('*.app')), [self.paths['target']])

    def test_next_install_cleans_only_recorded_unchanged_idle_retired_bundle(self):
        self.old()
        first = self.install()
        retired = Path(first['previous_bundle'])
        foreign = self.paths['retired']/'foreign.app'
        foreign.mkdir()
        (foreign/'keep').write_bytes(b'not installer owned')
        with patch.object(installer, 'bundle_in_use', return_value=False) as probe:
            self.install()
        probe.assert_called_once_with(retired)
        self.assertFalse(retired.exists())
        self.assertEqual((foreign/'keep').read_bytes(), b'not installer owned')

    def test_retired_reader_or_uncertain_probe_keeps_whole_bundle(self):
        self.old()
        retired = Path(self.install()['previous_bundle'])
        before = self.verify(retired)
        for value in (True, None):
            with self.subTest(value=value), patch.object(installer, 'bundle_in_use', return_value=value):
                self.install()
            self.assertEqual(self.verify(retired), before)

    def test_changed_retirement_is_never_deleted_even_when_idle(self):
        self.old()
        retired = Path(self.install()['previous_bundle'])
        (retired/'foreign.txt').write_bytes(b'user change')
        with patch.object(installer, 'bundle_in_use', return_value=False) as probe:
            self.install()
        probe.assert_not_called()
        self.assertEqual((retired/'foreign.txt').read_bytes(), b'user change')

    def test_real_open_file_is_a_retirement_reader(self):
        with (self.paths['source']/EXECUTABLE).open('rb'):
            self.assertTrue(installer.bundle_in_use(self.paths['source']))

    def test_real_idle_bundle_is_collectable(self):
        self.assertIs(installer.bundle_in_use(self.paths['source']), False)

    def test_three_busy_bundles_do_not_starve_later_idle_retirement(self):
        retired = []
        with patch.object(installer, 'bundle_in_use', return_value=True):
            self.old()
            for number in range(4):
                (self.paths['source']/EXECUTABLE).write_bytes(('candidate'+str(number)).encode())
                retired.append(Path(self.install()['previous_bundle']))
        for number, path in enumerate(retired):
            os.utime(path.parent/'retirement.json', (number + 1, number + 1))
        with patch.object(installer, 'bundle_in_use', side_effect=lambda path: path != retired[-1]):
            installer.cleanup_retired(self.paths['retired'])
            installer.cleanup_retired(self.paths['retired'])
        self.assertFalse(retired[-1].exists())
        self.assertTrue(all(path.exists() for path in retired[:3]))

    def test_failure_after_promote_restores_exact_old_tree_and_config(self):
        previous = self.old()
        before = self.paths['claude'].read_bytes()
        self.native.side_effect = ValueError('native verify failed')
        with self.assertRaises(installer.InstallError) as error:
            self.install()
        self.assertTrue(error.exception.rollback_complete)
        self.assertEqual(self.verify(self.paths['target']), previous)
        self.assertEqual(self.paths['claude'].read_bytes(), before)
        self.assertFalse(self.paths['metadata'].exists())
        self.assertIn('restore-old', self.session.events)
        record = json.loads((Path(error.exception.backup)/'transaction.json').read_text())
        self.assertTrue(Path(record['failed']).is_relative_to(self.paths['retired']))
        self.assertTrue(Path(record['failed']).is_dir())
        self.assertEqual(list(self.paths['target'].parent.glob('*.app')), [self.paths['target']])

    def test_concurrent_config_edit_is_kept_and_rollback_refuses_mixed_restore(self):
        previous = self.old()
        def conflict(_):
            self.paths['claude'].write_bytes(b'{"new_user_edit": true}')
            raise ValueError('native verification failed')
        self.native.side_effect = conflict
        with self.assertRaises(installer.InstallError) as error:
            self.install()
        self.assertFalse(error.exception.rollback_complete)
        self.assertEqual(self.paths['claude'].read_bytes(), b'{"new_user_edit": true}')
        self.assertNotIn('restore-old', self.session.events)
        backup = Path(error.exception.backup)
        record = json.loads((backup/'transaction.json').read_text())
        self.assertEqual(self.verify(Path(record['previous'])), previous)

    def test_payload_change_after_check_stops_before_closing(self):
        def tamper(_):
            (self.paths['source']/EXECUTABLE).write_bytes(b'changed')
            return True
        with self.assertRaises(installer.InstallError):
            self.install(confirm=tamper)
        self.assertNotIn('close', self.session.events)
        self.assertFalse(self.paths['target'].exists())

    def test_foreign_target_and_redirected_config_fail_before_close(self):
        self.paths['target'].mkdir(parents=True)
        (self.paths['target']/'foreign.txt').write_text('keep')
        with self.assertRaises(installer.InstallError): self.install()
        self.assertEqual((self.paths['target']/'foreign.txt').read_text(), 'keep')
        self.assertNotIn('close', self.session.events)


if __name__ == '__main__':
    unittest.main()
