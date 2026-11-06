import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class PublishReleaseTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('release_exe'))
        self.release = importlib.import_module('release_exe')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = self.root/'releases'
        self.setup = self.root/'Setup.exe'
        self.setup.write_bytes(b'first verified installer')

    def publish(self, version='1.0.1'):
        return self.release.publish_release(self.setup, {'product': 'TraoDoi', 'version': version,
            'build_id': 'build-'+version, 'release_date': '2026-09-11', 'release_notes': ['Ghi chú']}, self.store)

    def snapshot(self):
        return {p.relative_to(self.store).as_posix(): p.read_bytes() for p in self.store.rglob('*') if p.is_file()}

    def test_initial_publish_and_identical_republish(self):
        record = self.publish()
        self.assertEqual(record, self.publish())
        for parent in ('current', 'versions/1.0.1'):
            self.assertEqual(self.setup.read_bytes(), (self.store/parent/'TraoDoi-Setup.exe').read_bytes())
            self.assertEqual(record, json.loads((self.store/parent/'release.json').read_text(encoding='utf-8')))

    def test_promotion_keeps_previous_release_in_archive(self):
        first = self.publish()
        old = self.setup.read_bytes()
        self.setup.write_bytes(b'next verified installer')
        second = self.publish('1.0.2')
        self.assertNotEqual(first['sha256'], second['sha256'])
        self.assertEqual(old, (self.store/'versions/1.0.1/TraoDoi-Setup.exe').read_bytes())
        self.assertEqual(self.setup.read_bytes(), (self.store/'current/TraoDoi-Setup.exe').read_bytes())
        self.assertFalse((self.store/'.current.previous').exists())

    def test_same_version_cannot_change_bytes(self):
        self.publish()
        before = self.snapshot()
        self.setup.write_bytes(b'different bytes')
        with self.assertRaises(self.release.ReleaseError): self.publish()
        self.assertEqual(before, self.snapshot())

    def test_numeric_downgrade_cannot_replace_current(self):
        self.publish('1.10.0')
        before = self.snapshot()
        with self.assertRaises(self.release.ReleaseError): self.publish('1.9.9')
        self.assertEqual(before, self.snapshot())

    def test_release_roots_cannot_mix_demo_and_official_channels(self):
        for current, incoming in (('0.0.3', '1.0.3'), ('1.0.3', '0.0.4')):
            with self.subTest(current=current, incoming=incoming):
                self.store = self.root/current
                self.publish(current)
                before = self.snapshot()
                with self.assertRaisesRegex(self.release.ReleaseError, 'kênh'):
                    self.publish(incoming)
                self.assertEqual(before, self.snapshot())
                self.assertFalse((self.store/'.publish.lock').exists())

    def test_demo_promotion_keeps_its_previous_installer(self):
        self.publish('0.0.3')
        first = self.setup.read_bytes()
        self.setup.write_bytes(b'demo feedback update')
        self.publish('0.0.4')
        self.assertEqual(first, (self.store/'versions/0.0.3/TraoDoi-Setup.exe').read_bytes())
        self.assertEqual(b'demo feedback update', (self.store/'current/TraoDoi-Setup.exe').read_bytes())

    def test_v2_remains_official_and_does_not_mix_with_public_demo(self):
        self.publish('1.0.15')
        old = self.setup.read_bytes()
        self.setup.write_bytes(b'verified private v2 candidate')
        self.assertEqual('2.0.0', self.publish('2.0.0')['version'])
        self.assertEqual(old, (self.store/'versions/1.0.15/TraoDoi-Setup.exe').read_bytes())
        before = self.snapshot()
        with self.assertRaisesRegex(self.release.ReleaseError, 'kênh'):
            self.publish('0.0.16')
        self.assertEqual(before, self.snapshot())

    def test_archived_channel_is_enforced_after_failed_first_promotion(self):
        real_replace = self.release.os.replace
        def fail_current(source, destination):
            if Path(destination).name == 'current':
                raise PermissionError('Interrupted first promotion')
            return real_replace(source, destination)
        with patch('release_exe.os.replace', side_effect=fail_current):
            with self.assertRaises(self.release.ReleaseError):
                self.publish('1.0.3')
        self.assertFalse((self.store/'current').exists())
        self.assertTrue((self.store/'versions/1.0.3/TraoDoi-Setup.exe').is_file())
        before = self.snapshot()
        with self.assertRaisesRegex(self.release.ReleaseError, 'kênh'):
            self.publish('0.0.3')
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.store/'.publish.lock').exists())
        self.assertEqual('1.0.3', self.publish('1.0.3')['version'])

    def test_unknown_files_in_current_are_preserved_and_block_publication(self):
        self.publish()
        (self.store/'current/owner-note.txt').write_text('keep', encoding='utf-8')
        before = self.snapshot()
        with self.assertRaises(self.release.ReleaseError): self.publish('1.0.2')
        self.assertEqual(before, self.snapshot())

    def test_failed_current_switch_restores_previous_current(self):
        first = self.publish()
        old = (self.store/'current/TraoDoi-Setup.exe').read_bytes()
        self.setup.write_bytes(b'next')
        real_replace = self.release.os.replace
        def fail_promotion(source, destination):
            if Path(source).name.startswith('.publish-') and Path(destination).name == 'current':
                raise PermissionError('realistic locked directory')
            return real_replace(source, destination)
        with patch('release_exe.os.replace', side_effect=fail_promotion):
            with self.assertRaises(self.release.ReleaseError): self.publish('1.0.2')
        self.assertEqual(old, (self.store/'current/TraoDoi-Setup.exe').read_bytes())
        self.assertEqual(first, json.loads((self.store/'current/release.json').read_text(encoding='utf-8')))
        self.assertEqual('1.0.2', self.publish('1.0.2')['version'])

    def test_invalid_version_cannot_escape_release_root(self):
        with self.assertRaises((self.release.ReleaseError, ValueError)): self.publish('../elsewhere')
        self.assertFalse((self.root/'elsewhere').exists())

    def test_cli_requires_build_receipt_linking_setup_to_runtime(self):
        import traodoi_exe
        runtime = self.root/'runtime'
        runtime.mkdir()
        (runtime/'TraoDoi.exe').write_bytes(b'fixture runtime')
        manifest = traodoi_exe.create_runtime_manifest(runtime, version='1.0.1', build_id='fixture')
        traodoi_exe.write_runtime_manifest(runtime, manifest)
        report = self.root/'report.xml'
        report.write_text('<report/>', encoding='utf-8')
        args = ['--setup', str(self.setup), '--runtime', str(runtime), '--report', str(report), '--root', str(self.store)]
        with self.assertRaises(SystemExit) as caught:
            self.release.main(args)
        self.assertEqual(1, caught.exception.code)
        self.assertFalse(self.store.exists())

    def test_cli_rejects_replaced_report_but_accepts_original_build_pair(self):
        import build_exe
        import traodoi_exe
        runtime = self.root/'runtime'
        runtime.mkdir()
        (runtime/'TraoDoi.exe').write_bytes(b'fixture runtime')
        source = '0123456789abcdef0123456789abcdef01234567'
        manifest = traodoi_exe.create_runtime_manifest(runtime, version=build_exe.VERSION, build_id='fixture',
                                                       source_sha=source)
        traodoi_exe.write_runtime_manifest(runtime, manifest)
        report = self.root/'report.xml'
        original = '<report>original compilation</report>'
        report.write_text(original, encoding='utf-8')
        # Exercise the real receipt writer, replacing only the external NSIS compiler.
        with patch.multiple(build_exe, DIST_ROOT=self.root, SETUP_PATH=self.setup, REPORT_PATH=report), patch('build_exe._run'):
            build_exe.build_setup(runtime, 'makensis.exe')
        receipt = json.loads(self.setup.with_suffix('.build.json').read_text(encoding='utf-8'))
        self.assertEqual((source, manifest['platform'], manifest['architecture']),
                         (receipt['source_sha'], receipt['platform'], receipt['architecture']))
        args = ['--setup', str(self.setup), '--runtime', str(runtime), '--report', str(report), '--root', str(self.store)]
        report.write_text('<report>unrelated compilation</report>', encoding='utf-8')
        with self.assertRaises(SystemExit) as caught:
            self.release.main(args)
        self.assertEqual(1, caught.exception.code)
        self.assertFalse(self.store.exists())
        report.write_text(original, encoding='utf-8')
        self.assertEqual(0, self.release.main(args))

    def test_setup_is_not_packaged_from_runtime_without_source_commit(self):
        import build_exe
        import traodoi_exe
        runtime = self.root/'runtime'
        runtime.mkdir()
        (runtime/'TraoDoi.exe').write_bytes(b'fixture runtime')
        manifest = traodoi_exe.create_runtime_manifest(runtime, version=build_exe.VERSION, build_id='fixture')
        traodoi_exe.write_runtime_manifest(runtime, manifest)
        report = self.root/'report.xml'
        report.write_text('<report/>', encoding='utf-8')
        with patch.multiple(build_exe, DIST_ROOT=self.root, SETUP_PATH=self.setup, REPORT_PATH=report), \
                patch('build_exe._run') as run:
            with self.assertRaises(build_exe.ArtifactPolicyError):
                build_exe.build_setup(runtime, 'makensis.exe')
        run.assert_not_called()
        self.assertFalse(self.setup.with_suffix('.build.json').exists())


if __name__ == '__main__':
    unittest.main()
