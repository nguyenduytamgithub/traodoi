import os
import sys
import tempfile
import tkinter
import unittest
from pathlib import Path

import traodoi_drop as drop


class PlatformDirTests(unittest.TestCase):
    def test_supported_pairs_map_to_pinned_builds(self):
        self.assertEqual('win-x64', drop.platform_dir('win32', 'AMD64', 8))
        self.assertEqual('osx-arm64-tcl9', drop.platform_dir('darwin', 'arm64', 9))

    def test_unsupported_pairs_have_no_build(self):
        self.assertIsNone(drop.platform_dir('darwin', 'arm64', 8))
        self.assertIsNone(drop.platform_dir('win32', 'ARM64', 8))
        self.assertIsNone(drop.platform_dir('linux', 'x86_64', 8))


class ParsePathsTests(unittest.TestCase):
    def test_tk_list_with_spaces_and_vietnamese_names(self):
        tcl = tkinter.Tcl()
        data = '{C:/Thư mục/tệp có dấu.txt} C:/x/y.png {D:/ảnh 1.jpg}'
        self.assertEqual(['C:/Thư mục/tệp có dấu.txt', 'C:/x/y.png', 'D:/ảnh 1.jpg'],
                         drop.parse_drop_paths(tcl, data))

    def test_empty_data_is_no_paths(self):
        self.assertEqual([], drop.parse_drop_paths(tkinter.Tcl(), ''))


class VendoredBuildTests(unittest.TestCase):
    def test_vendored_builds_exist_with_pinned_hashes(self):
        for name in ('win-x64', 'osx-arm64-tcl9'):
            folder = drop.VENDOR / name
            self.assertTrue((folder / 'pkgIndex.tcl').is_file(), name)
            self.assertTrue(any(folder.glob('*tkdnd2.10.3.*')), name)
        self.assertEqual(set(drop.PINNED_SHA256), {
            str(p.relative_to(drop.VENDOR)).replace('\\', '/')
            for p in drop.VENDOR.rglob('*') if p.is_file()})
        self.assertEqual([], drop.verify_vendor())

    @unittest.skipUnless(sys.platform == 'win32', 'loads the Windows build into this Tk')
    def test_enable_registers_drop_target_on_windows_tk(self):
        root = tkinter.Tk()
        root.withdraw()
        try:
            label = tkinter.Label(root, text='x')
            label.pack()
            seen = []
            ok, detail = drop.enable_file_drop(root, [label], seen.extend)
            self.assertTrue(ok, detail)
            self.assertIn('2.10.3', detail)
            # Exercise the bound handler exactly as tkdnd calls it on a drop.
            script = root.tk.call('bind', label._w, '<<Drop:DND_Files>>')
            self.assertTrue(script)
            command = script.split()[0]
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / 'tệp có dấu.txt'
                target.write_text('x', encoding='utf-8')
                action = root.tk.call(command, '{' + target.as_posix() + '}')
            self.assertEqual('copy', action)
            self.assertEqual([target.as_posix()], seen)
        finally:
            root.destroy()


class PackagingTests(unittest.TestCase):
    def test_source_runtime_ships_gd2_modules_and_every_pinned_file(self):
        import install
        for name in ('traodoi_view_ui.py', 'traodoi_conversation.py', 'traodoi_drop.py'):
            self.assertIn(name, install.RUNTIME_FILES)
        for name in drop.PINNED_SHA256:
            self.assertIn('vendor/tkdnd/' + name, install.RUNTIME_FILES)

    def test_exe_build_copies_only_the_pinned_windows_build(self):
        import build_exe
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder)
            build_exe._copy_tkdnd(runtime)
            shipped = {p.relative_to(runtime / 'vendor' / 'tkdnd').as_posix()
                       for p in runtime.rglob('*') if p.is_file()}
            expected = {name for name in drop.PINNED_SHA256 if name.startswith('win-x64/')}
            self.assertEqual(expected, shipped)
            self.assertEqual([], drop.verify_vendor(runtime / 'vendor' / 'tkdnd', names={'win-x64'}))


if __name__ == '__main__':
    unittest.main()
