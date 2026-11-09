"""SPEC V6.5 G / NGHIỆM THU 5: wake wording and one Stop reminder per notified snapshot."""
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import test_claude_wake as fixtures
import traodoi
import traodoi_bridge as bridge


class StopReminderTests(unittest.TestCase):
    setUp = fixtures.ClaudeWakeTests.setUp
    append = fixtures.ClaudeWakeTests.append
    hook = fixtures.ClaudeWakeTests.hook

    def read_all(self):
        # What a consuming join does to the message cursor; reports keep their own cursor.
        bridge.write_mapping_atomic(self.home/'cursors'/'claude.json',
            {'work': sum(1 for line in self.path.read_text(encoding='utf-8').splitlines()
                         if json.loads(line).get('kind') in ('message', 'decision'))})

    def report(self):
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'kind': 'report', 'from': 'codex', 'status': 'done',
                'decision_index': 1, 'cycle': 1, 'report_type': 'execution'})+'\n')

    def launch(self):
        from traodoi_owner import OwnerActions
        owner = OwnerActions(traodoi)
        req = owner.prepare(str(self.home), None, 'new', body='Mở phiên', launch_mode='claude')
        with redirect_stdout(io.StringIO()):
            self.assertEqual('preparing', owner.execute(req, confirmation=req['confirmation'])['status'])
        self.assertTrue(traodoi._take_desktop_launch_notification(self.paths, str(self.home), 'session'))
        return req

    def test_wake_starts_with_token_then_unread_notice_without_compose_paragraph(self):
        result, error = self.hook(active=False)
        self.assertEqual(2, result)
        self.assertTrue(error.startswith('[TRAODOI_WAKE] CHƯA ĐỌC: có tin/yêu cầu mở phiên đang chờ; chạy join ngay'))
        self.assertIn(' join --as claude ', error)
        self.assertIn('TRAODOI_AUTONOMY=', error)
        self.assertNotIn('Nếu join không có POST', error)
        self.assertNotIn('Compose command:', error)

    def test_ignored_wake_is_reminded_once_then_never_again_even_after_restart(self):
        self.assertEqual(2, self.hook(active=False)[0])
        result, error = self.hook()
        self.assertEqual(2, result)
        self.assertTrue(error.startswith('[TRAODOI_WAKE] '))
        self.assertIn('chạy join', error)
        self.assertEqual(0, self.hook()[0])
        self.assertEqual(0, self.hook()[0])  # A new process reads the persisted flag.

    def test_everything_consumed_is_not_reminded(self):
        self.assertEqual(2, self.hook(active=False)[0])
        self.read_all()
        self.assertEqual(0, self.hook()[0])

    def test_open_review_in_the_snapshot_is_reminded_once(self):
        self.report()
        events = []
        def pending(snapshot, agent):
            events[:] = snapshot
            return {'report': snapshot[-1]} if agent == 'claude' else None
        with patch.object(bridge, 'review_pending', side_effect=pending):
            self.assertEqual(2, self.hook(active=False)[0])
            self.read_all()
            bridge.write_mapping_atomic(self.home/'cursors'/'claude.json',
                {'work': 1, bridge.report_cursor_key('work'): 1})
            self.assertEqual(2, self.hook()[0])
            self.assertEqual(0, self.hook()[0])

    def test_only_an_unread_peer_report_is_reminded(self):
        self.read_all()
        self.report()
        self.assertEqual(2, self.hook(active=False)[0])
        self.assertEqual(2, self.hook()[0])
        self.assertEqual(0, self.hook()[0])

    def test_unclaimed_launch_is_reminded_once_even_when_messages_are_read(self):
        self.read_all()
        self.launch()
        result, error = self.hook()
        self.assertEqual(2, result)
        self.assertTrue(error.startswith('[TRAODOI_WAKE] '))
        self.assertEqual(0, self.hook()[0])
        self.assertEqual(0, self.hook(active=False)[0])

    def test_claimed_launch_with_unread_messages_is_still_reminded(self):
        self.launch()
        self.assertEqual(2, self.hook(active=False)[0])  # Unread message wake.
        from traodoi_launch_dispatch import LaunchDispatcher
        from traodoi_owner import OwnerActions
        dispatch = LaunchDispatcher(self.paths, owner=OwnerActions(traodoi))
        offer = dispatch.offer(str(self.home), 'claude', 'session')
        dispatch.claim(str(self.home), offer['request_id'], 'claude', offer['attempt_id'], 'session')
        self.assertEqual(2, self.hook()[0])
        self.assertEqual(0, self.hook()[0])

    def test_several_debts_make_one_reminder_and_a_smaller_debt_no_new_one(self):
        self.launch()
        self.assertEqual(2, self.hook(active=False)[0])
        self.assertEqual(2, self.hook()[0])
        self.read_all()  # Message debt cleared; the unclaimed launch remains.
        self.assertEqual(0, self.hook()[0])

    def test_expired_launch_is_not_reminded(self):
        self.read_all()
        self.launch()
        record = bridge.read_mapping(next((self.home/'launches').rglob('active.json')))
        from traodoi_launch import LaunchManager
        manager = LaunchManager(self.paths)
        current = manager.read(str(self.home))
        manager.expire_due(str(self.home), now=current['deadline']+1)
        self.assertEqual(0, self.hook()[0])
        self.assertTrue(record)

    def test_rebind_drops_the_old_snapshot(self):
        self.assertEqual(2, self.hook(active=False)[0])
        bridge.bind_session(self.paths, 'claude', self.home, 'other-session')
        self.assertEqual(0, self.hook()[0])

    def test_new_mark_after_a_reminder_is_a_new_wake(self):
        self.assertEqual(2, self.hook(active=False)[0])
        self.assertEqual(2, self.hook()[0])
        self.append()
        result, error = self.hook()
        self.assertEqual(2, result)
        self.assertTrue(error.startswith('[TRAODOI_WAKE] CHƯA ĐỌC'))
        self.assertEqual(2, self.hook()[0])  # Reminder for the new snapshot.
        self.assertEqual(0, self.hook()[0])

    def test_gui_shows_not_handled_after_the_one_reminder(self):
        self.assertEqual(2, self.hook(active=False)[0])
        self.assertNotIn('CHƯA ĐƯỢC AGENT', bridge.listener_status(self.paths, 'claude', self.home))
        self.assertEqual(2, self.hook()[0])
        self.assertTrue(bridge.listener_status(self.paths, 'claude', self.home)
            .startswith('CHƯA ĐƯỢC AGENT NHẬN/XỬ LÝ'))
        self.read_all()
        self.assertNotIn('CHƯA ĐƯỢC AGENT', bridge.listener_status(self.paths, 'claude', self.home))

    def test_two_concurrent_stops_on_one_snapshot_remind_once(self):
        # Codex early review P2: check-and-persist of the flag must be one transaction.
        import threading
        import time
        self.assertEqual(2, self.hook(active=False)[0])
        entered, release = threading.Event(), threading.Event()
        original = traodoi.write_mapping_atomic
        def slow(path, value):
            if 'claude_reminders' in str(path) and not entered.is_set():
                entered.set()
                release.wait(3)
            return original(path, value)
        results = []
        def call():
            results.append(traodoi._stop_reminder(self.paths, str(self.home), 'session', 'work', True, 1))
        with patch.object(traodoi, 'write_mapping_atomic', side_effect=slow):
            first = threading.Thread(target=call)
            first.start()
            self.assertTrue(entered.wait(3))
            second = threading.Thread(target=call)
            second.start()
            time.sleep(0.3)
            self.assertTrue(second.is_alive())  # Waits for the first check-and-persist.
            release.set()
            first.join(5)
            second.join(5)
        self.assertEqual([True, False], results)

    def test_error_branch_is_neutral(self):
        with patch.object(traodoi, 'wait_for_unread', side_effect=RuntimeError('fixture')):
            result, error = self.hook(active=False)
        self.assertEqual(2, result)
        self.assertIn('Listener gặp lỗi; chạy join để kiểm tin chưa đọc', error)
        self.assertNotIn('CHƯA ĐỌC: có tin', error)

    def test_reminder_typed_back_as_a_prompt_is_background_and_never_binds(self):
        self.assertEqual(2, self.hook(active=False)[0])
        _, reminder = self.hook()
        before = self.paths.bindings_file.read_bytes()
        payload = dict(hook_event_name='UserPromptSubmit', cwd=str(self.home), session_id='stranger',
            prompt=reminder)
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            traodoi.main(['--home', str(self.home), 'hook', '--timeout', '0'])
        self.assertEqual(before, self.paths.bindings_file.read_bytes())


if __name__ == '__main__':
    unittest.main()
