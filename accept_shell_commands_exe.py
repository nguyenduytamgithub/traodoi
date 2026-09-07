"""Verify an isolated compiled runtime's actual commands in both Windows shells.

Usage: python accept_shell_commands_exe.py <absolute path to TraoDoi.exe>
Never installs, launches the GUI, joins sessions, or uses the live TraoDoi home.
"""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from test_command_transport import GIT_BASH, ShellTransportMixin


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("Pass exactly one absolute path to TraoDoi.exe")
    if os.name != "nt" or not GIT_BASH.is_file():
        raise SystemExit("Windows and Git Bash are required; acceptance cannot be skipped")
    exe = Path(sys.argv[1]).resolve(strict=True)
    verified = subprocess.run(
        [str(exe), "--exe-verify-runtime", str(exe.parent)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    if verified.returncode:
        raise SystemExit("Runtime manifest verification failed:\n" + verified.stdout + verified.stderr)
    print("Runtime manifest verified:", exe)

    class CompiledCommandTransportTests(ShellTransportMixin, unittest.TestCase):
        command_prefix = [str(exe)]

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CompiledCommandTransportTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
