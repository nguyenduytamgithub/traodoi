"""Packaging contracts: temporary files only, every subprocess forbidden."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build_exe
import install
import traodoi_brand as brand
import traodoi_exe


class PackagingBrandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.addCleanup(patch.stopall)
        patch('subprocess.run', side_effect=AssertionError('No subprocess in packaging tests')).start()
        self.paths = install.layout(self.root / 'source', {
            'USERPROFILE': str(self.root / 'user'),
            'LOCALAPPDATA': str(self.root / 'local'),
            'TRAODOI_DESKTOP': str(self.root / 'desktop'),
        })

    def test_runtime_modules_are_explicit_and_no_issuer_is_shipped(self):
        expected = {
            'traodoi', 'traodoi_bridge', 'traodoi_review', 'install',
            'traodoi_access', 'traodoi_windows', 'traodoi_license',
            'traodoi_lifetime', 'traodoi_meter', 'traodoi_keys', 'traodoi_runtime',
            'traodoi_public_key', 'traodoi_brand', 'traodoi_help', 'traodoi_dialogs',
            'traodoi_gui_license',
        }
        self.assertEqual(expected, {Path(name).stem for name in install.RUNTIME_FILES})
        command = build_exe.nuitka_command('python', 'traodoi_exe.py', self.root, self.root / 'report.xml')
        included = {arg.split('=', 1)[1] for arg in command if arg.startswith('--include-module=')}
        self.assertTrue(expected <= included)
        self.assertIn('cryptography.hazmat.primitives.asymmetric.ed25519', included)
        self.assertIn('--nofollow-import-to=tools.issue_license', command)

    def test_branding_flows_to_pe_nsis_shortcut_and_dialog_without_technical_rename(self):
        command = build_exe.nuitka_command('python', 'traodoi_exe.py', self.root, self.root / 'report.xml')
        for option in (f'--product-name={brand.DISPLAY_NAME}', f'--file-description={brand.DISPLAY_NAME}',
                       f'--company-name={brand.PUBLISHER}', f'--copyright={brand.COPYRIGHT}'):
            self.assertIn(option, command)
        self.assertIn('--output-filename=TraoDoi.exe', command)
        nsis = build_exe.nsis_command('makensis', self.root, self.root / 'Setup.exe', 'TraoDoi.nsi')
        for key, value in [('DISPLAY_NAME', brand.DISPLAY_NAME), ('PUBLISHER', brand.PUBLISHER),
                           ('COPYRIGHT', brand.COPYRIGHT), ('VERSION', '1.0.0.0')]:
            self.assertIn(f'/D{key}={value}', nsis)
        self.assertEqual(brand.DISPLAY_NAME + '.lnk', self.paths['shortcut'].name)
        self.assertEqual(self.root / 'local' / 'TraoDoi' / 'app', self.paths['app'])
        self.assertEqual(self.root / 'user' / '.traodoi', self.paths['home'])
        self.assertEqual('TraoDoi', traodoi_exe.PRODUCT)
        self.assertEqual('Cài đặt ' + brand.DISPLAY_NAME, traodoi_exe.INSTALL_DIALOG_TITLE)

    def test_nsis_uses_injected_brand_for_visible_ui_and_version_resources(self):
        source = (Path(__file__).parent / 'TraoDoi.nsi').read_text(encoding='utf-8')
        for line in ('Name "${DISPLAY_NAME}"', 'VIProductVersion "${VERSION}"',
                     'VIAddVersionKey "ProductName" "${DISPLAY_NAME}"',
                     'VIAddVersionKey "CompanyName" "${PUBLISHER}"',
                     'VIAddVersionKey "LegalCopyright" "${COPYRIGHT}"'):
            self.assertIn(line, source)
        self.assertNotIn('Đã cài TraoDoi', source)
        self.assertIn('TraoDoi.exe" --exe-install', source)

    def test_cryptography_version_is_pinned(self):
        requirements = (Path(__file__).parent / 'requirements-build.txt').read_text().splitlines()
        self.assertIn('cryptography==49.0.0', requirements)

    def test_only_allowlisted_customer_documents_are_copied_beside_setup(self):
        docs = self.root / 'docs'
        docs.mkdir()
        (docs / 'CAI-DAT.md').write_text('customer instructions', encoding='utf-8')
        (docs / 'OWNER-LICENSES.md').write_text('owner only', encoding='utf-8')
        (self.root / 'THIRD-PARTY-NOTICES.txt').write_text('library licenses', encoding='utf-8')
        output = self.root / 'output'
        output.mkdir()
        with patch.object(build_exe, 'ROOT', self.root):
            build_exe._copy_customer_documents(output)
        self.assertEqual({'CAI-DAT.md', 'THIRD-PARTY-NOTICES.txt'}, {p.name for p in output.iterdir()})
        self.assertEqual('customer instructions', (output / 'CAI-DAT.md').read_text(encoding='utf-8'))

    def test_missing_customer_notices_stop_setup_before_the_compiler(self):
        with patch.object(build_exe, 'ROOT', self.root), patch.object(build_exe, 'DIST_ROOT', self.root / 'out'), patch.object(build_exe, '_run') as run:
            with self.assertRaises(build_exe.ArtifactPolicyError):
                build_exe.build_setup(self.root / 'runtime', 'mock-makensis')
        run.assert_not_called()

    def test_missing_customer_notices_stop_nuitka_before_the_compiler(self):
        with patch.object(build_exe, 'ROOT', self.root), patch.object(build_exe, 'BUILD_ROOT', self.root / 'build'), patch.object(build_exe, '_run_nuitka') as run:
            with self.assertRaises(build_exe.ArtifactPolicyError):
                build_exe.build_runtime()
        run.assert_not_called()

    def test_runtime_manifest_contains_exact_customer_documents(self):
        runtime = self.root / 'TraoDoi.dist'
        runtime.mkdir()
        (runtime / 'TraoDoi.exe').write_bytes(b'cli')
        (runtime / 'TraoDoi-GUI.exe').write_bytes(b'gui')
        with patch.object(build_exe, 'BUILD_ROOT', self.root), patch.object(build_exe, '_run_nuitka'), patch.object(
            build_exe, '_standalone_output', return_value=runtime
        ), patch.object(build_exe, '_merge_gui_runtime'), patch.object(build_exe, '_run'):
            build_exe.build_runtime()
        manifest = traodoi_exe.verify_runtime(runtime)
        for name in ('CAI-DAT.md', 'THIRD-PARTY-NOTICES.txt'):
            self.assertIn(name, manifest['files'])
            source = Path(__file__).parent / ('docs/CAI-DAT.md' if name == 'CAI-DAT.md' else name)
            self.assertEqual(source.read_bytes(), (runtime / name).read_bytes())
        self.assertNotIn('OWNER-LICENSES.md', manifest['files'])

    def test_private_artifact_names_and_complete_pem_blocks_are_rejected(self):
        for name in ('tools/issue_license.exe', 'issue_license.exe', '.local-test/data.bin',
                     'owner-private.pem', 'private.key', 'customer.pfx', 'OWNER-LICENSES.md'):
            with self.subTest(name=name), self.assertRaises(build_exe.ArtifactPolicyError):
                build_exe._check_runtime_name(name)
        artifact = self.root / 'data.bin'
        for encoding in ('utf-8', 'utf-16le'):
            artifact.write_bytes(('-----BEGIN PRIVATE KEY-----\n' + 'A' * 64 +
                                  '\n-----END PRIVATE KEY-----').encode(encoding))
            with self.assertRaises(build_exe.ArtifactPolicyError):
                build_exe._check_private_bytes(artifact)
        # Crypto libraries may contain PEM delimiter literals; they are not secrets.
        artifact.write_bytes(b'-----BEGIN PRIVATE KEY-----')
        build_exe._check_private_bytes(artifact)

    def scan_upstream_fixture(self, payload, *, name=None, approved_payload=None):
        rust_name = 'cryptography/hazmat/bindings/_rust.pyd'
        prefix = (b'C:\\Users\\runneradmin\\.cargo\\registry\\src\\'
                  b'index.crates.io-1949cf8c6b5b557f\\')
        approved = payload if approved_payload is None else approved_payload
        allowlist = {(rust_name, hashlib.sha256(approved).hexdigest()): (prefix,)}
        runtime = Path(tempfile.mkdtemp(prefix='upstream-runtime-', dir=self.root))
        artifact = runtime / (name or rust_name)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(payload)
        manifest = traodoi_exe.create_runtime_manifest(runtime, version='1', build_id='test')
        traodoi_exe.write_runtime_manifest(runtime, manifest)
        with patch.object(build_exe, '_UPSTREAM_SCAN_ALLOWLIST', allowlist, create=True):
            build_exe.verify_runtime_tree(runtime)
        self.assertEqual(payload, artifact.read_bytes())

    def test_verified_upstream_prefix_is_ignored_only_in_scan_input(self):
        self.scan_upstream_fixture(
            b'C:\\Users\\runneradmin\\.cargo\\registry\\src\\'
            b'index.crates.io-1949cf8c6b5b557f\\crate\\source.rs\x00wheel'
        )

    def test_upstream_exception_rejects_changed_bytes_and_private_append(self):
        approved = (b'C:\\Users\\runneradmin\\.cargo\\registry\\src\\'
                    b'index.crates.io-1949cf8c6b5b557f\\crate\\source.rs\x00wheel')
        for payload in (approved[:-1] + b'X', approved + b'\x00',
                        approved + b'C:\\Users\\Admin\\private-file',
                        approved.replace(b'runneradmin\\', b'runneradmin-other\\')):
            with self.subTest(payload=payload), self.assertRaises(build_exe.ArtifactPolicyError):
                self.scan_upstream_fixture(payload, approved_payload=approved)

    def test_upstream_exception_rejects_wrong_relative_artifact(self):
        payload = (b'C:\\Users\\runneradmin\\.cargo\\registry\\src\\'
                   b'index.crates.io-1949cf8c6b5b557f\\crate\\source.rs')
        for name in ('_rust.pyd', 'other/cryptography/hazmat/bindings/_rust.pyd',
                     'cryptography/hazmat/bindings/_rust_other.pyd'):
            with self.subTest(name=name), self.assertRaises(build_exe.ArtifactPolicyError):
                self.scan_upstream_fixture(payload, name=name)

    def test_all_private_checks_continue_after_verified_upstream_normalization(self):
        prefix = (b'C:\\Users\\runneradmin\\.cargo\\registry\\src\\'
                  b'index.crates.io-1949cf8c6b5b557f\\crate\\source.rs\x00')
        for private in (b'C:\\Users\\Admin\\private-file', b'salework-project',
                        b'20260908-1234-abcdefgh',
                        b'-----BEGIN PRIVATE KEY-----\n' + b'A' * 64 +
                        b'\n-----END PRIVATE KEY-----'):
            with self.subTest(private=private), self.assertRaises(build_exe.ArtifactPolicyError):
                self.scan_upstream_fixture(prefix + private)

    def legacy(self):
        old = self.paths['shortcut'].with_name('TraoDoi.lnk')
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b'old-owned-shortcut')
        self.paths['shortcut'].write_bytes(b'new-shortcut')
        backup = self.root / 'backup'
        backup.mkdir()
        return old, backup

    def details(self, **changes):
        result = {'target': str(self.paths['app'] / 'TraoDoi-GUI.exe'),
                  'arguments': subprocess.list2cmdline(['--home', str(self.paths['home']), 'view']),
                  'working_directory': str(self.paths['app'])}
        return dict(result, **changes)

    def test_owned_legacy_shortcut_is_backed_up_then_removed(self):
        old, backup = self.legacy()
        with patch('install._run_powershell', return_value=json.dumps(self.details())):
            self.assertTrue(install._remove_owned_legacy_shortcut(self.paths, backup, powershell='mock'))
        self.assertFalse(old.exists())
        self.assertEqual(b'old-owned-shortcut', (backup / 'legacy-shortcut.lnk').read_bytes())
        self.assertEqual(b'new-shortcut', self.paths['shortcut'].read_bytes())

    def test_unknown_changed_or_unrelated_legacy_shortcut_is_preserved(self):
        for details in (self.details(target=str(self.root / 'other' / 'TraoDoi-GUI.exe')),
                        self.details(arguments='--home wrong view'),
                        self.details(working_directory=str(self.root)), {}):
            old, backup = self.legacy()
            with patch('install._run_powershell', return_value=json.dumps(details)):
                self.assertFalse(install._remove_owned_legacy_shortcut(self.paths, backup, powershell='mock'))
            self.assertTrue(old.exists())
            backup.rmdir()
        old, backup = self.legacy()
        def changed(*_args):
            old.write_bytes(b'concurrent-edit')
            return json.dumps(self.details())
        with patch('install._run_powershell', side_effect=changed):
            self.assertFalse(install._remove_owned_legacy_shortcut(self.paths, backup, powershell='mock'))
        self.assertEqual(b'concurrent-edit', old.read_bytes())

    def test_failed_shortcut_inspection_never_removes_the_old_file(self):
        old, backup = self.legacy()
        with patch('install._run_powershell', side_effect=install.InstallError('denied')):
            self.assertFalse(install._remove_owned_legacy_shortcut(self.paths, backup, powershell='mock'))
        self.assertTrue(old.exists())


if __name__ == '__main__':
    unittest.main()
