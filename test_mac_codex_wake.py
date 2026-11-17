"""Queue completion ordering with real children; OS wake is the external seam."""
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import traodoi_bridge as bridge
import traodoi_codex_queue as transport


class MacCodexWakeTests(unittest.TestCase):
    SID = '11111111-2222-4333-8444-555555555555'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / 'project'
        self.project.mkdir()
        self.paths = bridge.RuntimePaths(self.root / 'home')
        bridge.touch_app(self.paths, self.project, 'work', pid=os.getpid())
        bridge.bind_session(self.paths, 'codex', self.project, self.SID)
        bridge.append_jsonl(self.paths.home / 'threads/work.jsonl',
                            dict(kind='message', **{'from': 'user'}, text='Fixture only'))
        self.app = self.root / 'ChatGPT.app'
        self.binary = self.app / 'Contents/MacOS/ChatGPT'
        self.binary.parent.mkdir(parents=True)
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': 'com.openai.codex',
            'CFBundleExecutable': 'ChatGPT',
            'CFBundleShortVersionString': '26.1016.62342'}))
        self.opened = threading.Event()
        self.calls = []
        self.children = []
        self.observers = []
        self.addCleanup(self.close_children)

    def close_children(self):
        for child in self.children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=5)
        for observer in self.observers:
            observer.join(timeout=5)
            self.assertFalse(observer.is_alive(), 'Completion observer leaked')

    def track_thread(self, *args, **kwargs):
        observer = self.real_thread(*args, **kwargs)
        self.observers.append(observer)
        return observer

    def os_run(self, command, **kwargs):
        self.calls.append(command)
        if command[0] == '/bin/ps':
            return subprocess.CompletedProcess(command, 0, f'{os.getpid()} {self.binary}\n', '')
        if command[0] == '/usr/bin/open':
            self.opened.set()
            return subprocess.CompletedProcess(command, 0, '', '')
        raise AssertionError(f'Unexpected OS action: {command}')

    def spawn_queue(self, command, **kwargs):
        self.queue_command = command
        child = subprocess.Popen([sys.executable, '-c',
            'import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); '
            'exec("while not p.exists():\\n time.sleep(.01)"); sys.exit(0)',
            str(self.root / 'release')], **kwargs)
        self.children.append(child)
        return child

    def test_real_queue_success_wakes_in_background_once_after_exit(self):
        # Removing the post-completion wake, firing it before queue exit, or
        # repeating it on the next GUI tick must all fail this regression.
        host_sys = types.SimpleNamespace(**vars(sys))
        self.real_thread = threading.Thread
        with mock.patch.object(bridge, 'sys', host_sys), mock.patch.object(sys, 'platform', 'darwin'), mock.patch.object(
                subprocess, 'run', side_effect=self.os_run), mock.patch.object(threading, 'Thread', side_effect=self.track_thread):
            started = time.monotonic()
            result = bridge.queue_codex_once(self.paths, self.project,
                executable='fixture-cli', runner=self.spawn_queue)
            self.assertEqual('QUEUED', result.status)
            self.assertLess(time.monotonic() - started, 1)
            self.assertFalse(self.opened.wait(.1), 'Wake ran before queue committed')
            (self.root / 'release').touch()
            self.children[0].wait(timeout=5)
            self.assertTrue(self.opened.wait(2), 'Successful Mac queue never requested background resume')
            self.observers[0].join(2)
            self.assertFalse(self.observers[0].is_alive())
            bridge.queue_codex_once(self.paths, self.project, executable='fixture-cli',
                runner=lambda *a, **k: self.fail('Queue repeated'))
            opens = [c for c in self.calls if c[0] == '/usr/bin/open']
            self.assertEqual([['/usr/bin/open', '-g', '-a', str(self.app),
                              'codex://threads/wake/' + self.SID]], opens)
            self.assertFalse((self.paths.home / 'cursors/codex.json').exists())

    def native_state(self):
        return {'queue_state': 'finished', 'queue_exit_code': 0, 'native_state': 'pending'}

    def test_failed_or_unknown_queue_never_calls_os_or_changes_exit(self):
        for code in (7, -9, None, False, '0'):
            with self.subTest(code=code):
                child = mock.Mock()
                child.wait.return_value = code
                path = self.root / ('receipt-' + str(code) + '.json')
                state = {'queue_state': 'pending', 'native_state': 'pending'}
                with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')), mock.patch.object(
                        subprocess, 'run', side_effect=AssertionError('Unexpected wake')):
                    transport._observe_queue(child, self.SID, path, state)
                self.assertEqual('skipped', json.loads(path.read_text())['native_state'])
                self.assertEqual(code, child.wait.return_value)

    def test_queue_timeout_is_unknown_and_never_terminates_or_wakes(self):
        child = mock.Mock()
        child.wait.side_effect = subprocess.TimeoutExpired('fixture-cli', 30)
        path = self.root / 'timeout.json'
        with mock.patch.object(subprocess, 'run', side_effect=AssertionError('Unexpected OS action')):
            transport._observe_queue(child, self.SID, path, {'native_state': 'pending'})
        self.assertEqual('unknown', json.loads(path.read_text())['queue_state'])
        child.terminate.assert_not_called()
        child.kill.assert_not_called()

    def test_windows_preserves_child_argv_options_and_creates_no_sidecar(self):
        child = object()
        calls = []
        argv = ['C:\\Program Files\\Codex\\codex.exe', 'queue', '--thread', self.SID,
                '--message', 'Unicode Tiếng Việt $() ` literal']
        def runner(command, **options):
            calls.append((command, options))
            return child
        with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='win32')):
            result = transport.start_codex_queue(argv, home=self.paths.home, attempt={'kind': 'test'},
                runner=runner, stdout=subprocess.DEVNULL, creationflags=123)
        self.assertIs(child, result)
        self.assertEqual([(argv, {'stdout': subprocess.DEVNULL, 'creationflags': 123})], calls)
        self.assertFalse((self.paths.home / 'codex_native_wakes').exists())

    def test_absent_ambiguous_wrong_bundle_and_unverified_version_do_not_open(self):
        original = (self.app / 'Contents/Info.plist').read_bytes()
        cases = [('absent', '', None),
                 ('ambiguous', f'1 {self.binary}\n2 {self.binary}\n', None),
                 ('wrong_bundle', f'1 {self.binary}\n', {'CFBundleIdentifier': 'other.app'}),
                 ('old_version', f'1 {self.binary}\n', {'CFBundleShortVersionString': '26.928.31416'}),
                 ('unknown_version', f'1 {self.binary}\n', {'CFBundleShortVersionString': 'unknown'})]
        for name, stdout, changes in cases:
            with self.subTest(name=name):
                info = plistlib.loads(original)
                info.update(changes or {})
                (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
                def os_run(command, **kwargs):
                    self.assertEqual('/bin/ps', command[0], 'Unsupported app was opened')
                    return subprocess.CompletedProcess(command, 0, stdout, '')
                state = self.native_state()
                with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')), mock.patch.object(subprocess, 'run', side_effect=os_run):
                    transport.request_background_wake(self.SID, self.root / (name + '.json'), state)
                self.assertEqual('skipped', state['native_state'])
        (self.app / 'Contents/Info.plist').write_bytes(original)

    def test_invalid_uuid_and_nonzero_or_replayed_intent_never_call_os(self):
        cases = [('bad?query=1', self.native_state()),
                 (self.SID, {'queue_state': 'finished', 'queue_exit_code': False, 'native_state': 'pending'}),
                 (self.SID, {'queue_state': 'finished', 'queue_exit_code': 7, 'native_state': 'pending'}),
                 (self.SID, {'queue_state': 'finished', 'queue_exit_code': 0, 'native_state': 'intent'})]
        with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')), mock.patch.object(subprocess, 'run', side_effect=AssertionError('Unsafe wake')):
            for sid, state in cases:
                transport.request_background_wake(sid, self.root / 'guard.json', state)

    def test_open_failure_and_timeout_keep_queue_success_and_are_not_retried(self):
        for failure in (9, subprocess.TimeoutExpired('open', 10), OSError('denied')):
            with self.subTest(failure=str(failure)):
                state = self.native_state()
                opened = []
                def os_run(command, **kwargs):
                    if command[0] == '/bin/ps':
                        return subprocess.CompletedProcess(command, 0, f'1 {self.binary}\n', '')
                    opened.append(command)
                    self.assertEqual('intent', json.loads((self.root / 'open.json').read_text())['native_state'])
                    if isinstance(failure, Exception):
                        raise failure
                    return subprocess.CompletedProcess(command, failure, '', 'fixture failure')
                with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')), mock.patch.object(subprocess, 'run', side_effect=os_run):
                    transport.request_background_wake(self.SID, self.root / 'open.json', state)
                    transport.request_background_wake(self.SID, self.root / 'open.json', state)
                self.assertEqual(1, len(opened))
                self.assertEqual(0, state['queue_exit_code'])
                self.assertIn(state['native_state'], ('failed', 'unknown'))

    def test_unknown_runner_preserves_child_and_attempt_cannot_be_requeued(self):
        calls = []
        child = object()
        def runner(*args, **kwargs):
            calls.append(args)
            return child
        with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')):
            args = ['fixture-cli', 'queue', '--thread', self.SID, '--message', 'fixture']
            result = transport.start_codex_queue(args, home=self.paths.home, attempt={'kind': 'same'}, runner=runner)
            self.assertIs(child, result)
            with self.assertRaises(FileExistsError):
                transport.start_codex_queue(args, home=self.paths.home, attempt={'kind': 'same'}, runner=runner)
        self.assertEqual(1, len(calls))

    def test_diagnostic_directory_failure_preserves_original_queue_without_os_action(self):
        (self.paths.home / 'codex_native_wakes').write_text('unrelated obstruction')
        calls = []
        child = object()
        def runner(command, **options):
            calls.append(command)
            return child
        args = ['fixture-cli', 'queue', '--thread', self.SID, '--message', 'fixture']
        with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')), mock.patch.object(
                subprocess, 'run', side_effect=AssertionError('Unexpected native wake')):
            try:
                actual = transport.start_codex_queue(args, home=self.paths.home, attempt={'kind': 'first'}, runner=runner)
            except OSError as error:
                self.fail(f'Diagnostic directory incorrectly blocked queue: {error}')
        self.assertIs(child, actual)
        self.assertEqual([args], calls)

    def test_pending_desktop_updates_keep_background_wake_supported(self):
        info = plistlib.loads((self.app / 'Contents/Info.plist').read_bytes())
        for version in ('26.1029.61003', '26.1103.60933', '26.1106.51428'):
            with self.subTest(version=version):
                info['CFBundleShortVersionString'] = version
                (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
                state = self.native_state()
                with mock.patch.object(transport, 'sys', types.SimpleNamespace(platform='darwin')), mock.patch.object(
                        subprocess, 'run', side_effect=self.os_run):
                    transport.request_background_wake(self.SID, self.root / ('new-' + version + '.json'), state)
                self.assertEqual('finished', state['native_state'])


if __name__ == '__main__':
    unittest.main()
