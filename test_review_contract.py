"""Isolated artifact contract checks; all byte/git fixtures are disposable."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

if importlib.util.find_spec('traodoi_review_contract') is None:
    contract = None
else:
    import traodoi_review_contract as contract


class ReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(contract, 'review artifact contract helper is missing')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Artifacts are recorded by real path; macOS TMPDIR sits under the
        # /var -> /private/var system link, so the fixture uses that spelling.
        self.root = Path(self.temp.name).resolve()
        self.file = self.root / 'artifact.txt'
        self.file.write_bytes(b'hello')
        self.artifact = {'type': 'files', 'files': [{
            'path': str(self.file),
            'sha256': '2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824',
        }]}
        self.evidence = [{
            'version': 1, 'name': 'checks.txt', 'path': 'attachments/evidence/checks.txt',
            'size': 5, 'sha256': '2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824',
            'media_type': 'text/plain',
        }]

    def execute(self, artifacts=None, **kwargs):
        submission = {'artifacts': {'codex': self.artifact} if artifacts is None else artifacts}
        submission.update(kwargs)
        return contract.validate_submission(submission, agent='codex', role='execution', status='done')

    def review(self, submission=None, **kwargs):
        args = dict(agent='claude', role='review', status='done', verdict='pass',
                    executions={'codex': {'artifacts': {'codex': self.artifact}, 'status': 'done'}},
                    attachments=self.evidence)
        args.update(kwargs)
        return contract.validate_submission(submission or {
            'artifacts': {'codex': self.artifact}, 'verification_level': 'co_lap'}, **args)

    def test_execution_requires_own_artifact(self):
        with self.assertRaises(contract.ReviewContractError):
            contract.validate_submission({}, agent='codex', role='execution', status='done')
        for value in ({}, {'claude': self.artifact}, {'claude': self.artifact, 'codex': self.artifact}):
            with self.subTest(value=value), self.assertRaises(contract.ReviewContractError):
                self.execute(value)

    def test_execution_records_normalized_artifact_and_digest(self):
        result = self.execute()
        self.assertEqual(result['artifacts'], {'codex': self.artifact})
        self.assertEqual(len(result['artifact_digest']), 64)
        self.assertEqual(result['verification_level'], 'nguon')

    def test_file_verification_catches_changed_and_missing_bytes(self):
        self.assertEqual(contract.verify_artifact(self.artifact), self.artifact)
        self.file.write_bytes(b'changed')
        with self.assertRaises(contract.ReviewContractError):
            contract.verify_artifact(self.artifact)
        self.file.unlink()
        with self.assertRaises(contract.ReviewContractError):
            contract.verify_artifact(self.artifact)

    def test_file_descriptor_rejects_relative_duplicate_empty_and_invalid_hash(self):
        for files in ([], [{'path': 'relative.txt', 'sha256': 'a' * 64}],
                      self.artifact['files'] * 2,
                      [{'path': str(self.file), 'sha256': 'a' * 63}]):
            with self.subTest(files=files), self.assertRaises(contract.ReviewContractError):
                contract.normalize_artifact({'type': 'files', 'files': files})

    def test_files_normalize_stably_without_mutating_input(self):
        original = {'type': 'files', 'files': [
            {'path': str(self.root / 'z'), 'sha256': 'b' * 64},
            {'path': str(self.root / 'a'), 'sha256': 'a' * 64}]}
        result = contract.normalize_artifact(original)
        self.assertEqual([Path(item['path']).name for item in result['files']], ['a', 'z'])
        self.assertEqual(Path(original['files'][0]['path']).name, 'z')

    def test_digest_uses_canonical_artifacts_and_executor_identity(self):
        expected_json = json.dumps({'codex': self.artifact}, sort_keys=True,
                                   separators=(',', ':'), ensure_ascii=False)
        self.assertEqual(contract.artifact_digest({'codex': self.artifact}),
                         hashlib.sha256(expected_json.encode('utf-8')).hexdigest())
        self.assertNotEqual(contract.artifact_digest({'codex': self.artifact}),
                            contract.artifact_digest({'claude': self.artifact}))

    def test_review_requires_all_current_cycle_executor_artifacts(self):
        executions = {'codex': {'status': 'done', 'artifacts': {'codex': self.artifact}},
                      'claude': {'status': 'done', 'artifacts': {'claude': self.artifact}}}
        with self.assertRaises(contract.ReviewContractError):
            self.review(executions=executions)
        complete = {'codex': self.artifact, 'claude': self.artifact}
        self.assertEqual(self.review({'artifacts': complete, 'verification_level': 'co_lap'},
                                     executions=executions)['artifacts'], complete)

    def test_review_rejects_changed_descriptor_even_if_bytes_are_valid(self):
        other = self.root / 'other.txt'
        other.write_bytes(b'hello')
        altered = {'type': 'files', 'files': [{**self.artifact['files'][0], 'path': str(other)}]}
        with self.assertRaises(contract.ReviewContractError):
            self.review({'artifacts': {'codex': altered}, 'verification_level': 'co_lap'})

    def test_pass_rehashes_current_artifact(self):
        self.file.write_bytes(b'changed after execution')
        with self.assertRaises(contract.ReviewContractError):
            self.review()

    def test_pass_requires_evidence_record(self):
        for attachments in ((), ['checks.txt'], [{}], self.evidence * 11):
            with self.subTest(attachments=attachments), self.assertRaises(contract.ReviewContractError):
                self.review(attachments=attachments)

    def test_review_level_must_be_explicit_and_supported(self):
        for level in (None, '', 'mock', False, 1):
            with self.subTest(level=level), self.assertRaises(contract.ReviewContractError):
                self.review({'artifacts': {'codex': self.artifact}, 'verification_level': level})
        for level, label in [('nguon', 'nguồn'), ('co_lap', 'cô lập'),
                             ('runtime', 'runtime'), ('da_cai', 'đã cài')]:
            with self.subTest(level=level):
                self.assertEqual(self.review({'artifacts': {'codex': self.artifact},
                                              'verification_level': level})['verification_level'], level)
                self.assertEqual(contract.level_label(level), label)
        with self.assertRaises(contract.ReviewContractError):
            contract.level_label('invented')

    def test_changes_and_needs_user_can_report_unavailable_artifact(self):
        self.file.unlink()
        for status, verdict in [('done', 'changes_requested'), ('needs_user', 'needs_user')]:
            with self.subTest(verdict=verdict):
                self.assertEqual(self.review(status=status, verdict=verdict, attachments=())['artifacts'],
                                 {'codex': self.artifact})

    def test_needs_user_execution_may_lack_unfinished_artifact(self):
        result = contract.validate_submission({}, agent='codex', role='execution', status='needs_user')
        self.assertEqual(result['artifacts'], {})

    def test_expected_artifacts_rejects_partial_or_wrong_executor_reports(self):
        for executions in ({}, {'codex': {}}, {'codex': {'status': 'done', 'artifacts': {'claude': self.artifact}}},
                           {'codex': {'status': 'needs_user', 'artifacts': {'codex': self.artifact}}}):
            with self.subTest(executions=executions), self.assertRaises(contract.ReviewContractError):
                contract.expected_artifacts(executions)

    def test_unknown_fields_and_invalid_roles_fail_closed(self):
        for value in (None, [], {'type': 'git', 'path': str(self.root), 'commit': 'a' * 40, 'clean': False},
                      {**self.artifact, 'ignored_dirty_files': ['other.py']}):
            with self.subTest(value=value), self.assertRaises(contract.ReviewContractError):
                contract.normalize_artifact(value)
        for kwargs in ({'agent': 'user'}, {'role': 'other'}, {'status': 'complete'}, {'verdict': 'pass'}):
            args = {'agent': 'codex', 'role': 'execution', 'status': 'done', **kwargs}
            with self.subTest(args=args), self.assertRaises(contract.ReviewContractError):
                contract.validate_submission({'artifacts': {'codex': self.artifact}}, **args)

    def test_malformed_agent_is_a_contract_error(self):
        for agent in ([], {}, None, 7):
            with self.subTest(agent=agent), self.assertRaises(contract.ReviewContractError):
                contract.validate_submission({'artifacts': {'codex': self.artifact}},
                                             agent=agent, role='execution', status='done')

    def git(self, *args):
        result = subprocess.run(['git', '-C', str(self.root), *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_git_artifact_verification_suppresses_the_windows_console(self):
        no_window = 0x08000000
        with mock.patch.object(contract.subprocess, 'CREATE_NO_WINDOW', no_window, create=True):
            with mock.patch.object(contract.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 0, stdout='HEAD\n')
                self.assertEqual(contract._git(str(self.root), 'rev-parse', 'HEAD'), 'HEAD')
        self.assertEqual(run.call_args.kwargs.get('creationflags'), no_window)

    def test_git_verification_checks_exact_head_and_all_untracked_content(self):
        self.git('init', '-q')
        self.git('add', 'artifact.txt')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
        descriptor = {'type': 'git', 'path': str(self.root), 'commit': self.git('rev-parse', 'HEAD'), 'clean': True}
        self.assertEqual(contract.verify_artifact(descriptor), descriptor)
        with self.assertRaises(contract.ReviewContractError):
            contract.verify_artifact({**descriptor, 'commit': '0' * 40})
        (self.root / 'untracked.txt').write_text('not silently omitted', encoding='utf-8')
        with self.assertRaises(contract.ReviewContractError):
            contract.verify_artifact(descriptor)

    def assert_hidden_index_flag_rejected(self, flag, expected_tag):
        self.git('init', '-q')
        self.git('add', 'artifact.txt')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
        descriptor = {'type': 'git', 'path': str(self.root),
                      'commit': self.git('rev-parse', 'HEAD'), 'clean': True}
        self.git('update-index', flag, 'artifact.txt')
        self.assertEqual(self.git('ls-files', '-v'), expected_tag + ' artifact.txt')
        with self.subTest(path='clean-but-hidden'), self.assertRaises(contract.ReviewContractError):
            contract.verify_artifact(descriptor)
        self.file.write_bytes(b'altered hidden content')
        # Reproduce the actual Git contract: porcelain conceals these changes.
        self.assertEqual(self.git('status', '--porcelain=v1', '--untracked-files=all'), '')
        before_index = (self.root / '.git' / 'index').read_bytes()
        for path, check in (
            ('direct', lambda: contract.verify_artifact(descriptor)),
            ('execution-done', lambda: self.execute({'codex': descriptor})),
            ('review-pass', lambda: contract.validate_submission(
                {'artifacts': {'codex': descriptor}, 'verification_level': 'nguon'},
                agent='claude', role='review', status='done', verdict='pass',
                executions={'codex': {'status': 'done', 'artifacts': {'codex': descriptor}}},
                attachments=self.evidence)),
        ):
            with self.subTest(path=path), self.assertRaises(contract.ReviewContractError):
                check()
        self.assertEqual((self.root / '.git' / 'index').read_bytes(), before_index)
        self.assertEqual(self.git('ls-files', '-v'), expected_tag + ' artifact.txt')
        self.assertEqual(self.file.read_bytes(), b'altered hidden content')

    def test_git_assume_unchanged_is_rejected_without_changing_index(self):
        self.assert_hidden_index_flag_rejected('--assume-unchanged', 'h')

    def test_git_skip_worktree_is_rejected_without_changing_index(self):
        self.assert_hidden_index_flag_rejected('--skip-worktree', 'S')


if __name__ == '__main__':
    unittest.main()
