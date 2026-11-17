"""Real child completion in disposable homes; never queue a native agent."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import traodoi_bridge as bridge
import traodoi_codex_queue as transport


class CodexQueueCompletionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / 'Dự án kiểm'
        self.project.mkdir()
        self.paths = bridge.RuntimePaths(Path(temporary.name) / 'home')
        bridge.touch_app(self.paths, self.project, 'work', pid=os.getpid())
        bridge.bind_session(self.paths, 'codex', self.project, 'codex-test')
        self.message()
        self.children = []
        self.observers = []
        real_thread = transport.threading.Thread

        def track_observer(*args, **kwargs):
            observer = real_thread(*args, **kwargs)
            self.observers.append(observer)
            return observer

        observer_patch = mock.patch.object(transport.threading, 'Thread', side_effect=track_observer)
        observer_patch.start()
        self.addCleanup(observer_patch.stop)
        self.addCleanup(self.close_children)
        self.before = {path: path.read_bytes() for path in
                       (self.paths.app_file(self.project), self.paths.bindings_file)}

    def close_children(self):
        for child in self.children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)
        # On Mac, child exit precedes the background observer's final journal
        # write. Finish both owners before TemporaryDirectory removes its home.
        for observer in self.observers:
            observer.join(timeout=5)
            self.assertFalse(observer.is_alive(), 'Completion observer leaked')

    def message(self):
        bridge.append_jsonl(self.paths.home / 'threads/work.jsonl',
                            dict(kind='message', **{'from': 'user'}, text='Fixture only'))

    def runner(self, code, gate=None):
        def spawn(_command, **options):
            script = ('import pathlib,sys,time; '
                      'gate=pathlib.Path(sys.argv[1]); deadline=time.monotonic()+10; '
                      'exec("while not gate.exists() and time.monotonic()<deadline:\\n time.sleep(0.01)"); '
                      'sys.exit(int(sys.argv[2]))') if gate else 'import sys;sys.exit(int(sys.argv[2]))'
            child = subprocess.Popen([sys.executable, '-c', script, str(gate or '-'), str(code)],
                                     **options)
            self.children.append(child)
            return child
        return spawn

    def queue(self, runner=None):
        return bridge.queue_codex_once(self.paths, self.project, executable='not-native.exe',
                                       runner=runner or self.unexpected_launch)

    def unexpected_launch(self, *_args, **_kwargs):
        raise AssertionError('The same attempted snapshot was sent again')

    def fresh_process_status(self):
        script = ('import sys;import traodoi_bridge as b;from pathlib import Path; '
                  'r=b.queue_codex_once(b.RuntimePaths(Path(sys.argv[1])),sys.argv[2],'
                  'executable="never-launch.exe",'
                  'runner=lambda *a,**k:sys.exit("unexpected resend"));print(r.status)')
        run = subprocess.run([sys.executable, '-B', '-c', script, str(self.paths.home), str(self.project)],
                             cwd=Path(__file__).parent, capture_output=True, text=True, timeout=15)
        self.assertEqual(0, run.returncode, run.stderr)
        return run.stdout.strip()

    def test_exit7_stays_visible_after_tick_and_restart_without_resend(self):
        self.queue(self.runner(7))
        self.children[-1].wait(timeout=10)
        self.assertEqual('WAKE_ERROR', self.queue().status)
        self.assertIn('7', bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual('WAKE_ERROR', self.fresh_process_status())
        self.assertEqual(1, len(self.children))
        self.assertEqual(self.before, {p: p.read_bytes() for p in self.before})
        self.assertFalse((self.paths.home / 'cursors/codex.json').exists())

    def test_exit0_is_not_a_consuming_read(self):
        self.queue(self.runner(0))
        self.children[-1].wait(timeout=10)
        self.assertEqual('IDLE', self.queue().status)
        self.assertEqual('', bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual('IDLE', self.fresh_process_status())
        self.assertNotIn('ĐÃ ĐỌC', bridge.listener_status(self.paths, 'codex', self.project, baseline=0))
        self.assertFalse((self.paths.home / 'cursors/codex.json').exists())

    def test_running_child_does_not_block_tick_and_restart_is_uncertain(self):
        gate = self.paths.home / 'release-child'
        self.queue(self.runner(0, gate))
        self.assertIsNone(self.children[-1].poll())
        self.assertEqual('IDLE', self.queue().status)
        self.assertEqual('WAKE_ERROR', self.fresh_process_status())
        self.assertEqual(1, len(self.children))
        gate.touch()
        self.children[-1].wait(timeout=10)
        self.assertEqual('IDLE', self.queue().status)

    def test_noninteger_poll_does_not_complete_or_corrupt_the_attempt(self):
        class UncertainPoll:
            def __init__(inner, child, invalid):
                inner.child, inner.invalid = child, invalid

            def poll(inner):
                if inner.invalid is not None:
                    invalid, inner.invalid = inner.invalid, None
                    return invalid
                return inner.child.poll()

        for invalid in (object(), False, 0.0, '0'):
            with self.subTest(poll_type=type(invalid).__name__):
                paths = bridge.RuntimePaths(self.paths.home / type(invalid).__name__)
                bridge.touch_app(paths, self.project, 'work', pid=os.getpid())
                bridge.bind_session(paths, 'codex', self.project, 'codex-test')
                bridge.append_jsonl(paths.home / 'threads/work.jsonl',
                                    dict(kind='message', **{'from': 'user'}, text='Fixture only'))
                spawn = self.runner(7)

                def queue(runner=None):
                    return bridge.queue_codex_once(paths, self.project, executable='not-native.exe',
                                                   runner=runner or self.unexpected_launch)

                def uncertain_runner(command, **options):
                    return UncertainPoll(spawn(command, **options), invalid)

                self.assertEqual('QUEUED', queue(uncertain_runner).status)
                self.children[-1].wait(timeout=10)
                path = paths.codex_wake_file(self.project)
                before = path.read_bytes()
                try:
                    result = queue()
                except TypeError as error:
                    self.fail(f'Unknown poll result reached receipt serialization: {error}')
                self.assertEqual('IDLE', result.status)
                self.assertEqual(before, path.read_bytes())
                self.assertEqual('WAKE_ERROR', queue().status)
                self.assertIn('7', bridge.codex_queue_error(paths, self.project))

    def test_spawn_error_is_persisted_without_automatic_restart_retry(self):
        def failed(*_args, **_kwargs):
            raise OSError('fixture spawn denied')
        self.assertEqual('WAKE_ERROR', self.queue(failed).status)
        self.assertEqual((0, 1, 'WAKE_ERROR'), tuple(self.queue()))
        self.assertIn('fixture spawn denied', bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual('WAKE_ERROR', self.fresh_process_status())

    def test_late_exit7_cannot_overwrite_a_new_revision_result(self):
        gate = self.paths.home / 'release-old-child'
        self.queue(self.runner(7, gate))
        old = self.children[-1]
        self.message()
        self.assertEqual('QUEUED', self.queue(self.runner(0)).status)
        self.children[-1].wait(timeout=10)
        gate.touch()
        old.wait(timeout=10)
        self.assertEqual('IDLE', self.queue().status)
        self.assertEqual('', bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual(2, len(self.children))
        self.assertEqual(2, bridge.read_mapping(self.paths.codex_wake_file(self.project))['upto'])

    def test_changed_session_gets_a_fresh_attempt_without_old_failure(self):
        self.queue(self.runner(7))
        self.children[-1].wait(timeout=10)
        self.assertEqual('WAKE_ERROR', self.queue().status)
        bridge.bind_session(self.paths, 'codex', self.project, 'codex-new')
        self.assertEqual('', bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual('QUEUED', self.queue(self.runner(0)).status)
        self.children[-1].wait(timeout=10)
        self.assertEqual('IDLE', self.queue().status)
        self.assertEqual(2, len(self.children))

    def test_gui_error_text_includes_exit_code_but_not_a_read_receipt(self):
        self.queue(self.runner(7))
        self.children[-1].wait(timeout=10)
        self.queue()
        error = bridge.codex_queue_error(self.paths, self.project)
        status = bridge.listener_status(self.paths, 'codex', self.project, baseline=0, wake_error=error)
        self.assertIn('WAKE_ERROR', status)
        self.assertIn('7', status)
        self.assertNotIn('ĐÃ ĐỌC', status)

    def test_corrupt_completion_is_an_error_without_resend_or_gui_exception(self):
        self.queue(self.runner(0))
        self.children[-1].wait(timeout=10)
        self.queue()
        path = self.paths.codex_wake_file(self.project)
        receipt = bridge.read_mapping(path)
        receipt['queue_result']['exit_code'] = True
        bridge.write_mapping_atomic(path, receipt)
        self.assertEqual('WAKE_ERROR', self.queue().status)
        self.assertTrue(bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual(1, len(self.children))

    def test_legacy_attempt_receipt_still_deduplicates_without_claiming_a_read(self):
        bridge.write_mapping_atomic(self.paths.codex_wake_file(self.project), dict(
            version=1, project=bridge.canonical_project(self.project), channel='work', session='codex-test', upto=1))
        self.assertEqual('IDLE', self.queue().status)
        self.assertFalse((self.paths.home / 'cursors/codex.json').exists())

    def test_existing_empty_receipt_fails_closed_after_restart(self):
        self.queue(self.runner(7))
        self.children[-1].wait(timeout=10)
        self.queue()
        self.paths.codex_wake_file(self.project).write_text('{}', encoding='utf-8')
        self.assertEqual('WAKE_ERROR', self.fresh_process_status())
        self.assertTrue(bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual(1, len(self.children))

    def test_switching_work_preserves_late_failed_attempt_across_restart(self):
        gate = self.paths.home / 'release-first-work'
        self.queue(self.runner(7, gate))
        old = self.children[-1]
        bridge.touch_app(self.paths, self.project, 'second', pid=os.getpid())
        bridge.append_jsonl(self.paths.home / 'threads/second.jsonl',
                            dict(kind='message', **{'from': 'user'}, text='Different work fixture'))
        self.queue(self.runner(0))
        self.children[-1].wait(timeout=10)
        gate.touch()
        old.wait(timeout=10)
        self.assertEqual('IDLE', self.queue().status)
        bridge.touch_app(self.paths, self.project, 'work', pid=os.getpid())
        self.assertEqual('WAKE_ERROR', self.fresh_process_status())
        self.assertIn('7', bridge.codex_queue_error(self.paths, self.project))
        self.assertEqual(2, len(self.children))

    def test_missing_v2_history_fails_closed_when_returning_to_previous_work(self):
        self.queue(self.runner(7))
        self.children[-1].wait(timeout=10)
        self.queue()
        bridge.touch_app(self.paths, self.project, 'second', pid=os.getpid())
        bridge.append_jsonl(self.paths.home / 'threads/second.jsonl',
                            dict(kind='message', **{'from': 'user'}, text='Second fixture'))
        self.queue(self.runner(0))
        self.children[-1].wait(timeout=10)
        self.queue()
        path = self.paths.codex_wake_file(self.project)
        receipt = bridge.read_mapping(path)
        receipt.pop('attempts')
        bridge.write_mapping_atomic(path, receipt)
        bridge.touch_app(self.paths, self.project, 'work', pid=os.getpid())
        self.assertEqual('WAKE_ERROR', self.fresh_process_status())
        self.assertEqual(2, len(self.children))


if __name__ == '__main__':
    unittest.main()
