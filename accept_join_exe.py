"""Validate join delivery on a Windows runtime using disposable homes only."""
import argparse
import json
from pathlib import Path
import subprocess
import unittest

from test_join_reply_state import JoinReplyStateTests, metadata
from test_session_fixture import session_args
from traodoi_exe import verify_runtime


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args(argv)
    executable = args.exe.resolve(strict=True)
    manifest = verify_runtime(executable.parent)
    if executable.name != 'TraoDoi.exe':
        parser.error('Use the verified TraoDoi.exe CLI launcher')
    observations = []

    class CompiledJoinTests(JoinReplyStateTests):
        def cli_prefix(self):
            return [str(executable)]

        def run_cli(self, *command_args, success=True):
            command_args = session_args(self.home, command_args)
            result = subprocess.run([str(executable), '--home', str(self.home), *command_args],
                cwd=self.home, env=self.env, capture_output=True,
                text=True, encoding='utf-8', timeout=30)
            observations.append(dict(test=self.id(), command=command_args[0],
                exit_code=result.returncode, stdout_chars=len(result.stdout),
                stderr_chars=len(result.stderr)))
            if success and result.returncode:
                self.fail(result.stdout + result.stderr)
            if not success and not result.returncode:
                self.fail('Command should fail')
            result.stdout += result.stderr
            return result

        def test_discarding_stderr_hides_commands_without_clearing_debt(self):
            self.new_thread()
            command = [str(executable), '--home', str(self.home), 'join', '--as', 'claude',
                       '--project', str(self.home), '--session', 'claude-1']
            normal = subprocess.run(command, cwd=self.home, env=self.env,
                capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(0, normal.returncode)
            self.assertEqual('', normal.stdout)
            self.assertEqual('YES', metadata(normal.stderr)['USER_REPLY_DUE'])
            discarded = subprocess.run(command, cwd=self.home, env=self.env,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding='utf-8', timeout=30)
            self.assertEqual(0, discarded.returncode)
            self.assertEqual('', discarded.stdout)
            merged = subprocess.run(command, cwd=self.home, env=self.env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', timeout=30)
            self.assertEqual(0, merged.returncode)
            self.assertEqual('YES', metadata(merged.stdout)['USER_REPLY_DUE'])
            self.assertEqual(metadata(normal.stderr)['TRAODOI_POST_COMMAND'],
                             metadata(merged.stdout)['TRAODOI_POST_COMMAND'])
            observations.append(dict(test=self.id(), normal_stdout_chars=len(normal.stdout),
                normal_stderr_chars=len(normal.stderr), discarded_stdout_chars=len(discarded.stdout),
                merged_chars=len(merged.stdout), same_frozen_command=True))

    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CompiledJoinTests))
    args.report.write_text(json.dumps(dict(passed=result.wasSuccessful(), tests=result.testsRun,
        runtime={key: manifest[key] for key in ('version', 'build_id')},
        observations=observations), indent=2)+'\n', encoding='utf-8')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
