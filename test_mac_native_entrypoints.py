"""Native bundle commands must not call an absent Python alias or source file."""
import argparse
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import traodoi
import traodoi_exe
import traodoi_mac_autostart as helper
import traodoi_version


class NativeEntryTests(unittest.TestCase):
    executable = str(Path.cwd() / "fixture/ClaudeGPT - MÃI LÀ ANH EM.app/Contents/MacOS/TraoDoi")

    def test_extensionless_compiled_join_keeps_native_prefix_and_delivery(self):
        output = io.StringIO()

        def core(argv, **kwargs):
            self.assertEqual([self.executable], kwargs["command_prefix"])
            kwargs["output_writer"]("snapshot-output\n")
            return 0

        with patch.dict(traodoi_exe.__dict__, {"__compiled__": object()}), patch.object(
                sys, "argv", [self.executable]), patch.object(
                traodoi, "main", side_effect=core), patch.object(sys, "stderr", output):
            self.assertEqual(0, traodoi_exe.main(["--home", "H", "join", "--as", "codex"]))
        self.assertEqual("snapshot-output\n", output.getvalue())

    def test_compiled_prefix_is_not_guessed_from_file_extension(self):
        with patch.dict(traodoi.__dict__, {"__compiled__": object()}), patch.object(
                sys, "argv", [self.executable]):
            self.assertEqual([self.executable], traodoi._reply_command_prefix(argparse.Namespace()))
        with patch.object(sys, "argv", ["uncompiled-test.exe"]):
            self.assertEqual([sys.executable, os.path.abspath(traodoi.__file__)],
                             traodoi._reply_command_prefix(argparse.Namespace()))

    def test_helper_uses_native_entrypoint_and_keeps_json_off_command_line(self):
        calls = []

        def child(command, **kwargs):
            calls.append((command, kwargs))
            return argparse.Namespace(returncode=0, stdout=b'{"status":"manual"}')

        with patch.dict(helper.__dict__, {"__compiled__": object()}), patch.object(
                sys, "argv", [self.executable]):
            self.assertEqual("manual", helper.run_helper({"mode": "open"}, runner=child)["status"])
        command, kwargs = calls[0]
        self.assertEqual([self.executable, "--mac-autostart-helper"], command)
        self.assertIn("TRAODOI_AUTOSTART_PARAMS", kwargs["env"])
        self.assertNotIn("CODEX_THREAD_ID", kwargs["env"])

    def test_native_helper_dispatch_preserves_result_exit_code(self):
        with patch.object(helper, "helper_main", return_value=0, create=True) as entry:
            self.assertEqual(0, traodoi_exe.main(["--mac-autostart-helper"]))
        entry.assert_called_once_with()

    def test_compiled_owner_checks_native_argv_and_exact_home(self):
        home = str(Path.cwd() / 'fixture/home with spaces')
        command = [self.executable, '--home', home, 'view', '--project', '/Project A']
        with patch.dict(traodoi.__dict__, {'__compiled__': object()}), patch.object(
                sys, 'argv', [self.executable]), patch.object(traodoi, 'BUS', home):
            self.assertTrue(traodoi._owner_runs_this_view(command))
            self.assertFalse(traodoi._owner_runs_this_view(command[:2] + ['wrong home'] + command[3:]))
            self.assertFalse(traodoi._owner_runs_this_view(command + ['extra']))
            self.assertFalse(traodoi._owner_runs_this_view(' '.join(command)))

    def test_compiled_mac_owner_uses_kernel_argv_not_ambiguous_ps_text(self):
        with patch.dict(traodoi.__dict__, {'__compiled__': object()}), patch.object(
                sys, 'platform', 'darwin'), patch('traodoi_mac_install_session.MacBackend') as backend:
            backend.return_value.raw_command.return_value = [self.executable, '--home', 'H', 'view']
            self.assertEqual(traodoi.process_command(27), [self.executable, '--home', 'H', 'view'])
        backend.return_value.raw_command.assert_called_once_with(27)

    def test_mac_version_uses_signed_bundle_metadata_instead_of_python_alias(self):
        with tempfile.TemporaryDirectory() as temporary:
            bundle = Path(temporary) / 'Ứng dụng.app'
            executable = bundle / 'Contents/MacOS/TraoDoi'
            info = bundle / 'Contents/Resources/traodoi-build.json'
            info.parent.mkdir(parents=True)
            info.write_text(json.dumps({'product': 'TraoDoi', 'version': traodoi_version.VERSION,
                                        'build_id': 'a'*24}), encoding='utf-8')
            with patch.dict(traodoi_version.__dict__, {'__compiled__': object()}), patch.object(
                    sys, 'platform', 'darwin'), patch.object(sys, 'argv', [str(executable)]):
                self.assertEqual(traodoi_version.release_info()['build_id'], 'a'*24)


if __name__ == "__main__":
    unittest.main()
