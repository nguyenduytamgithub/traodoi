"""Run proactive-turn regression with actual EXE commands on disposable homes."""
from pathlib import Path
import json
import subprocess
import sys
import unittest

import test_proactive_compose as regression
from test_session_fixture import session_args
from traodoi_exe import verify_runtime


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit('Pass one absolute path to TraoDoi.exe')
    exe = Path(sys.argv[1]).resolve(strict=True)
    manifest = verify_runtime(exe.parent)

    class CompiledComposeTests(regression.ProactiveComposeTests):
        def program(self):
            return [str(exe)]

        def run_cli(self, *args, success=True):
            args = session_args(self.home, args)
            result = subprocess.run([*self.program(), '--home', str(self.home), *args],
                                    cwd=self.home, env=self.env, capture_output=True,
                                    text=True, encoding='utf-8', timeout=30)
            self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
            result.stdout += result.stderr
            return result

    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CompiledComposeTests))
    print(json.dumps(dict(version=manifest['version'], build_id=manifest['build_id'],
                         tests=result.testsRun, passed=result.wasSuccessful(),
                         limits='Isolated EXE/protocol evidence; not a live Desktop AI conversation.')))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
