"""Run frozen iterative execution/review commands against a verified EXE."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_iterative_review_commands as regression
from traodoi_exe import verify_runtime


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit('Pass one absolute path to TraoDoi.exe')
    exe = Path(sys.argv[1]).resolve(strict=True)
    manifest = verify_runtime(exe.parent)

    class CompiledIterativeTests(regression.IterativeCommandTests):
        def program(self):
            return [str(exe)]

        def run_cli(self, *args, success=True):
            result = subprocess.run([str(exe), '--home', str(self.home), *args],
                cwd=self.home, env=self.env, capture_output=True, text=True,
                encoding='utf-8', timeout=30)
            if success != (result.returncode == 0):
                self.fail(result.stdout + result.stderr)
            result.stdout += result.stderr
            return result

    # These two tests exercise source-only GUI/output callbacks, not EXE commands.
    source_only = {'test_gui_chot_enables_review_policy_with_preserved_body',
                   'test_failed_output_does_not_consume_rework_authority',
                   'test_unfinished_execution_is_visible_after_cursor_consumption'}
    names = unittest.defaultTestLoader.getTestCaseNames(CompiledIterativeTests)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(
        CompiledIterativeTests(name) for name in names if name not in source_only))
    print(json.dumps(dict(version=manifest['version'], build_id=manifest['build_id'],
        tests=result.testsRun, passed=result.wasSuccessful(),
        limits='Actual EXE/generated launchers on disposable fixtures; no Desktop AI conduct claim.')))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
