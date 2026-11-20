"""The compiler must freeze UTF-8 mode even on an ASCII build host.

This checks our compiler invocation, not the finished binary. The native
artifact acceptance must separately run without locale or PYTHON* overrides.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import build_mac_app
import build_exe


class BuildUtf8Tests(unittest.TestCase):
    def assert_compiler_uses_utf8(self, command):
        # Nuitka 4.2.1 freezes sys.flags.utf8_mode into SYSFLAG_UTF8.
        # Run the actual interpreter prefix; a missing -X must fail even on
        # this developer's already UTF-8-enabled machine.
        module = command.index('-m')
        env = dict(os.environ, LANG='C', LC_ALL='C', PYTHONUTF8='0')
        env.pop('PYTHONIOENCODING', None)
        result = subprocess.run(
            [*command[:module], '-c', 'import sys; print(sys.flags.utf8_mode)'],
            env=env, capture_output=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), b'1', 'Compiler would freeze ASCII mode')

    def test_windows_compiler_freezes_utf8_without_host_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for console in ('force', 'disable'):
                with self.subTest(console=console):
                    command = build_exe.nuitka_command(
                        sys.executable, root/'entry.py', root/'out', root/'report.xml',
                        console_mode=console,
                    )
                    self.assert_compiler_uses_utf8(command)

    def test_mac_compiler_freezes_utf8_mode(self):
        commands = []

        class StopBeforeCompilation(Exception):
            pass

        def capture(command, **kwargs):
            commands.append(command)
            raise StopBeforeCompilation

        with tempfile.TemporaryDirectory() as temp, patch.object(
            build_mac_app, 'ROOT', Path(temp)
        ), patch.object(build_mac_app.sys, 'platform', 'darwin'), patch.object(
            build_mac_app.platform, 'machine', return_value='arm64'
        ), patch.object(build_mac_app.metadata, 'version', return_value='4.2.1'), patch.object(
            build_mac_app, 'source_identity', return_value='a'*40
        ), patch.object(build_mac_app, 'run', side_effect=capture):
            with self.assertRaises(StopBeforeCompilation):
                build_mac_app.prepare('7'*40)
        self.assertEqual(len(commands), 1)
        self.assert_compiler_uses_utf8(commands[0])


if __name__ == '__main__':
    unittest.main()
