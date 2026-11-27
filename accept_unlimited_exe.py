"""Run the owner-controlled Discussion regression against a verified EXE."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_discussion_unlimited as regression
import test_round_limits_removed as legacy_regression
from test_session_fixture import session_args
from traodoi_exe import verify_runtime


def main():
    if len(sys.argv)!=2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit('Pass one absolute path to TraoDoi.exe')
    exe=Path(sys.argv[1]).resolve(strict=True)
    manifest=verify_runtime(exe.parent)

    class CompiledCli:
        def program(self):
            return [str(exe)]

        def run_cli(self,*args,success=True):
            args=session_args(self.home,args)
            result=subprocess.run([str(exe),'--home',str(self.home),*args],cwd=self.home,
                env=self.env,capture_output=True,text=True,encoding='utf-8',timeout=30)
            if success != (result.returncode==0):
                self.fail(result.stdout+result.stderr)
            result.stdout+=result.stderr
            return result

    class CompiledUnlimitedTests(CompiledCli, regression.UnlimitedDiscussionTests):
        pass

    class CompiledLegacyTests(CompiledCli, legacy_regression.RoundLimitRemovalTests):
        pass

    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case)
        for case in (CompiledUnlimitedTests, CompiledLegacyTests))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    print(json.dumps(dict(version=manifest['version'],build_id=manifest['build_id'],
        tests=result.testsRun,passed=result.wasSuccessful(),
        limits='Actual EXE and generated launchers on disposable fixtures; no Desktop live-dialogue claim.')))
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__': raise SystemExit(main())
