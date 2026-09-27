import importlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import sys


class ReleaseVersionTests(unittest.TestCase):
    def version_module(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_version'))
        return importlib.import_module('traodoi_version')

    def test_single_release_identity_and_numeric_order(self):
        version = self.version_module()
        import build_exe
        import install
        self.assertEqual('0.0.10', version.VERSION)
        self.assertEqual('demo:0.0.10', version.TRIAL_EDITION)
        self.assertEqual(version.VERSION, build_exe.VERSION)
        self.assertEqual(version.VERSION, install.VERSION)
        self.assertGreater(version.version_tuple('1.10.0'), version.version_tuple('1.9.9'))
        self.assertEqual('0.0.10.0', version.windows_version(version.VERSION))
        self.assertTrue(version.RELEASE_DATE)
        self.assertTrue(version.RELEASE_NOTES)

    def test_invalid_versions_cannot_be_release_paths(self):
        version = self.version_module()
        for invalid in ('../1.0.1', '1.001', '1.01.0', 'v1.0.1', '1.0', '1.0.1.0', '', None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                version.version_tuple(invalid)

    def test_support_details_use_matching_manifest_and_visible_version(self):
        version = self.version_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {'product': 'TraoDoi', 'version': version.VERSION, 'build_id': 'abcdef0123456789'}
            (root/'runtime-manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            info = version.release_info(root)
            text = version.support_text(info)
            for expected in (version.VERSION, version.RELEASE_DATE, manifest['build_id'], version.RELEASE_NOTES[0]):
                self.assertIn(expected, text)
            self.assertEqual(f'ClaudeGPT - MÃI LÀ ANH EM — DEMO v{version.VERSION} — Dự án', version.window_title('Dự án'))
            self.assertIn('DEMO v'+version.VERSION, text)
            manifest['version'] = '9.9.9'
            (root/'runtime-manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            self.assertNotEqual(manifest['build_id'], version.release_info(root)['build_id'])

    def test_nsis_gets_the_same_product_and_file_version(self):
        version = self.version_module()
        import build_exe
        command = build_exe.nsis_command('makensis.exe', 'runtime', 'Setup.exe', 'TraoDoi.nsi')
        self.assertIn('/DVERSION='+version.VERSION, command)
        self.assertIn('/DWINDOWS_VERSION='+version.windows_version(version.VERSION), command)
        self.assertIn('/DRELEASE_LABEL=DEMO', command)

    def test_repeated_compilation_preserves_previous_runtime_and_selects_new_output(self):
        import build_exe
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root/'TraoDoi.dist'
            old.mkdir()
            (old/'TraoDoi.exe').write_bytes(b'previous build')
            self.assertTrue(hasattr(build_exe, '_preserve_previous_runtime'))
            archived = build_exe._preserve_previous_runtime(root, 'TraoDoi.exe')
            self.assertEqual(b'previous build', (archived/'TraoDoi.exe').read_bytes())
            fresh = root/'traodoi_exe.dist'
            fresh.mkdir()
            (fresh/'TraoDoi.exe').write_bytes(b'new compiler output')
            selected = build_exe._standalone_output(root)
            self.assertEqual(old, selected)
            self.assertEqual(b'new compiler output', (selected/'TraoDoi.exe').read_bytes())
            self.assertEqual(b'previous build', (archived/'TraoDoi.exe').read_bytes())

    @unittest.skipUnless(sys.platform == 'win32', 'Real Windows Tk layout')
    def test_header_keeps_prominent_version_and_info_dialog(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_version_ui'))
        ui = importlib.import_module('traodoi_version_ui')
        import tkinter as tk
        from tkinter import font
        root = tk.Tk()
        root.withdraw()
        try:
            header = ui.add_version_header(root)
            from test_community_brand import descendants
            labels = [child for child in descendants(root) if child.winfo_class() == 'Label']
            version_label = next(child for child in labels if child.cget('text') == 'DEMO v'+self.version_module().VERSION)
            self.assertGreaterEqual(font.Font(root=root, font=version_label.cget('font')).actual('size'), 20)
            dialog = ui.show_version_info(root)
            text = next(child for child in dialog.winfo_children() if child.winfo_class() == 'Text')
            self.assertIn(self.version_module().VERSION, text.get('1.0', 'end'))
            self.assertIn('Mã build:', text.get('1.0', 'end'))
            self.assertEqual('disabled', text.cget('state'))
        finally:
            root.destroy()

    def test_support_copy_preserves_full_unicode_text(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_version_ui'))
        ui = importlib.import_module('traodoi_version_ui')
        class Clipboard:
            value = 'old'
            def clipboard_clear(self): self.value = ''
            def clipboard_append(self, text): self.value += text
        clipboard = Clipboard()
        body = self.version_module().support_text(self.version_module().release_info())
        ui.copy_support_info(clipboard, body)
        self.assertEqual(body, clipboard.value)


if __name__ == '__main__':
    unittest.main()
