"""Run the real executable through pipes without locale/PYTHON* overrides.

Only disposable protocol fixtures are used. No real agent session, GUI,
listener, installation or native acceptance is simulated by a PASS here.
"""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import unittest

from accept_111_exe import Acceptance111, BODY, metadata, sha256, write_json


class Utf8Acceptance(Acceptance111):
    locale_mode = 'unset'

    def setUp(self):
        super().setUp()
        self.env = {k: v for k, v in self.env.items()
                    if not k.startswith(('PYTHON', 'LC_')) and k != 'LANG'}
        if self.locale_mode == 'C':
            self.env.update(LANG='C', LC_ALL='C')
        user = self.root/'user'
        user.mkdir()
        self.env.update(HOME=str(user), USERPROFILE=str(user))

    def invoke(self, argv, *, success=True, label='cli', input_bytes=None):
        self.serial += 1
        stem = self.root/(f'{self.serial:03d}-' + label)
        write_json(stem.with_suffix('.argv.json'), argv)
        result = subprocess.run(
            argv, cwd=self.root, env=self.env, input=input_bytes,
            capture_output=True, timeout=60, shell=isinstance(argv, str),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.last_result = result
        stem.with_suffix('.stdout').write_bytes(result.stdout)
        stem.with_suffix('.stderr').write_bytes(result.stderr)
        output = result.stdout.decode('utf-8') + result.stderr.decode('utf-8')
        self.runs.append(dict(test=self._testMethodName, locale=self.locale_mode,
                              label=stem.name, exit=result.returncode))
        self.assertEqual(result.returncode == 0, success, output)
        return output

    def generated(self, flags, key, body=BODY):
        command = flags[key]
        if os.name != 'nt':
            self.assertEqual(shlex.split(command)[0], self.command_prefix[0])
        path_key = 'TRAODOI_REPLY_FILE' if key == 'TRAODOI_POST_COMMAND' else key.replace('_COMMAND', '_FILE')
        target = Path(flags[path_key])
        self.assertTrue(target.resolve().is_relative_to(self.home.resolve()))
        target.write_text(body, encoding='utf-8')
        # Execute the generated shell text unchanged once, including its frozen
        # snapshot. Never decode, repair a path, or retry an uncertain send.
        argv = (['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command]
                if os.name == 'nt' else ['/bin/sh', '-c', command])
        return self.invoke(argv, label='generated')

    def test_help(self):
        self.cli('--help')
        self.assertNotIn(b'UnicodeEncodeError', self.last_result.stderr)

    def test_hook_reads_utf8_input_and_emits_real_context(self):
        project = self.root/'Tờ rơi sản phẩm mới'
        project.mkdir()
        payload = dict(hook_event_name='UserPromptSubmit', cwd=str(project),
                       session_id='disposable-utf8-session', prompt='Xin chào Việt Nam')
        self.invoke([*self.command_prefix, '--home', str(self.home), 'hook'],
                    input_bytes=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                    label='hook-utf8-input')
        # Hooks deliberately exit zero on errors; require actual output, not
        # merely exit zero. With no transcript this must be the unknown-origin
        # context and must neither bind a real session nor create a listener.
        self.assertTrue(self.last_result.stdout, 'Hook swallowed its encoding error and emitted no context')
        body = json.loads(self.last_result.stdout)
        context = body['hookSpecificOutput']
        self.assertEqual(context['hookEventName'], 'UserPromptSubmit')
        self.assertIn('chưa xác minh', context['additionalContext'])
        self.assertFalse((self.home/'bindings.json').exists())

    def test_join_and_untouched_generated_post(self):
        project, thread, _ = self.fixture('post')
        text = 'Kiểm đường dẫn và nội dung: Đặng Thị Ánh — Việt Nam.'
        self.cli('post', thread, '--from', 'user', '--text', text)
        flags = self.join(project)
        self.assertEqual(flags['USER_REPLY_DUE'], 'YES')
        result = self.generated(flags, 'TRAODOI_POST_COMMAND', body=text)
        self.assertIn('TRAODOI_POST_SAVED', result)
        event = self.events(thread)[-1]
        self.assertEqual(event['from'], 'codex')
        self.assertEqual(event['text'], text)

    def test_untouched_generated_legacy_report(self):
        project, thread, _ = self.fixture('report', decision=True, enhanced=False)
        flags = self.join(project)
        result = self.generated(flags, 'TRAODOI_REPORT_COMMAND')
        self.assertIn('TRAODOI_REPORT_SAVED', result)
        event = self.events(thread)[-1]
        self.assertEqual(event['from'], 'codex')
        self.assertEqual(event['status'], 'done')
        self.assertEqual(event['text'], BODY)

    def test_stop_wake_and_untouched_join(self):
        project, thread, _ = self.fixture('wake')
        text = 'Tin chưa đọc cho lượt đánh thức: Đặng Thị Ánh.'
        self.cli('post', thread, '--from', 'user', '--text', text)
        payload = dict(hook_event_name='Stop', cwd=str(project),
                       session_id='wake-claude', stop_hook_active=False)
        self.invoke([*self.command_prefix, '--home', str(self.home), 'hook', '--timeout', '0.05'],
                    input_bytes=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                    success=False, label='bounded-stop-wake')
        self.assertEqual(self.last_result.returncode, 2)
        stderr = self.last_result.stderr.decode('utf-8')
        self.assertNotIn('TRAODOI_HOOK_ERROR', stderr)
        lines = [line for line in stderr.splitlines() if line.startswith('[TRAODOI_WAKE]')]
        self.assertEqual(len(lines), 1, stderr)
        command = lines[0].split(' Run: ', 1)[1]
        if os.name != 'nt':
            self.assertEqual(shlex.split(command)[0], self.command_prefix[0])
        # The legacy Windows Stop bubble prints a cmd-style quoted executable,
        # unlike the EncodedCommand metadata above. Use its native shell without
        # adding '&', decoding or repairing the generated text.
        argv = command if os.name == 'nt' else ['/bin/sh', '-c', command]
        output = self.invoke(argv, label='wake-generated-join')
        self.assertEqual(metadata(output)['USER_REPLY_DUE'], 'YES')
        self.assertIn(text, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    if os.name != 'nt' and 'MÃI LÀ' not in str(exe):
        parser.error('Mac acceptance requires the actual Unicode application path containing MÃI LÀ')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    runs = []
    results = []
    names = ['test_help', 'test_hook_reads_utf8_input_and_emits_real_context',
             'test_join_and_untouched_generated_post', 'test_untouched_generated_legacy_report',
             'test_stop_wake_and_untouched_join']
    for mode in ('unset', 'C'):
        root = output/('Tờ rơi-' + mode)
        root.mkdir()
        Utf8Acceptance.command_prefix = [str(exe)]
        Utf8Acceptance.output_root = root
        Utf8Acceptance.runs = runs
        Utf8Acceptance.locale_mode = mode
        suite = unittest.TestSuite(Utf8Acceptance(name) for name in names)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        results.append(result.wasSuccessful())
    receipt = dict(status='pass' if all(results) else 'fail', executable=str(exe),
                   executable_sha256=sha256(exe), runs=runs,
                   environment='No PYTHON* or locale overrides; repeated with LANG=LC_ALL=C',
                   limits='Isolated actual CLI/hook and bounded Stop stdout/stderr, generated JOIN/POST/report; not GUI/N/native cold wake/install acceptance')
    write_json(output/'receipt.json', receipt)
    return 0 if all(results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
