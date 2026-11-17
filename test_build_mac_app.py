import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from build_mac_app import dependency_path, load_commands, BuildError
import build_mac_app as builder


class MacDependencyTests(unittest.TestCase):
    def test_nuitka_elf_origin_is_normalized_only_in_main_before_audit(self):
        app = Path('/fixture/TraoDoi.app')
        text = 'Load command 0\n cmd LC_RPATH\n path $ORIGIN (offset 12)\n'
        with patch.object(builder, 'output', return_value=text), patch.object(builder, 'run') as run:
            builder.normalize_nuitka_rpath(app)
        run.assert_called_once_with(['/usr/bin/install_name_tool', '-rpath', '$ORIGIN',
                                     '@executable_path', app/builder.EXECUTABLE])

    def test_native_rpath_does_not_trigger_a_binary_rewrite(self):
        text = 'Load command 0\n cmd LC_RPATH\n path @executable_path (offset 12)\n'
        with patch.object(builder, 'output', return_value=text), patch.object(builder, 'run') as run:
            builder.normalize_nuitka_rpath(Path('/fixture/TraoDoi.app'))
        run.assert_not_called()

    def test_dependency_must_be_system_or_resolve_inside_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            app = Path(temp).resolve()/'A.app'
            binary = app/'Contents/MacOS/TraoDoi'
            binary.parent.mkdir(parents=True)
            library = binary.with_name('libExample.dylib')
            library.write_bytes(b'fixture')
            self.assertIsNone(dependency_path('/usr/lib/libSystem.B.dylib', binary, app, []))
            self.assertEqual(dependency_path('@loader_path/libExample.dylib', binary, app, []), library)
            self.assertEqual(dependency_path('@rpath/libExample.dylib', binary, app, ['@loader_path']), library)
            for name in ('/Library/Frameworks/Python.framework/Python',
                         '@loader_path/../../../outside.dylib', '@rpath/missing.dylib'):
                with self.subTest(name=name), self.assertRaises(BuildError):
                    dependency_path(name, binary, app, ['@loader_path'])

    def test_load_commands_keep_os_floor_and_library_identity_separate(self):
        text = ('Load command 0\n cmd LC_BUILD_VERSION\n cmdsize 32\n platform 1\n minos 11.0\n sdk 26.0\n'
                'Load command 1\n cmd LC_RPATH\n cmdsize 40\n path @loader_path (offset 12)\n'
                'Load command 2\n cmd LC_ID_DYLIB\n cmdsize 80\n name @rpath/libA.dylib (offset 24)\n')
        info = load_commands(text)
        self.assertEqual(info, {'minimum_os': '11.0', 'rpaths': ['@loader_path'], 'id': '@rpath/libA.dylib'})


if __name__ == '__main__': unittest.main()
