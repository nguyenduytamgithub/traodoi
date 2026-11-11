"""CHỐT 150 step 2b: an expiring Claude Stop listener re-arms instead of going silent.

Incident 2026-11-07: the only listener (timeout 32390 s) expired overnight after the
machine slept; the owner's next message waited until the owner typed in Claude.
Native Claude Desktop 4.16336.0 accepted 9 consecutive tool-less asyncRewake turns
(investigations/20261107-claude-windows-first/rearm-spike). These tests cover the
TraoDoi side: when to re-arm, the frozen baseline across the gap, and no fake state.
"""
import argparse
import hashlib
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
import test_initial_connection as fixture


def _dead_pid():
    child = subprocess.Popen([sys.executable, '-c', 'pass'])
    child.wait()
    return child.pid


class ListenerRearmTests(unittest.TestCase):
    setUp_base = fixture.InitialConnectionTests.setUp
    new_work = fixture.InitialConnectionTests.new_work

    def setUp(self):
        self.setUp_base()
        # Real listeners wait hours; tests shorten the wait, so lower the floor.
        floor = patch.object(bridge, 'REARM_MIN_TIMEOUT', 0)
        floor.start()
        self.addCleanup(floor.stop)
        self.new_work()
        bridge.bind_session(self.paths, 'claude', self.project, 'owner')
        # The owner already consumed the opening message: nothing is unread.
        bridge.write_mapping_atomic(self.paths.home / 'cursors' / 'claude.json', {'first': 1})
        self.live_app()

    def live_app(self, *, now=None, pid=None):
        bridge.touch_app(self.paths, self.project, 'first', pid=os.getpid() if pid is None else pid,
                         now=now)
        state = bridge.read_mapping(self.paths.app_file(self.project))
        state['claude_session'] = 'owner'
        bridge.write_mapping_atomic(self.paths.app_file(self.project), state)

    def post(self, text):
        with redirect_stdout(io.StringIO()):
            traodoi.main(['--home', str(self.paths.home), 'post', 'first', '--from', 'user', '--text', text])

    def hook(self, active, timeout=0.05):
        payload = dict(hook_event_name='Stop', cwd=str(self.project), session_id='owner',
                       stop_hook_active=active)
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = traodoi.cmd_hook(argparse.Namespace(timeout=timeout, listen=False))
        return code, out.getvalue(), err.getvalue()

    def protected(self):
        files = [self.paths.bindings_file, *sorted((self.paths.home / 'cursors').glob('*.json')),
                 self.paths.claude_wake_file(self.project)]
        return {str(p): (p.read_bytes() if p.exists() else None) for p in files}

    def test_passive_observation_tracks_real_listener_without_taking_lock(self):
        identity = str(bridge.canonical_project(self.project)) + chr(0) + "owner"
        key = hashlib.sha256(identity.encode()).hexdigest()
        record_path = self.paths.home / "claude_listeners" / (key + ".json")
        program = (
            "import sys; from pathlib import Path; import traodoi_bridge as b; "
            "b.wait_for_unread(b.RuntimePaths(Path(sys.argv[1])), sys.argv[2], "
            "'owner', channel='first', after=1, timeout=20, interval=.02, exclusive=True)"
        )
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", program, str(self.paths.home), str(self.project)],
            stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            until = time.monotonic() + 4
            while not record_path.exists() and process.poll() is None and time.monotonic() < until:
                time.sleep(.02)
            self.assertTrue(record_path.exists(), "live listener should publish passive metadata")
            self.assertEqual("ĐANG NGHE", bridge.claude_listener_observation(self.paths, self.project))
            self.assertIsNone(bridge.session_lock(self.paths, "owner"))
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=5)
        self.assertEqual("LISTENER ĐÃ GHI KHÔNG CÒN",
                         bridge.claude_listener_observation(self.paths, self.project))

    def test_listener_observation_rejects_corrupt_or_unverifiable_state(self):
        path = self.paths.claude_listener_file(self.project, "owner")
        self.assertEqual("CHƯA XÁC MINH ĐANG NGHE",
                         bridge.claude_listener_observation(self.paths, self.project))
        path.parent.mkdir(parents=True)
        path.write_text("{bad json", encoding="utf-8")
        self.assertEqual("CHƯA XÁC MINH ĐANG NGHE",
                         bridge.claude_listener_observation(self.paths, self.project))
        old_birth = bridge._listener_record(self.project, "owner", "first")
        old_birth["birth"] = "different-process-birth"
        bridge.write_mapping_atomic(path, old_birth)
        self.assertEqual("LISTENER ĐÃ GHI KHÔNG CÒN",
                         bridge.claude_listener_observation(self.paths, self.project))
        with patch.object(bridge, "_process_birth", return_value=None):
            self.assertEqual("CHƯA XÁC MINH ĐANG NGHE",
                             bridge.claude_listener_observation(self.paths, self.project))

    def test_listener_exit_does_not_overwrite_a_different_token(self):
        holder = bridge.session_lock(self.paths, "owner")
        self.assertIsNotNone(holder)
        with holder:
            path = self.paths.claude_listener_file(self.project, "owner")
            old = bridge._listener_record(self.project, "owner", "first")
            current = bridge._listener_record(self.project, "owner", "first")
            bridge.write_mapping_atomic(path, current)
            bridge._save_listener_observation(path, old, exiting=True)
            self.assertEqual(current, bridge.read_mapping(path))
            bridge._save_listener_observation(path, current, exiting=True)
        self.assertEqual("LISTENER ĐÃ GHI KHÔNG CÒN",
                         bridge.claude_listener_observation(self.paths, self.project))

    # -- wait_for_unread -------------------------------------------------------
    def test_deadline_with_owner_and_running_gui_returns_one_rearm(self):
        result = bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05,
                                        interval=0.01, after=1, channel='first', rearm=True)
        self.assertEqual(bridge.ClaudeRearm('first', 1), result)

    def test_one_shot_or_short_wait_never_rearms(self):
        # A zero/short check is not a listener: re-arming it would spin rapid
        # tool-less turns. Only waits of at least REARM_MIN_TIMEOUT re-arm.
        with patch.object(bridge, 'REARM_MIN_TIMEOUT', 60):
            self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05,
                                                    interval=0.01, after=1, channel='first', rearm=True))
            code, _, err = self.hook(active=True, timeout=0)
        self.assertEqual(0, code)
        self.assertNotIn('[TRAODOI_REARM]', err)
        self.assertFalse(self.paths.claude_rearm_file(self.project).exists())

    def test_rearm_is_opt_in_and_legacy_callers_still_time_out(self):
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05,
                                                interval=0.01, after=1, channel='first'))

    def test_stale_heartbeat_after_resume_still_rearms_while_gui_process_exists(self):
        self.live_app(now=time.time() - 26035)
        traces = []
        result = bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05, interval=0.01,
                                        after=1, channel='first', rearm=True,
                                        trace=lambda phase, **kw: traces.append(phase))
        self.assertEqual(bridge.ClaudeRearm('first', 1), result)
        self.assertIn('unbound', traces)
        self.assertIn('rearm_ready', traces)

    def test_no_rearm_when_gui_process_is_gone(self):
        self.live_app(now=time.time() - 90, pid=_dead_pid())
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05,
                                                interval=0.01, after=1, channel='first', rearm=True))

    def test_no_rearm_when_owner_changed_or_unbound(self):
        bridge.bind_session(self.paths, 'claude', self.project, 'replacement')
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05,
                                                interval=0.01, after=1, channel='first', rearm=True))

    def test_real_message_wakes_instead_of_rearm(self):
        self.post('Tin thật trước hạn')
        result = bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05, interval=0.01,
                                        after=1, channel='first', rearm=True)
        self.assertEqual(bridge.ClaudeWake('first', 2), result)

    def test_scheduled_session_never_rearms(self):
        self.assertFalse(bridge.wait_for_unread(self.paths, self.project, 'owner', timeout=0.05,
                                                interval=0.01, after=1, channel='first', rearm=True,
                                                should_continue=lambda: False))

    # -- hook ------------------------------------------------------------------
    def test_hook_rearm_exits_2_with_short_notice_and_no_fake_state(self):
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 1))
        before = self.protected()
        code, out, err = self.hook(active=True)
        self.assertEqual(2, code)
        self.assertEqual('', out)
        self.assertIn('[TRAODOI_REARM]', err)
        self.assertNotIn('[TRAODOI_WAKE]', err)
        self.assertNotIn(' join ', err)
        self.assertEqual(before, self.protected())  # no wake receipt, cursor or binding change
        record = bridge.read_mapping(self.paths.claude_rearm_file(self.project))
        self.assertEqual(('owner', 'first', 1, 1),
                         (record['session'], record['channel'], record['after'], record['generation']))

    def test_message_in_the_gap_wakes_next_listener_even_without_wake_receipt(self):
        # No wake receipt: the legacy fallback (current count) would hide a gap message.
        self.assertFalse(self.paths.claude_wake_file(self.project).exists())
        code, _, err = self.hook(active=False)  # ordinary end of turn: after=0 (cursor based)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_REARM]', err)
        self.post('Tin đến đúng khe giữa hai listener')
        code, _, err = self.hook(active=True)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_WAKE]', err)
        self.assertFalse(self.paths.claude_rearm_file(self.project).exists())
        self.assertEqual(2, bridge.read_mapping(self.paths.claude_wake_file(self.project))['upto'])

    def test_rearm_chain_keeps_frozen_baseline_and_counts_generations(self):
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 1))
        for generation in (1, 2, 3):
            code, _, err = self.hook(active=True)
            self.assertEqual(2, code)
            self.assertIn('[TRAODOI_REARM]', err)
            record = bridge.read_mapping(self.paths.claude_rearm_file(self.project))
            self.assertEqual((1, generation), (record['after'], record['generation']))

    def reminded(self, upto):
        # SPEC V6.5 G: the one reminder for this notified snapshot was already given, so
        # these cases exercise only the re-arm baseline.
        bridge.write_mapping_atomic(self.paths.claude_reminder_file(self.project), dict(version=1,
            project=str(bridge.canonical_project(self.project)), session='owner', channel='first',
            binding_revision=bridge._read_app(self.paths, self.project).get('binding_revision', 0),
            wake_upto=upto, launch=None))

    def test_rearm_record_is_used_once_and_only_by_the_same_session_and_channel(self):
        bridge.save_claude_rearm(self.paths, self.project, 'other-session', 'first', 0, 4)
        self.post('Tin cũ đã có biên nhận')
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 2))
        self.reminded(2)
        code, _, err = self.hook(active=True)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_REARM]', err)  # foreign record ignored: receipt baseline 2 kept
        record = bridge.read_mapping(self.paths.claude_rearm_file(self.project))
        self.assertEqual(('owner', 2, 1), (record['session'], record['after'], record['generation']))

    def test_ordinary_stop_discards_a_stale_record(self):
        bridge.save_claude_rearm(self.paths, self.project, 'owner', 'first', 0, 7)
        code, _, err = self.hook(active=False)
        self.assertIn('[TRAODOI_REARM]', err)
        record = bridge.read_mapping(self.paths.claude_rearm_file(self.project))
        self.assertEqual(1, record['generation'])  # chain restarts after a real turn

    def test_damaged_record_without_wake_receipt_still_wakes_gap_message(self):
        # Codex R4 boundary probe (2): a truncated record must not fall back to the
        # current count, or the gap message would be counted as already notified.
        self.assertFalse(self.paths.claude_wake_file(self.project).exists())
        code, _, err = self.hook(active=False)
        self.assertIn('[TRAODOI_REARM]', err)
        self.paths.claude_rearm_file(self.project).write_text('{"version":', encoding='utf-8')
        self.post('Tin đến trong khe khi bản ghi gia hạn bị hỏng')
        code, _, err = self.hook(active=True)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_WAKE]', err)
        self.assertEqual(2, bridge.read_mapping(self.paths.claude_wake_file(self.project))['upto'])
        self.assertEqual({'first': 1}, bridge.read_mapping(self.paths.home / 'cursors' / 'claude.json'))

    def test_damaged_record_with_receipt_keeps_receipt_dedup(self):
        self.post('Tin đã báo trước')
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 2))
        self.reminded(2)
        path = self.paths.claude_rearm_file(self.project)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('[]', encoding='utf-8')
        code, _, err = self.hook(active=True)
        self.assertNotIn('[TRAODOI_WAKE]', err)  # already notified upto 2: no duplicate wake
        self.assertIn('[TRAODOI_REARM]', err)

    def test_record_write_failure_asks_agent_to_join_instead_of_silent_rearm(self):
        # Codex R4 boundary probe (1): without a retained frozen baseline a silent
        # re-arm could hide a gap message, so the agent is told to read now.
        with patch.object(traodoi, 'save_claude_rearm', side_effect=PermissionError('denied')) as save:
            code, _, err = self.hook(active=False)
        self.assertEqual(2, code)
        self.assertGreaterEqual(save.call_count, 2)  # transient locks are retried
        self.assertNotIn('[TRAODOI_REARM]', err)
        self.assertIn('TRAODOI_HOOK_ERROR', err)
        self.assertIn('join --as claude', err)
        self.assertFalse(self.paths.claude_wake_file(self.project).exists())
        self.post('Tin đến trước khi phiên chạy join')
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            traodoi.cmd_join(argparse.Namespace(agent='claude', project=str(self.project),
                                                session='owner', bind=False))
        self.assertIn('Tin đến trước khi phiên chạy join', out.getvalue())

    def test_message_after_join_wakes_when_record_write_failed_and_no_receipt(self):
        # Codex e0 counterexample: HOOK_ERROR -> real consuming join -> new
        # message -> next active Stop must WAKE, not re-arm past the message.
        with patch.object(traodoi, 'save_claude_rearm', side_effect=PermissionError('denied')):
            code, _, err = self.hook(active=False)
        self.assertIn('TRAODOI_HOOK_ERROR', err)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            traodoi.cmd_join(argparse.Namespace(agent='claude', project=str(self.project),
                                                session='owner', bind=False))
        self.post('Tin đến sau khi phiên đã join')
        self.assertFalse(self.paths.claude_wake_file(self.project).exists())
        code, _, err = self.hook(active=True)
        self.assertEqual(2, code)
        self.assertIn('[TRAODOI_WAKE]', err)
        self.assertNotIn('[TRAODOI_REARM]', err)
        self.assertEqual(2, bridge.read_mapping(self.paths.claude_wake_file(self.project))['upto'])

    def test_consumed_revision_maps_the_message_cursor_onto_wake_revisions(self):
        thread = self.paths.home / 'threads' / 'mix.jsonl'
        rows = [dict(kind='meta', id='mix'), dict(kind='message', **{'from': 'user'}, text='m1'),
                dict(kind='report', **{'from': 'codex'}, text='r1'), dict(kind='message', **{'from': 'user'}, text='m2'),
                dict(kind='audit_report', **{'from': 'codex'}, text='a1'), dict(kind='decision', **{'from': 'user'}, text='d1')]
        thread.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        cursors = self.paths.home / 'cursors' / 'claude.json'
        self.assertIsNone(bridge.consumed_revision(self.paths, 'claude', 'mix'))  # no cursor entry
        expected = {0: 0, 1: 1, 2: 3, 3: 5}  # messages m1, m2, d1 sit at revisions 1, 3, 5
        for seen, revision in expected.items():
            bridge.write_mapping_atomic(cursors, {'first': 1, 'mix': seen})
            self.assertEqual(revision, bridge.consumed_revision(self.paths, 'claude', 'mix'))
        for bad in (4, -1, True, 'x'):
            bridge.write_mapping_atomic(cursors, {'first': 1, 'mix': bad})
            self.assertIsNone(bridge.consumed_revision(self.paths, 'claude', 'mix'))

    def test_transient_record_write_failure_is_retried_then_rearms(self):
        real = bridge.save_claude_rearm
        calls = []
        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError('locked once')
            return real(*args, **kwargs)
        with patch.object(traodoi, 'save_claude_rearm', side_effect=flaky):
            code, _, err = self.hook(active=False)
        self.assertEqual((2, 2), (code, len(calls)))
        self.assertIn('[TRAODOI_REARM]', err)
        self.assertTrue(self.paths.claude_rearm_file(self.project).exists())

    def test_hook_without_running_gui_times_out_silently(self):
        self.live_app(now=time.time() - 90, pid=_dead_pid())
        code, _, err = self.hook(active=True)
        self.assertEqual(0, code)
        self.assertNotIn('[TRAODOI_REARM]', err)
        self.assertFalse(self.paths.claude_rearm_file(self.project).exists())

    def test_corrupt_rearm_record_falls_back_to_receipt_baseline(self):
        path = self.paths.claude_rearm_file(self.project)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"version": 1, "after": "x"}', encoding='utf-8')
        self.post('Tin đã báo')
        bridge.save_claude_wake(self.paths, self.project, 'owner', bridge.ClaudeWake('first', 2))
        self.reminded(2)
        code, _, err = self.hook(active=True)
        self.assertIn('[TRAODOI_REARM]', err)
        self.assertEqual(2, bridge.read_mapping(path)['after'])


class ProcessAliveTests(unittest.TestCase):
    def test_current_process_is_alive_and_finished_child_is_not(self):
        self.assertTrue(bridge.process_alive(os.getpid()))
        self.assertFalse(bridge.process_alive(_dead_pid()))
        for invalid in (None, 0, -1, True, '42'):
            self.assertFalse(bridge.process_alive(invalid))


if __name__ == '__main__':
    unittest.main()
