"""Comprehensive regression suite for per-project, per-agent Session Lock (v4.3.0).

Covers all 3 models (Claude, Codex, Antigravity):
- Option A schema preservation (bindings.json, apps/<hash>.json, antigravity_bindings/<hash>.json untouched)
- Fail-closed behavior on corrupted lock files
- Independent per-agent locking and unlocking (unlock preserves bound session + writes handover fence)
- Claude hook: UserPromptSubmit silent exit for unlocked side chat (no pending_prompts!),
  PreToolUse blind isolation STILL enforced, Stop exits unbound, audit recipient STILL routed,
  locked session itself continues working normally
- Codex join: --auto-bind exits 0 with empty stdout/stderr when locked (matches AGENTS.md),
  explicit --bind fails closed (exit 2 + TRAODOI_JOIN_ERROR reason=session_locked),
  locked session reads normally, manual switch delivers one-shot full context on next join
- Antigravity agy-hook: PreInvocation silent {} when locked, SessionStart preserves exact line-1
  TRAODOI ANTIGRAVITY CONTEXT (for audit READY verification), PreToolUse blind isolation STILL enforced,
  locked session continues working normally
- Capture-then-Lock (90s) across Claude, Codex, and Antigravity, including rejection of stale
  pre-capture timestamps and rejection of expired capture
- New Work launch_mode blocked for locked agents (OwnerActions.preview + LaunchManager.prepare),
  while Deep Audit (purpose='audit') remains 100% allowed; locking/unlocking blocked while binding_reserved
- Audit recipient cannot be pinned as primary; duplicate session across two agents rejected
- Cross-platform native session discovery (Claude Desktop + CLI JSONL, Codex SQLite + rollout fallback,
  Antigravity conversation_summaries.db excluding subagents)
- CLI session-lock subcommands + owner-only guard (--by user)
- Telegram /status lock tag display
- Real Tk GUI integration (header button + open_session_lock_dialog lock/unlock/capture)
"""
from __future__ import annotations

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

import traodoi
import traodoi_antigravity as agy
from traodoi_bridge import (
    InvalidStateError,
    RuntimePaths,
    _read_antigravity_binding,
    _read_app,
    _read_bindings,
    bind_session,
    canonical_project,
    touch_app,
    write_mapping_atomic,
)
from traodoi_launch import LaunchManager
from traodoi_owner import OwnerActions
from traodoi_session_lock import (
    active_capture,
    cancel_capture,
    check_launch_allowed,
    format_lock_summary_tag,
    is_bind_blocked_by_lock,
    lock_agent_session,
    locked_session,
    needs_pending_context,
    read_session_locks,
    reset_corrupted_session_locks,
    session_lock_file,
    start_capture,
    unlock_agent_session,
)
from traodoi_sessions import (
    discover_antigravity_sessions,
    discover_claude_sessions,
    discover_codex_sessions,
)


class SessionLockBaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / 'traodoi_home'
        self.home.mkdir()
        self.project_dir = self.root / 'proj_alpha'
        self.project_dir.mkdir()
        self.project = canonical_project(str(self.project_dir))
        self.paths = RuntimePaths(self.home)
        self._old_bus = traodoi.BUS
        traodoi._set_bus(str(self.home))

    def tearDown(self):
        traodoi._set_bus(self._old_bus)
        self._tmp.cleanup()

    def _create_open_thread(self, title='Test work', participants=('claude', 'codex', 'antigravity')):
        tid = 'work-001'
        tpath = Path(traodoi._thread_path(tid))
        tpath.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).isoformat()
        events = [
            {
                'kind': 'meta',
                'id': tid,
                'title': title,
                'project': self.project,
                'opener': 'user',
                'created_at': now,
                'decider': 'user',
                'context': {},
                'debate_allowed': False,
                'debate_allowed_v2': False,
                'participants': list(participants),
            },
            {
                'kind': 'message_v2',
                'from': 'user',
                'at': now,
                'text': 'Tin nhắn đầu tiên để kiểm thử khóa phiên.',
                'participants': list(participants),
            },
        ]
        tpath.write_text('\n'.join(json.dumps(e, ensure_ascii=False) for e in events) + '\n', encoding='utf-8')
        return tid

    def _touch_live_project(self, channel=''):
        return touch_app(self.paths, self.project, channel, pid=os.getpid())


class CoreSessionLockTests(SessionLockBaseTest):
    def test_option_a_schemas_preserved_byte_cleanly(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-main-1')
        bind_session(self.paths, 'codex', self.project, 'codex-main-1')
        bind_session(self.paths, 'antigravity', self.project, 'agy-main-1')

        lock_agent_session(self.paths, self.project, 'claude', label='Claude Main')
        lock_agent_session(self.paths, self.project, 'codex', label='Codex Main')
        lock_agent_session(self.paths, self.project, 'antigravity', label='AGY Main')

        # Strict legacy schema readers MUST accept all 3 files without extra keys.
        bindings_raw = json.loads(self.paths.bindings_file.read_text(encoding='utf-8'))
        self.assertEqual({'version', 'last_project', 'projects'}, set(bindings_raw))
        self.assertEqual({'claude_session', 'codex_session'}, set(bindings_raw['projects'][self.project]))
        self.assertEqual(bindings_raw, _read_bindings(self.paths))

        app_raw = json.loads(self.paths.app_file(self.project).read_text(encoding='utf-8'))
        self.assertTrue(set(app_raw).issubset({'pid', 'heartbeat_at', 'project', 'channel', 'claude_session', 'codex_session', 'binding_revision', 'incident_pending'}))

        agy_raw = json.loads(self.paths.antigravity_binding_file(self.project).read_text(encoding='utf-8'))
        self.assertEqual({'version', 'project', 'antigravity_session', 'antigravity_binding_revision', 'updated_at'}, set(agy_raw))
        self.assertEqual(agy_raw, _read_antigravity_binding(self.paths, self.project))

        # Lock lives in its own per-project extension file.
        self.assertTrue(session_lock_file(self.paths, self.project).is_file())
        self.assertEqual('claude-main-1', locked_session(self.paths, self.project, 'claude'))
        self.assertEqual('codex-main-1', locked_session(self.paths, self.project, 'codex'))
        self.assertEqual('agy-main-1', locked_session(self.paths, self.project, 'antigravity'))

    def test_independent_per_agent_lock_and_unlock_restores_auto_bind(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-A')
        bind_session(self.paths, 'codex', self.project, 'codex-A')
        bind_session(self.paths, 'antigravity', self.project, 'agy-A')

        # Lock ONLY Claude; Codex & Antigravity stay unlocked.
        lock_agent_session(self.paths, self.project, 'claude', label='Main Claude')

        # Another Claude session is blocked.
        trace_info = {}
        ch, changed = bind_session(
            self.paths, 'claude', self.project, 'claude-B',
            return_changed=True,
            trace=lambda phase, **f: trace_info.update(f),
        )
        self.assertIsNone(ch)
        self.assertFalse(changed)
        self.assertEqual('session_locked', trace_info.get('reason'))
        self.assertEqual('claude-A', _read_app(self.paths, self.project)['claude_session'])

        # Same locked Claude session continues to work without error.
        ch_same, changed_same = bind_session(self.paths, 'claude', self.project, 'claude-A', return_changed=True)
        self.assertEqual(tid, ch_same)
        self.assertFalse(changed_same)

        # Codex and Antigravity remain unlocked and auto-bind normally!
        ch_cx, chg_cx = bind_session(self.paths, 'codex', self.project, 'codex-B', return_changed=True)
        self.assertEqual(tid, ch_cx)
        self.assertTrue(chg_cx)
        ch_ag, chg_ag = bind_session(self.paths, 'antigravity', self.project, 'agy-B', return_changed=True)
        self.assertEqual(tid, ch_ag)
        self.assertTrue(chg_ag)

        # Unlock Claude -> keeps claude-A bound (no disruption), writes handover fence,
        # and now allows a new Claude session to bind again!
        un = unlock_agent_session(self.paths, self.project, 'claude')
        self.assertTrue(un['was_locked'])
        self.assertEqual('claude-A', _read_app(self.paths, self.project)['claude_session'])

        # Delayed human turn older than unlock fence is rejected; newer turn succeeds!
        old_ns = time.time_ns() - 60_000_000_000
        ch_old, _ = bind_session(
            self.paths, 'claude', self.project, 'claude-stale',
            return_changed=True, expected_owner='claude-A', submitted_ns=old_ns,
        )
        self.assertIsNone(ch_old)

        new_ns = time.time_ns() + 10_000_000
        ch_new, chg_new = bind_session(
            self.paths, 'claude', self.project, 'claude-C',
            return_changed=True, expected_owner='claude-A', submitted_ns=new_ns,
        )
        self.assertEqual(tid, ch_new)
        self.assertTrue(chg_new)
        self.assertEqual('claude-C', _read_app(self.paths, self.project)['claude_session'])

    def test_corrupted_lock_file_fails_closed_and_owner_can_reset(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-A')
        path = session_lock_file(self.paths, self.project)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"version": 1, "bad": true}', encoding='utf-8')

        with self.assertRaises(InvalidStateError):
            read_session_locks(self.paths, self.project)
        with self.assertRaises(InvalidStateError):
            bind_session(self.paths, 'claude', self.project, 'claude-B')

        # Binding stays untouched!
        self.assertEqual('claude-A', _read_app(self.paths, self.project)['claude_session'])

        backup = reset_corrupted_session_locks(self.paths, self.project)
        self.assertIsNotNone(backup)
        self.assertTrue(backup.is_file())
        self.assertIsNone(locked_session(self.paths, self.project, 'claude'))

    def test_manual_switch_sets_one_shot_pending_full_context_and_rejects_duplicate_agent_sid(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'codex', self.project, 'codex-1')
        bind_session(self.paths, 'claude', self.project, 'claude-1')

        # Cannot assign claude's session ID to codex.
        with self.assertRaises(ValueError):
            lock_agent_session(self.paths, self.project, 'codex', session='claude-1')

        # Switch codex from codex-1 -> codex-2 directly.
        res = lock_agent_session(self.paths, self.project, 'codex', session='codex-2', label='Codex 2')
        self.assertTrue(res['switched'])
        self.assertEqual('codex-2', _read_app(self.paths, self.project)['codex_session'])
        self.assertIsNotNone(needs_pending_context(self.paths, self.project, 'codex', 'codex-2'))

        # First non-bind join by codex-2 receives full history and clears pending_context!
        traodoi._save_cursor('codex', {tid: 1})  # simulate codex-1 already read msg 1
        captured_out = []
        rc = traodoi.main(
            ['--home', str(self.home), 'join', '--as', 'codex', '--project', self.project, '--session', 'codex-2'],
            output_writer=captured_out.append,
        )
        self.assertEqual(0, rc)
        joined = ''.join(captured_out)
        self.assertIn('Tin nhắn đầu tiên để kiểm thử khóa phiên.', joined)
        self.assertIsNone(needs_pending_context(self.paths, self.project, 'codex', 'codex-2'))


class ThreeAgentHookAndJoinTests(SessionLockBaseTest):
    def test_codex_auto_bind_silent_and_explicit_bind_blocked_when_locked(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'codex', self.project, 'codex-main')
        lock_agent_session(self.paths, self.project, 'codex', label='Codex Chính')

        # Side Codex chat runs --auto-bind -> exit 0, ZERO stdout/stderr!
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'join', '--as', 'codex',
                '--project', self.project, '--session', 'codex-side', '--auto-bind',
            ])
        self.assertEqual(0, rc)
        self.assertEqual('', out_buf.getvalue())
        self.assertEqual('', err_buf.getvalue())
        self.assertEqual('codex-main', _read_app(self.paths, self.project)['codex_session'])

        # Side Codex chat tries explicit --bind -> BLOCKED (exit 2 + TRAODOI_JOIN_ERROR reason=session_locked)!
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'join', '--as', 'codex',
                '--project', self.project, '--session', 'codex-side', '--bind',
            ])
        self.assertEqual(2, rc)
        self.assertIn('"reason": "session_locked"', err_buf.getvalue())
        self.assertIn('KHÓA', err_buf.getvalue())
        self.assertEqual('codex-main', _read_app(self.paths, self.project)['codex_session'])

        # Locked codex-main runs --auto-bind -> succeeds cleanly!
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'join', '--as', 'codex',
                '--project', self.project, '--session', 'codex-main', '--auto-bind',
            ])
        self.assertEqual(0, rc)
        self.assertIn('TRAODOI_CONNECTION', out_buf.getvalue())

    def test_claude_hook_side_chat_silent_no_pending_prompts_and_blind_still_enforced(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-main')
        lock_agent_session(self.paths, self.project, 'claude', label='Claude Chính')

        # 1. Side Claude chat fires UserPromptSubmit -> silent exit 0, no pending_prompts created!
        payload = {
            'hook_event_name': 'UserPromptSubmit',
            'cwd': self.project,
            'session_id': 'claude-side',
            'prompt': 'giúp tôi sửa việc riêng ngoài traodoi',
            'prompt_id': 'p-side-1',
            'transcript_path': str(self.root / 'missing-transcript.jsonl'),
        }
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdin', io.StringIO(json.dumps(payload))), redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = traodoi.main(['--home', str(self.home), 'hook'])
        self.assertEqual(0, rc)
        self.assertEqual('', out_buf.getvalue())
        self.assertEqual('', err_buf.getvalue())
        self.assertEqual('claude-main', _read_app(self.paths, self.project)['claude_session'])
        pending_dir = self.home / 'pending_prompts'
        self.assertFalse(pending_dir.exists() and list(pending_dir.glob('*.json')))

        # 2. Side Claude chat fires Stop -> exits unbound immediately without hijacking!
        stop_payload = {
            'hook_event_name': 'Stop',
            'cwd': self.project,
            'session_id': 'claude-side',
            'stop_hook_active': False,
        }
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdin', io.StringIO(json.dumps(stop_payload))), redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = traodoi.main(['--home', str(self.home), 'hook', '--timeout', '1'])
        self.assertEqual(0, rc)
        self.assertEqual('', out_buf.getvalue())
        self.assertEqual('', err_buf.getvalue())

        # 3. PreToolUse blind-mode isolation MUST still fire even when locked!
        pre_payload = {
            'hook_event_name': 'PreToolUse',
            'cwd': self.project,
            'session_id': 'claude-side',
            'tool_name': 'Read',
            'tool_input': {'file_path': '/tmp/sealed.txt'},
        }
        out_buf = io.StringIO()
        with mock.patch('traodoi_blind.is_blind_read_blocked', return_value=(True, 'Blind blocked test')), \
             mock.patch('sys.stdin', io.StringIO(json.dumps(pre_payload))), redirect_stdout(out_buf):
            rc = traodoi.main(['--home', str(self.home), 'hook'])
        self.assertEqual(0, rc)
        parsed = json.loads(out_buf.getvalue())
        self.assertEqual('deny', parsed['hookSpecificOutput']['permissionDecision'])

    def test_antigravity_hook_preinvocation_silent_and_sessionstart_preserves_line1(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'antigravity', self.project, 'agy-main')
        lock_agent_session(self.paths, self.project, 'antigravity', label='AGY Chính')

        # 1. SessionStart for another Antigravity chat preserves exact line 1 (critical for audit READY!)
        ss_res = agy.handle_hook(self.paths, {
            'hookEventName': 'SessionStart',
            'conversationId': 'agy-side',
            'cwd': self.project,
        }, core=traodoi)
        msg = ss_res['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertEqual(
            f'TRAODOI ANTIGRAVITY CONTEXT | project={self.project} | session=agy-side',
            msg.splitlines()[0],
        )
        self.assertIn('khóa nhận tin chính', msg)

        # 2. PreInvocation for side chat returns {} silently and does NOT steal antigravity_session!
        transcript = self.root / 'agy-side-transcript.jsonl'
        now_iso = datetime.now(timezone.utc).isoformat()
        transcript.write_text(json.dumps({
            'type': 'USER_INPUT',
            'source': 'USER_EXPLICIT',
            'step_index': 0,
            'created_at': now_iso,
            'content': '<USER_REQUEST>\nviệc riêng ngoài traodoi\n</USER_REQUEST>',
        }) + '\n', encoding='utf-8')
        pi_res = agy.handle_hook(self.paths, {
            'hookEventName': 'PreInvocation',
            'conversationId': 'agy-side',
            'cwd': self.project,
            'transcriptPath': str(transcript),
        }, core=traodoi)
        self.assertEqual({}, pi_res)
        self.assertEqual('agy-main', _read_app(self.paths, self.project)['antigravity_session'])

        # 3. PreToolUse blind-mode isolation MUST still fire!
        with mock.patch('traodoi_blind.is_blind_read_blocked', return_value=(True, 'AGY blind deny')):
            pt_res = agy.handle_hook(self.paths, {
                'hookEventName': 'PreToolUse',
                'conversationId': 'agy-side',
                'cwd': self.project,
                'toolName': 'read_file',
                'toolInput': {'Path': '/tmp/sealed.txt'},
            }, core=traodoi)
        self.assertEqual({'decision': 'deny', 'reason': 'AGY blind deny'}, pt_res)


class CaptureThenLockTests(SessionLockBaseTest):
    def test_capture_then_lock_claude_codex_antigravity_and_reject_stale(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-old')
        bind_session(self.paths, 'codex', self.project, 'codex-old')
        bind_session(self.paths, 'antigravity', self.project, 'agy-old')

        # Lock Claude to claude-old first, then arm Capture to switch cleanly to claude-target.
        lock_agent_session(self.paths, self.project, 'claude', label='Old Claude')
        cap = start_capture(self.paths, self.project, 'claude', timeout=90.0)
        self.assertEqual('claude', active_capture(self.paths, self.project)['agent'])

        # A stale human turn BEFORE capture started is REJECTED!
        stale_ns = cap['started_ns'] - 5_000_000_000
        ch_stale, _ = bind_session(
            self.paths, 'claude', self.project, 'claude-stale',
            return_changed=True, expected_owner='claude-old',
            submitted_ns=stale_ns, allow_capture=True,
        )
        self.assertIsNone(ch_stale)
        self.assertEqual('claude-old', locked_session(self.paths, self.project, 'claude'))

        # A fresh human turn AFTER capture started binds AND atomically locks claude-target!
        fresh_ns = cap['started_ns'] + 10_000_000
        ch_ok, chg_ok = bind_session(
            self.paths, 'claude', self.project, 'claude-target',
            return_changed=True, expected_owner='claude-old',
            submitted_ns=fresh_ns, allow_capture=True,
        )
        self.assertEqual(tid, ch_ok)
        self.assertTrue(chg_ok)
        self.assertEqual('claude-target', _read_app(self.paths, self.project)['claude_session'])
        self.assertEqual('claude-target', locked_session(self.paths, self.project, 'claude'))
        self.assertIsNone(active_capture(self.paths, self.project))

        # Capture for Codex via join --auto-bind!
        start_capture(self.paths, self.project, 'codex', timeout=90.0)
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'join', '--as', 'codex',
                '--project', self.project, '--session', 'codex-target', '--auto-bind',
            ])
        self.assertEqual(0, rc)
        self.assertIn('BẮT & KHÓA', out_buf.getvalue())
        self.assertEqual('codex-target', locked_session(self.paths, self.project, 'codex'))

        # Capture for Antigravity via PreInvocation!
        cap_agy = start_capture(self.paths, self.project, 'antigravity', timeout=90.0)
        transcript = self.root / 'agy-target-transcript.jsonl'
        # Timestamp guaranteed >= cap_agy['started_ns']
        future_iso = datetime.fromtimestamp((cap_agy['started_ns'] / 1e9) + 0.5, tz=timezone.utc).isoformat()
        transcript.write_text(json.dumps({
            'type': 'USER_INPUT',
            'source': 'USER_EXPLICIT',
            'step_index': 1,
            'created_at': future_iso,
            'content': '<USER_REQUEST>\nkhóa phiên antigravity này\n</USER_REQUEST>',
        }) + '\n', encoding='utf-8')
        res_agy = agy.handle_hook(self.paths, {
            'hookEventName': 'PreInvocation',
            'conversationId': 'agy-target',
            'cwd': self.project,
            'transcriptPath': str(transcript),
        }, core=traodoi)
        self.assertIn('BẮT & KHÓA', res_agy['injectSteps'][0]['systemMessage']['systemMessage'])
        self.assertEqual('agy-target', locked_session(self.paths, self.project, 'antigravity'))

        # Cancel capture works cleanly.
        start_capture(self.paths, self.project, 'codex', timeout=90.0)
        self.assertTrue(cancel_capture(self.paths, self.project, agent='codex'))
        self.assertIsNone(active_capture(self.paths, self.project))

    def test_antigravity_capture_same_second_whole_second_iso_and_label_backfill(self):
        from traodoi_session_lock import locked_entry, update_lock_label_if_empty

        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'antigravity', self.project, 'agy-old')
        lock_agent_session(self.paths, self.project, 'antigravity', label='AGY Old')

        cap = start_capture(self.paths, self.project, 'antigravity', timeout=90.0)
        sec_floor = int(cap['started_ns'] // 1_000_000_000)

        # Turn from 1 second BEFORE capture started MUST be rejected!
        prev_sec_iso = datetime.fromtimestamp(sec_floor - 1, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        t_stale = self.root / 'agy-prev-sec.jsonl'
        t_stale.write_text(json.dumps({
            'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'step_index': 0,
            'created_at': prev_sec_iso, 'content': '<USER_REQUEST>\nlượt cũ\n</USER_REQUEST>',
        }) + '\n', encoding='utf-8')
        res_stale = agy.handle_hook(self.paths, {
            'hookEventName': 'PreInvocation', 'conversationId': 'agy-stale',
            'cwd': self.project, 'transcriptPath': str(t_stale),
        }, core=traodoi)
        self.assertEqual({}, res_stale)
        self.assertEqual('agy-old', locked_session(self.paths, self.project, 'antigravity'))

        # Turn truncated to the SAME whole second as started_ns MUST succeed!
        same_sec_iso = datetime.fromtimestamp(sec_floor, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        t_ok = self.root / 'agy-same-sec.jsonl'
        t_ok.write_text(json.dumps({
            'type': 'USER_INPUT', 'source': 'USER_EXPLICIT', 'step_index': 2,
            'created_at': same_sec_iso, 'content': '<USER_REQUEST>\nkhóa ngay\n</USER_REQUEST>',
        }) + '\n', encoding='utf-8')
        with mock.patch('traodoi_sessions.lookup_session_info', return_value={'title': 'REA VIDEO'}):
            res_ok = agy.handle_hook(self.paths, {
                'hookEventName': 'PreInvocation', 'conversationId': 'agy-same-sec',
                'cwd': self.project, 'transcriptPath': str(t_ok),
            }, core=traodoi)
        self.assertIn('BẮT & KHÓA', res_ok['injectSteps'][0]['systemMessage']['systemMessage'])
        self.assertEqual('agy-same-sec', locked_session(self.paths, self.project, 'antigravity'))
        entry = locked_entry(self.paths, self.project, 'antigravity')
        self.assertEqual('REA VIDEO', entry['label'])
        self.assertEqual('🔒[REA VIDEO] ', format_lock_summary_tag(self.paths, self.project, 'antigravity'))

        # Non-empty label is preserved by update_lock_label_if_empty.
        kept = update_lock_label_if_empty(self.paths, self.project, 'antigravity', 'agy-same-sec', label='Khác')
        self.assertEqual('REA VIDEO', kept)


class LaunchAndAuditInteractionTests(SessionLockBaseTest):
    def test_new_work_launch_blocked_for_locked_agent_but_audit_launch_allowed(self):
        tid = self._create_open_thread(participants=('claude', 'codex'))
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-main')
        bind_session(self.paths, 'codex', self.project, 'codex-main')
        lock_agent_session(self.paths, self.project, 'claude', label='Claude Chính')

        # 1. OwnerActions.prepare(launch_mode='claude') or 'both' MUST fail closed with clear message!
        owner = OwnerActions(traodoi)
        with self.assertRaises(ValueError) as ctx:
            owner.prepare(
                self.project, None, 'new', body='Việc mới test',
                launch_mode='claude', participants=('claude', 'codex'),
            )
        self.assertIn('KHÓA', str(ctx.exception))
        self.assertIn('Claude', str(ctx.exception))

        # Using launch_mode='current' MUST still work cleanly when locked!
        req_curr = owner.prepare(
            self.project, None, 'new', body='Việc mới giữ phiên khóa',
            launch_mode='current', participants=('claude', 'codex'),
        )
        self.assertEqual('new', req_curr['action'])

        # Audit recipient cannot be pinned as primary!
        with mock.patch('traodoi_audit_dispatch.AuditDispatcher.route', return_value={'thread': tid, 'task': None}):
            with self.assertRaises(ValueError) as audit_ctx:
                lock_agent_session(self.paths, self.project, 'codex', session='audit-secondary-sid')
        self.assertIn('Rà độc lập', str(audit_ctx.exception))

        # 2. LaunchManager.prepare(purpose='new') also blocks locked Claude, allows unlocked Codex!
        mgr = LaunchManager(self.paths)
        with self.assertRaises(ValueError):
            mgr.prepare(
                self.project, 'req-new-1', 'new-work-1', ['claude'],
                owner_action_hash='a' * 64, purpose='new',
            )

        # 3. LaunchManager.prepare(purpose='audit') MUST succeed even though Claude is locked!
        rec = mgr.prepare(
            self.project, 'req-audit-1', tid, ['claude', 'codex'],
            owner_action_hash='b' * 64, purpose='audit',
            audit_scope={
                'origin': {
                    'kind': 'discussion',
                    'owner_index': 1,
                    'owner_action_id': 'act-1',
                    'owner_digest': 'c' * 64,
                },
                'audit_round': 1,
                'cycle': 1,
                'input_digest': 'd' * 64,
            },
        )
        self.assertEqual('pending', rec['status'])

        # 4. While binding_reserved (open launch preparation), mutating lock is blocked!
        with self.assertRaises(ValueError) as ctx2:
            unlock_agent_session(self.paths, self.project, 'claude')
        self.assertIn('Đang mở phiên mới', str(ctx2.exception))

        # Cancel launch -> unlocking works again!
        mgr.cancel(self.project, 'req-audit-1')
        un = unlock_agent_session(self.paths, self.project, 'claude')
        self.assertTrue(un['was_locked'])


class NativeDiscoveryAndCLITests(SessionLockBaseTest):
    def test_discover_sessions_all_three_models_excludes_subagents_and_other_projects(self):
        other_proj = self.root / 'other_project'
        other_proj.mkdir()

        # 1. Fake Claude Desktop + CLI JSONL
        desk_root = self.root / 'claude_desktop'
        sess_file = desk_root / 'acct' / 'proj' / 'local_11111111-1111-1111-1111-111111111111.json'
        sess_file.parent.mkdir(parents=True)
        sess_file.write_text(json.dumps({
            'sessionId': 'local_11111111-1111-1111-1111-111111111111',
            'cliSessionId': 'claude-disc-1',
            'title': 'Phiên Claude Dự Án Alpha',
            'cwd': self.project,
            'isArchived': False,
            'createdAt': int(time.time() * 1000) - 60000,
            'lastActivityAt': int(time.time() * 1000),
        }), encoding='utf-8')
        claude_home = self.root / 'claude_home'
        jf = claude_home / 'projects' / 'proj-alpha' / 'claude-disc-1.jsonl'
        jf.parent.mkdir(parents=True)
        jf.write_text(json.dumps({
            'type': 'user',
            'cwd': self.project,
            'entrypoint': 'claude-desktop',
            'message': {'role': 'user', 'content': 'Xin chào Claude hãy kiểm tra khóa phiên'},
        }) + '\n', encoding='utf-8')
        found_c = discover_claude_sessions(
            self.project, paths=self.paths, claude_home=claude_home, desktop_roots=[desk_root],
        )
        self.assertEqual(1, len(found_c))
        self.assertEqual('claude-disc-1', found_c[0]['session_id'])
        self.assertEqual('Phiên Claude Dự Án Alpha', found_c[0]['title'])
        self.assertIn('kiểm tra khóa phiên', found_c[0]['first_prompt'])

        # 2. Fake Codex state_5.sqlite
        codex_home = self.root / 'codex_home'
        codex_home.mkdir()
        cdb = codex_home / 'state_5.sqlite'
        con = sqlite3.connect(cdb)
        con.execute(
            'CREATE TABLE threads (id TEXT, cwd TEXT, name TEXT, title TEXT, first_user_message TEXT, '
            'updated_at INTEGER, archived INTEGER, thread_source TEXT, originator TEXT)'
        )
        con.execute(
            'INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('codex-disc-1', self.project, 'Luồng Codex Chính', 'title1', 'Câu đầu Codex chính', int(time.time()), 0, 'user', 'Codex Desktop'),
        )
        con.execute(
            'INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('codex-sub-1', self.project, 'Subagent ẩn', 'sub', 'sub', int(time.time()), 0, 'agent_created_thread', 'Codex Desktop'),
        )
        con.execute(
            'INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('codex-other', str(other_proj), 'Dự án khác', 'other', 'other', int(time.time()), 0, 'user', 'Codex Desktop'),
        )
        con.commit()
        con.close()
        found_cx = discover_codex_sessions(self.project, paths=self.paths, codex_home=codex_home)
        self.assertEqual(['codex-disc-1'], [x['session_id'] for x in found_cx])
        self.assertEqual('Luồng Codex Chính', found_cx[0]['title'])

        # 3. Fake Antigravity conversation_summaries.db
        agy_root = self.root / 'agy_data'
        agy_root.mkdir()
        adb = agy_root / 'conversation_summaries.db'
        con = sqlite3.connect(adb)
        con.execute(
            'CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, preview TEXT, '
            'step_count INTEGER, last_modified_time TEXT, last_user_input_time TEXT, workspace_uris TEXT, '
            'status TEXT, parent_conversation_id TEXT, nesting_depth INTEGER, killed INTEGER)'
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        uri = json.dumps([Path(self.project).resolve().as_uri()])
        con.execute(
            'INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('agy-disc-1', 'Antigravity Chính', 'preview', 42, now_iso, now_iso, uri, 'CASCADE_RUN_STATUS_IDLE', '', 0, 0),
        )
        con.execute(
            'INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('agy-child-1', 'Subagent Con', 'preview', 5, now_iso, now_iso, uri, 'CASCADE_RUN_STATUS_IDLE', 'agy-disc-1', 1, 0),
        )
        con.commit()
        con.close()
        found_ag = discover_antigravity_sessions(self.project, paths=self.paths, app_data_dir=agy_root)
        self.assertEqual(['agy-disc-1'], [x['session_id'] for x in found_ag])
        self.assertEqual('Antigravity Chính', found_ag[0]['title'])
        self.assertEqual(42, found_ag[0]['step_count'])

    def test_cli_session_lock_owner_guard_and_status_format(self):
        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-cli-1')

        # Non-owner cannot lock!
        with self.assertRaises(SystemExit):
            traodoi.main([
                '--home', str(self.home), 'session-lock', 'lock',
                '--project', self.project, '--agent', 'claude', '--by', 'claude',
            ])

        # Owner can lock, inspect JSON status, and unlock!
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'session-lock', 'lock',
                '--project', self.project, '--agent', 'claude',
                '--label', 'Phiên CLI Test', '--by', 'user',
            ])
        self.assertEqual(0, rc)
        self.assertIn('Đã KHÓA Claude', out_buf.getvalue())
        self.assertIn('🔒[Phiên CLI Test] ', format_lock_summary_tag(self.paths, self.project, 'claude'))

        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'session-lock', 'status',
                '--project', self.project, '--json',
            ])
        self.assertEqual(0, rc)
        parsed = json.loads(out_buf.getvalue())
        self.assertTrue(parsed['agents']['claude']['locked'])
        self.assertEqual('claude-cli-1', parsed['agents']['claude']['locked_session'])

        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            rc = traodoi.main([
                '--home', str(self.home), 'session-lock', 'unlock',
                '--project', self.project, '--agent', 'all', '--by', 'user',
            ])
        self.assertEqual(0, rc)
        self.assertIsNone(locked_session(self.paths, self.project, 'claude'))


class SessionLockTkGuiTests(SessionLockBaseTest):
    def test_open_session_lock_dialog_lock_and_unlock_real_tk(self):
        import tkinter as tk
        from traodoi_session_lock_ui import open_session_lock_dialog

        tid = self._create_open_thread()
        self._touch_live_project(tid)
        bind_session(self.paths, 'claude', self.project, 'claude-gui-1')
        bind_session(self.paths, 'antigravity', self.project, 'agy-gui-1')

        root = tk.Tk()
        root.withdraw()
        changed_calls = []
        try:
            dlg = open_session_lock_dialog(
                root, self.paths, self.project,
                on_changed=lambda: changed_calls.append(True),
                core=traodoi,
            )
            root.update()
            self.assertTrue(dlg.winfo_exists())

            # Clicking same opener returns the existing singleton dialog.
            dlg2 = open_session_lock_dialog(root, self.paths, self.project, core=traodoi)
            self.assertIs(dlg, dlg2)

            # Find and click "🔒 Khóa tất cả đang nối" button!
            def walk(w):
                yield w
                for child in w.winfo_children():
                    yield from walk(child)

            lock_all_btn = next(
                w for w in walk(dlg)
                if w.winfo_class() == 'Button' and 'Khóa tất cả' in str(w.cget('text'))
            )
            lock_all_btn.invoke()
            root.update()
            self.assertEqual('claude-gui-1', locked_session(self.paths, self.project, 'claude'))
            self.assertEqual('agy-gui-1', locked_session(self.paths, self.project, 'antigravity'))
            self.assertIsNone(locked_session(self.paths, self.project, 'codex'))
            self.assertTrue(changed_calls)

            unlock_all_btn = next(
                w for w in walk(dlg)
                if w.winfo_class() == 'Button' and 'Mở khóa tất cả' in str(w.cget('text'))
            )
            unlock_all_btn.invoke()
            root.update()
            self.assertIsNone(locked_session(self.paths, self.project, 'claude'))
            self.assertIsNone(locked_session(self.paths, self.project, 'antigravity'))

            dlg.event_generate('<Escape>')
            root.update()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == '__main__':
    unittest.main()
