"""Community display identity must not alter technical identity or app lifetime."""
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
DISPLAY = 'ClaudeGPT - MÃI LÀ ANH EM'


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class BrandContractTests(unittest.TestCase):
    def brand(self):
        self.assertIsNotNone(importlib.util.find_spec('traodoi_brand'))
        return importlib.import_module('traodoi_brand')

    def test_display_identity_preserves_manifest_paths_hooks_and_unicode_payload(self):
        brand = self.brand()
        import install
        import traodoi_exe
        import traodoi_version
        with tempfile.TemporaryDirectory() as tmp:
            paths = install.layout(env={'USERPROFILE': tmp, 'LOCALAPPDATA': tmp,
                                        'TRAODOI_DESKTOP': tmp})
            # layout() resolves; macOS temp dirs sit under /var -> /private/var.
            self.assertEqual(Path(tmp).resolve()/'TraoDoi'/'app', paths['app'])
            self.assertEqual(Path(tmp).resolve()/'.traodoi', paths['home'])
            self.assertEqual(DISPLAY+'.lnk', paths['shortcut'].name)
        self.assertEqual('TraoDoi', traodoi_exe.PRODUCT)
        self.assertEqual(DISPLAY, brand.DISPLAY_NAME)
        self.assertEqual(DISPLAY+' v'+traodoi_version.VERSION+' — Dự án',
                         traodoi_version.window_title('Dự án'))
        self.assertIn('traodoi_input.py', install.RUNTIME_FILES)
        self.assertIn('traodoi_brand.py', install.RUNTIME_FILES)
        self.assertIn('traodoi_help.py', install.RUNTIME_FILES)

    def test_pe_and_setup_metadata_use_display_name_without_changing_launchers(self):
        brand = self.brand()
        import build_exe
        cmd = build_exe.nuitka_command(sys.executable, ROOT/'traodoi_exe.py', 'out', 'report.xml')
        for value in ('--product-name='+DISPLAY, '--company-name=NDT',
                      '--copyright='+brand.COPYRIGHT, '--output-filename=TraoDoi.exe'):
            self.assertIn(value, cmd)
        cmd = build_exe.nsis_command('makensis.exe', 'runtime', 'setup.exe', 'TraoDoi.nsi')
        self.assertIn('/DDISPLAY_NAME='+DISPLAY, cmd)
        self.assertIn('/DPUBLISHER=NDT', cmd)

    def test_customer_documents_are_allowlisted_and_no_trial_modules_ship(self):
        import build_exe
        self.assertTrue(hasattr(build_exe, '_copy_customer_documents'))
        with tempfile.TemporaryDirectory() as tmp:
            build_exe._copy_customer_documents(Path(tmp))
            self.assertEqual({'CAI-DAT.md', 'HUONG-DAN.md', 'THIRD-PARTY-NOTICES.txt'},
                             {p.name for p in Path(tmp).iterdir()})
        for name in ('traodoi_runtime', 'traodoi_license', 'traodoi_gui_license',
                     'traodoi_windows', 'traodoi_access', 'traodoi_keys', 'traodoi_meter'):
            self.assertIsNone(importlib.util.find_spec(name), name)


@unittest.skipUnless(sys.platform == 'win32', 'Native Tk and ShellLink')
class NativeBrandTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.root = tk.Tk()
        self.root.geometry('900x600')
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)

    def tearDown(self):
        self.root.destroy()

    def test_header_fits_minimum_width_and_keeps_project_help_about_accessible(self):
        import tkinter as tk
        import traodoi_version_ui as ui
        from traodoi_version import VERSION
        actions = ui.add_version_header(self.root)
        project = tk.Button(actions, text='MỞ DỰ ÁN KHÁC...')
        project.pack(side='right', padx=8)
        self.root.update()
        widgets = list(descendants(self.root))
        texts = {str(w.cget('text')) for w in widgets if 'text' in w.keys()}
        self.assertTrue({DISPLAY, 'v'+VERSION, 'GIỚI THIỆU', 'HƯỚNG DẪN'} <= texts)
        for widget in widgets:
            if not widget.winfo_ismapped():
                continue
            self.assertGreater(widget.winfo_width(), 1)
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                                 self.root.winfo_rootx()+900)
        self.assertFalse(self.errors)

    def test_dialogs_are_readonly_nonmodal_no_timers_and_root_survives(self):
        import traodoi_version_ui as ui
        self.assertTrue(hasattr(ui, 'show_help'))
        before = self.root.tk.call('after', 'info')
        with patch('webbrowser.open') as browser:
            for factory in (ui.show_version_info, ui.show_help):
                dialog = factory(self.root)
                self.root.update()
                self.assertIsNone(self.root.grab_current())
                texts = [w for w in descendants(dialog) if w.winfo_class() == 'Text']
                self.assertTrue(texts)
                self.assertTrue(all(w.cget('state') == 'disabled' for w in texts))
                body = '\n'.join(w.get('1.0', 'end') for w in texts)
                self.assertNotIn('48:00', body)
                self.assertNotIn('mã máy', body.lower())
                if factory is ui.show_version_info:
                    self.assertIn('NDT', body)
                    self.assertIn('Mã build:', body)
                else:
                    self.assertIn('Shift+Enter', body)
                    self.assertIn('CHỐT', body)
                dialog.destroy()
            browser.assert_not_called()
        self.assertEqual(before, self.root.tk.call('after', 'info'))
        self.assertTrue(self.root.winfo_exists())
        self.assertFalse(self.errors)

    def test_contact_failure_is_visible_and_does_not_escape_callback(self):
        import traodoi_version_ui as ui
        dialog = ui.show_version_info(self.root)
        buttons = [w for w in descendants(dialog) if 'text' in w.keys()
                   and 'Facebook' in str(w.cget('text')) and hasattr(w, 'invoke')]
        self.assertEqual(1, len(buttons))
        with patch('webbrowser.open', side_effect=OSError('offline')):
            buttons[0].invoke()
        self.root.update()
        self.assertFalse(self.errors)
        labels = [str(w.cget('text')) for w in descendants(dialog) if 'text' in w.keys()]
        self.assertTrue(any('Không mở được' in value for value in labels))


@unittest.skipUnless(sys.platform == 'win32', 'Native ShellLink migration')
class ShortcutMigrationTests(unittest.TestCase):
    def scenario(self, mode):
        import install
        self.assertTrue(hasattr(install, '_remove_owned_legacy_shortcut'))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            paths = install.layout(env={'USERPROFILE': tmp, 'LOCALAPPDATA': tmp,
                                        'TRAODOI_DESKTOP': tmp})
            paths['app'].mkdir(parents=True)
            paths['home'].mkdir()
            backup = base/'backup'
            backup.mkdir()
            exe = paths['app']/'TraoDoi-GUI.exe'
            exe.write_bytes(b'fixture; never executed')
            args = ['--home', str(paths['home']), 'view']
            legacy = base/'TraoDoi.lnk'
            install.create_command_shortcut(paths['shortcut'], exe, args, paths['app'])
            install.create_command_shortcut(legacy, exe,
                ['--home', str(base/'different-home'), 'view'] if mode == 'foreign' else args,
                paths['app'])
            before = legacy.read_bytes()
            if mode == 'locked':
                with legacy.open('rb'):
                    self.assertFalse(install._remove_owned_legacy_shortcut(paths, backup))
                self.assertEqual(before, legacy.read_bytes())
            elif mode == 'foreign':
                self.assertFalse(install._remove_owned_legacy_shortcut(paths, backup))
                self.assertEqual(before, legacy.read_bytes())
            else:
                self.assertTrue(install._remove_owned_legacy_shortcut(paths, backup))
                self.assertFalse(legacy.exists())
                self.assertEqual(before, (backup/'legacy-shortcut.lnk').read_bytes())
                self.assertFalse(install._remove_owned_legacy_shortcut(paths, backup))
            self.assertTrue(paths['shortcut'].is_file())

    def test_owned_legacy_is_backed_up_and_retired_once(self):
        self.scenario('owned')

    def test_foreign_legacy_home_is_preserved(self):
        self.scenario('foreign')

    def test_locked_legacy_does_not_fail_new_shortcut(self):
        self.scenario('locked')
