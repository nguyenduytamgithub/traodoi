"""Regression suite for N-round Discussion/Review audit fixes (BUG-1..7 + BONUS-A/B)."""
from __future__ import annotations

import argparse
import base64
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import telegram_test_secrets  # noqa: F401
import test_antigravity_three_agent as agy3_fixtures
import test_autostart as autostart_fixtures
import test_telegram_actions as telegram_fixtures
import traodoi as core
import traodoi_agents as agents_mod
import traodoi_antigravity as agy_mod
import traodoi_audit as audit_mod
import traodoi_audit_dispatch as audit_disp_mod
import traodoi_audit_ui as audit_ui_mod
import traodoi_autostart as autostart_mod
import traodoi_autonomy as autonomy_mod
import traodoi_bridge as bridge_mod
import traodoi_launch_native as native_mod
import traodoi_mac_autostart as mac_autostart_mod
import traodoi_owner as owner_mod
import traodoi_sync_ui as sync_ui_mod


def _fake_agentapi_cmd():
    return Path(tempfile.gettempdir()) / 'fake-agentapi.exe'


class NRoundAuditFixesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.project = self.root / 'repo'
        self.project.mkdir(parents=True)
        self.paths = agy3_fixtures._bind_traodoi_home(self, self.home)
        self.owner = owner_mod.OwnerActions(core)
        self.cfg_dir = self.root / 'agy-config'
        ready_p = agy_mod.antigravity_ready_permissions(self.home, self.project)
        agy3_fixtures._make_managed_sidecar_config(
            self.cfg_dir, self.home, self.project, 'managed-proj-1',
            access_grants=ready_p['access_grants'],
        )
        self.enterContext(patch.object(core, 'ANTIGRAVITY_CONFIG_DIR', self.cfg_dir, create=True))
        self.old_cfg_attr = getattr(autonomy_mod, 'DEFAULT_CONFIG_DIR', None)

    def _init_3agent_work(self, tid='w-3agent', *, discussion=True, claude_sid='claude-1',
                           codex_sid='codex-1', agy_sid='agy-1'):
        bridge_mod.touch_app(self.paths, self.project, '', pid=os.getpid())
        bridge_mod.bind_session(self.paths, 'claude', self.project, claude_sid)
        bridge_mod.bind_session(self.paths, 'codex', self.project, codex_sid)
        bridge_mod.bind_session(self.paths, 'antigravity', self.project, agy_sid)
        with redirect_stdout(io.StringIO()):
            core.cmd_new(agy3_fixtures._new_thread_args(
                tid, self.project, discussion=discussion, participants=list(agents_mod.AI_AGENTS),
            ))
        bridge_mod.touch_app(self.paths, self.project, tid, pid=os.getpid())
        return tid

    def _send_agy_human_turn(self, session='agy-1', step=10, offset_sec=5):
        ts = (datetime.now(timezone.utc) + timedelta(seconds=offset_sec)).strftime('%Y-%m-%dT%H:%M:%S.250000Z')
        transcript = self.root / f'agy-{session}-{step}.jsonl'
        transcript.write_text(
            json.dumps({
                'type': 'USER_INPUT', 'source': 'USER_EXPLICIT',
                'content': f'<USER_REQUEST>\nHuman turn {step}\n</USER_REQUEST>',
                'step_index': step, 'created_at': ts,
            }) + '\n',
            encoding='utf-8',
        )
        return agy_mod.handle_hook(self.paths, {
            'hookEventName': 'PreInvocation',
            'cwd': str(self.project),
            'conversationId': session,
            'transcriptPath': str(transcript),
            'lastUserInput': f'Human turn {step}',
        }, core=core)

    def _send_claude_human_turn(self, session='claude-1', prompt_id='p-1'):
        transcript = self.root / f'claude-{session}-{prompt_id}.jsonl'
        transcript.write_text(
            json.dumps({
                'type': 'user', 'sessionId': session, 'promptId': prompt_id,
                'origin': {'kind': 'human'}, 'turnOrigin': 'human', 'promptSource': 'sdk',
                'message': {'role': 'user', 'content': f'Human {prompt_id}'},
            }) + '\n',
            encoding='utf-8',
        )
        out, err = io.StringIO(), io.StringIO()
        payload = {
            'hook_event_name': 'UserPromptSubmit',
            'cwd': str(self.project),
            'session_id': session,
            'prompt_id': prompt_id,
            'transcript_path': str(transcript),
            'prompt': f'Human {prompt_id}',
        }
        with patch.object(core.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                redirect_stdout(out), redirect_stderr(err):
            code = core.cmd_hook(argparse.Namespace(timeout=0, listen=False))
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def _cli(argv):
        out = io.StringIO()
        with redirect_stdout(out):
            parsed = core.build_parser().parse_args(argv)
            parsed.func(parsed)
        return out.getvalue()

    def test_same_sid_human_prompt_preserves_autostart_grant_3agent(self):
        tid = self._init_3agent_work('n-preserves-disc')
        # Enable standing autonomy so we also confirm owner_activity survives same-SID prompts.
        req_auto = self.owner.prepare(str(self.project), tid, 'autonomy', on=True)
        self.assertEqual('saved', self.owner.execute(req_auto, confirmation=req_auto['confirmation'])['status'])

        # 1. Start N-round Discussion (3-agent, auto_start=True, force_start=True).
        req_disc = self.owner.prepare(
            str(self.project), tid, 'discussion', body='Thảo luận N 3 bên',
            audit_level='N', auto_start=True, force_start=True, participants=agents_mod.AI_AGENTS,
        )
        self.assertEqual('saved', self.owner.execute(req_disc, confirmation=req_disc['confirmation'])['status'])

        # Prepare a separate new-work launch preview to verify launch_snapshot survives same-SID human turns.
        req_launch = self.owner.prepare(
            str(self.project), None, 'new', body='New launch preview',
            launch_mode='all', launch_auto_start=True, participants=agents_mod.AI_AGENTS,
        )

        app_before = bridge_mod._read_app(self.paths, self.project)
        before_rev = app_before['binding_revision']
        before_agy_rev = app_before['antigravity_binding_revision']

        # Execute multiple same-SID human turns in both Antigravity and Claude.
        for step in (1, 2):
            self._send_agy_human_turn('agy-1', step=step, offset_sec=step)
            code, _, _ = self._send_claude_human_turn('claude-1', prompt_id=f'p-{step}')
            self.assertEqual(0, code)
            time.sleep(0.01)

        app_after = bridge_mod._read_app(self.paths, self.project)
        self.assertEqual(before_rev, app_after['binding_revision'])
        self.assertEqual(before_agy_rev, app_after['antigravity_binding_revision'])

        # owner_activity events were still recorded for both claude and antigravity.
        activities = [e for e in core._read_events(tid) if e.get('kind') == 'owner_activity']
        self.assertGreaterEqual(len([e for e in activities if e.get('agent') == 'antigravity']), 2)
        self.assertGreaterEqual(len([e for e in activities if e.get('agent') == 'claude']), 2)

        # launch_snapshot check still passes!
        self.owner._check(req_launch)

        # Discussion autostart_grant remains valid with force=True across Round 1 and Round 2.
        events = core._read_events(tid)
        g_disc = audit_mod.autostart_grant(events, 'discussion', app_after)
        self.assertIsNotNone(g_disc)
        self.assertTrue(g_disc['force'])

        # Advance Discussion Round 1 -> Round 2 ('preparing') and verify grant still holds.
        st_disc = audit_mod.audit_state(events, 'discussion')
        pkg = {'request': st_disc['request'], 'spec': 'Candidate Round 1', 'artifacts': {}}
        dig = audit_mod.package_digest(pkg)
        ctxs = {
            a: {'session_id': f'{a}-r1', 'bootstrap_sha256': 'a' * 64, 'native_transcript_sha256': 'b' * 64}
            for a in agents_mod.AI_AGENTS
        }
        core._append(core._thread_path(tid), {
            'kind': 'audit_round', 'from': 'app', 'origin': st_disc['origin'],
            'audit_round': 1, 'cycle': 1, 'attempt_id': 'att-r1',
            'package': pkg, 'input_digest': dig, 'contexts': ctxs,
        })
        for a in agents_mod.AI_AGENTS:
            core._append(core._thread_path(tid), {
                'kind': 'audit_report', 'from': a, 'origin': st_disc['origin'],
                'audit_round': 1, 'cycle': 1, 'attempt_id': 'att-r1',
                'session_id': f'{a}-r1', 'input_digest': dig,
                'verdict': 'issues', 'text': f'{a} found issues',
            })
        for a in agents_mod.AI_AGENTS:
            core._append(core._thread_path(tid), {
                'kind': 'audit_confirm', 'from': a, 'origin': st_disc['origin'],
                'audit_round': 1, 'cycle': 1, 'attempt_id': 'att-r1',
                'exchange_revision': 1, 'session_id': f'{a}-r1',
                'candidate_digest': dig, 'status': 'accepted', 'text': 'Agree round 1',
            })
        self.assertEqual(('preparing', 1), (
            audit_mod.audit_state(core._read_events(tid), 'discussion')['phase'],
            audit_mod.audit_state(core._read_events(tid), 'discussion')['audit_round'],
        ))
        self.assertIsNotNone(audit_mod.autostart_grant(core._read_events(tid), 'discussion', app_after))

        # Verify audit_reopen repairs legacy revision drift when owner_action is confirmed and pair matches.
        disp = audit_disp_mod.AuditDispatcher(self.paths, core=core)
        rec = disp.prepare(self.project, tid, 'discussion')
        disp.manager.expire_due(self.project, now=rec['deadline'] + 1)
        legacy_app = dict(app_after, binding_revision=before_rev + 7, antigravity_binding_revision=before_agy_rev + 7)
        bridge_mod._write_app_file(self.paths, bridge_mod.canonical_project(self.project), legacy_app)
        bridge_mod._write_antigravity_binding(
            self.paths, bridge_mod.canonical_project(self.project), 'agy-1', before_agy_rev + 7,
        )
        drifted_app = bridge_mod._read_app(self.paths, self.project)
        self.assertIsNone(audit_mod.autostart_grant(core._read_events(tid), 'discussion', drifted_app))
        reopen_req = self.owner.prepare(str(self.project), tid, 'audit_reopen', audit_scope='discussion')
        self.assertEqual('saved', self.owner.execute(reopen_req, confirmation=reopen_req['confirmation'])['status'])
        restored_grant = audit_mod.autostart_grant(core._read_events(tid), 'discussion', drifted_app)
        self.assertIsNotNone(restored_grant)
        self.assertEqual(drifted_app['binding_revision'], restored_grant['revisions']['binding_revision'])

        # 2. Close discussion thread and verify N-round Review grant also survives same-SID human turns.
        close_req = self.owner.prepare(str(self.project), tid, 'close')
        self.owner.execute(close_req, confirmation=close_req['confirmation'])
        tid_rev = self._init_3agent_work('n-preserves-rev', discussion=False)
        req_rev = self.owner.prepare(
            str(self.project), tid_rev, 'decision', body='CHỐT N 3 bên',
            plan=owner_mod.PLANS[0], assignee='Codex',
            audit_level='N', auto_start=True, force_start=True, participants=agents_mod.AI_AGENTS,
        )
        self.assertEqual('saved', self.owner.execute(req_rev, confirmation=req_rev['confirmation'])['status'])
        artifact = self.root / 'art.txt'
        artifact.write_bytes(b'artifact-v1')
        art_map = {'codex': {'type': 'files', 'files': [{'path': str(artifact), 'sha256': hashlib.sha256(b'artifact-v1').hexdigest()}]}}
        rev_idx = len(core.fold(core._read_events(tid_rev))['messages'])
        core._append(core._thread_path(tid_rev), {
            'kind': 'report', 'from': 'codex', 'decision_index': rev_idx,
            'cycle': 1, 'report_type': 'execution', 'status': 'done',
            'artifacts': art_map, 'text': 'Execution complete',
        })
        self.assertEqual('preparing', audit_mod.audit_state(core._read_events(tid_rev), 'review')['phase'])
        rev_app_before = bridge_mod._read_app(self.paths, self.project)
        self._send_agy_human_turn('agy-1', step=5, offset_sec=20)
        code_rev, _, _ = self._send_claude_human_turn('claude-1', prompt_id='p-rev-1')
        self.assertEqual(0, code_rev)
        rev_app_after = bridge_mod._read_app(self.paths, self.project)
        self.assertEqual(rev_app_before['binding_revision'], rev_app_after['binding_revision'])
        g_rev = audit_mod.autostart_grant(core._read_events(tid_rev), 'review', rev_app_after)
        self.assertIsNotNone(g_rev)
        self.assertTrue(g_rev['force'])

    def test_session_switch_and_aba_still_revokes_autostart_grant_and_standing_autonomy(self):
        tid = self._init_3agent_work('n-revoke')
        req_auto = self.owner.prepare(str(self.project), tid, 'autonomy', on=True)
        self.owner.execute(req_auto, confirmation=req_auto['confirmation'])
        req_disc = self.owner.prepare(
            str(self.project), tid, 'discussion', body='Revoke checks',
            audit_level='N', auto_start=True, participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req_disc, confirmation=req_disc['confirmation'])

        def issue_standing_compose():
            j_out = self._cli(['join', '--as', 'codex', '--project', str(self.project), '--session', 'codex-1'])
            j_fields = dict(l.split('=', 1) for l in j_out.splitlines() if l.startswith('TRAODOI_'))
            if 'TRAODOI_POST_COMMAND' in j_fields:
                Path(j_fields['TRAODOI_REPLY_FILE']).write_text('Sync reply before compose', encoding='utf-8')
                res = subprocess.run(j_fields['TRAODOI_POST_COMMAND'], shell=os.name != 'nt', capture_output=True, text=True, timeout=20)
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            elif 'TRAODOI_ACK_COMMAND' in j_fields:
                res = subprocess.run(j_fields['TRAODOI_ACK_COMMAND'], shell=os.name != 'nt', capture_output=True, text=True, timeout=20)
                self.assertEqual(0, res.returncode, res.stdout + res.stderr)
            out = self._cli(['compose', '--as', 'codex', '--project', str(self.project), '--session', 'codex-1'])
            fields = dict(l.split('=', 1) for l in out.splitlines() if l.startswith('TRAODOI_'))
            Path(fields['TRAODOI_REPLY_FILE']).write_text('Standing update', encoding='utf-8')
            return fields['TRAODOI_POST_COMMAND']

        # Case 1: Session switch A -> B revokes grant, launch_snapshot, and standing compose_grant.
        req_launch = self.owner.prepare(str(self.project), None, 'new', body='Launch', launch_mode='all', participants=agents_mod.AI_AGENTS)
        compose_cmd = issue_standing_compose()
        bridge_mod.bind_session(self.paths, 'antigravity', self.project, 'agy-2')
        app_b = bridge_mod._read_app(self.paths, self.project)
        self.assertIsNone(audit_mod.autostart_grant(core._read_events(tid), 'discussion', app_b))
        with self.assertRaises(ValueError):
            self.owner._check(req_launch)
        proc = subprocess.run(compose_cmd, shell=os.name != 'nt', capture_output=True, text=True, timeout=20)
        self.assertNotEqual(0, proc.returncode)

        # Switch back B -> A: A -> B -> A MUST still revoke!
        bridge_mod.bind_session(self.paths, 'antigravity', self.project, 'agy-1')
        app_aba = bridge_mod._read_app(self.paths, self.project)
        self.assertIsNone(audit_mod.autostart_grant(core._read_events(tid), 'discussion', app_aba))
        with self.assertRaises(ValueError):
            self.owner._check(req_launch)

        # Case 2: Re-prepare owner scope at current revisions, then do manual reconnect (join --bind, submitted_ns=None).
        req_disc2 = self.owner.prepare(
            str(self.project), tid, 'discussion', body='Revoke on manual bind',
            audit_level='N', auto_start=True, participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req_disc2, confirmation=req_disc2['confirmation'])
        req_launch2 = self.owner.prepare(str(self.project), None, 'new', body='Launch 2', launch_mode='all', participants=agents_mod.AI_AGENTS)
        compose_cmd2 = issue_standing_compose()
        bridge_mod.bind_session(self.paths, 'claude', self.project, 'claude-1')  # manual reconnect (submitted_ns=None)
        app_manual = bridge_mod._read_app(self.paths, self.project)
        self.assertGreater(app_manual['binding_revision'], app_aba['binding_revision'])
        self.assertIsNone(audit_mod.autostart_grant(core._read_events(tid), 'discussion', app_manual))
        with self.assertRaises(ValueError):
            self.owner._check(req_launch2)
        proc2 = subprocess.run(compose_cmd2, shell=os.name != 'nt', capture_output=True, text=True, timeout=20)
        self.assertNotEqual(0, proc2.returncode)

    def test_antigravity_audit_wake_survives_same_sid_prompt_in_scanning_and_comparing(self):
        fake_exe = self.root / 'agentapi.exe'
        fake_exe.write_bytes(b'stub')
        for phase, scenario in (
            ('scanning', 'same_sid_human'),
            ('comparing', 'same_sid_human'),
            ('comparing', 'manual_reconnect'),
            ('comparing', 'a_b_a'),
        ):
            with self.subTest(phase=phase, scenario=scenario):
                tid = self._init_3agent_work(f'wake-{phase}-{scenario}')
                try:
                    req = self.owner.prepare(
                        str(self.project), tid, 'discussion', body=f'Wake {phase} {scenario}',
                        audit_level='N', participants=agents_mod.AI_AGENTS,
                    )
                    self.owner.execute(req, confirmation=req['confirmation'])
                    st = audit_mod.audit_state(core._read_events(tid), 'discussion')
                    pkg = {'request': st['request'], 'spec': st['request'], 'artifacts': {}}
                    dig = audit_mod.package_digest(pkg)
                    ctxs = {
                        a: {'session_id': f'{a}-child-{phase}', 'bootstrap_sha256': 'a' * 64, 'native_transcript_sha256': 'b' * 64}
                        for a in agents_mod.AI_AGENTS
                    }
                    core._append(core._thread_path(tid), {
                        'kind': 'audit_round', 'from': 'app', 'origin': st['origin'],
                        'audit_round': 1, 'cycle': 1, 'attempt_id': f'att-{phase}-{scenario}',
                        'package': pkg, 'input_digest': dig, 'contexts': ctxs,
                    })
                    if phase == 'comparing':
                        for a in agents_mod.AI_AGENTS:
                            core._append(core._thread_path(tid), {
                                'kind': 'audit_report', 'from': a, 'origin': st['origin'],
                                'audit_round': 1, 'cycle': 1, 'attempt_id': f'att-{phase}-{scenario}',
                                'session_id': f'{a}-child-{phase}', 'input_digest': dig,
                                'verdict': 'issues', 'text': f'{a} compare trigger',
                            })
                    disp = audit_disp_mod.AuditDispatcher(self.paths, core=core)
                    child_sid = f'antigravity-child-{phase}'
                    st_live = audit_mod.audit_state(core._read_events(tid), 'discussion')
                    task = audit_mod.audit_task(st_live, 'antigravity', child_sid)
                    agy_mod.touch_sidecar(self.paths, project=self.project, agentapi_ready=True)
                    self.assertTrue(disp.queue_antigravity_recipient(self.project, child_sid))
                    wfile = agy_mod._audit_wake_file(self.paths, self.project, child_sid, task['task_key'])

                    if scenario == 'same_sid_human':
                        self._send_agy_human_turn('agy-1', step=99, offset_sec=10)
                        self._send_claude_human_turn('claude-1', prompt_id='p-99')
                    elif scenario == 'manual_reconnect':
                        bridge_mod.bind_session(self.paths, 'antigravity', self.project, 'agy-1')
                    else:
                        bridge_mod.bind_session(self.paths, 'antigravity', self.project, 'agy-tmp')
                        bridge_mod.bind_session(self.paths, 'antigravity', self.project, 'agy-1')

                    sent = []
                    def runner(command, **kw):
                        sent.append(command)
                        return subprocess.CompletedProcess(command, 0, stdout='ok', stderr='')

                    stats = agy_mod.process_sidecar_once(
                        self.paths, runner=runner, config_dir=self.cfg_dir,
                        env={'ANTIGRAVITY_AGENTAPI_EXE': str(fake_exe)},
                    )
                    final = bridge_mod.read_mapping(wfile)
                    if scenario == 'same_sid_human':
                        self.assertEqual((1, 0, 1, 'finished'), (len(sent), stats['audits_cancelled'], stats['audits_sent'], final['state']))
                    else:
                        self.assertEqual((0, 1, 0, 'cancelled'), (len(sent), stats['audits_cancelled'], stats['audits_sent'], final['state']))
                finally:
                    close_req = self.owner.prepare(str(self.project), tid, 'close')
                    self.owner.execute(close_req, confirmation=close_req['confirmation'])

    def test_ui_shows_manual_reason_and_open_parent_when_grant_absent(self):
        tid = self._init_3agent_work('n-ui-manual')
        # Case A: owner opted out (auto_start=False).
        req = self.owner.prepare(
            str(self.project), tid, 'discussion', body='Manual start disc',
            audit_level=2, auto_start=False, participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req, confirmation=req['confirmation'])
        flow = audit_ui_mod.AuditWorkflow(
            core, parent_notifier=lambda _: False, recipient_notifier=lambda *a: False,
        )
        ans0 = flow.tick(self.project)['discussion']
        self.assertEqual('awaiting_parent', ans0['status'])
        self.assertIn('Claude chính chưa ở trạng thái ĐANG NGHE', ans0['message'])

        # Make Codex & Antigravity ready and Claude card uncertain (awaiting Start).
        rec = flow.dispatch.manager.read(self.project)
        c_claim = flow.dispatch.claim(self.project, rec['request_id'], 'claude', rec['agents']['claude']['attempt_id'], 'claude-1')
        bridge_mod.write_mapping_atomic(c_claim['result_file'], {'status': 'uncertain', 'session_id': None, 'message': 'Card waiting Start'})
        flow.dispatch.finish(self.project, rec['request_id'], 'claude', rec['agents']['claude']['attempt_id'], 'claude-1')
        for peer in ('codex', 'antigravity'):
            parent_sid = 'agy-1' if peer == 'antigravity' else f'{peer}-1'
            p_claim = flow.dispatch.claim(self.project, rec['request_id'], peer, rec['agents'][peer]['attempt_id'], parent_sid)
            bridge_mod.write_mapping_atomic(p_claim['result_file'], {'status': 'created', 'session_id': f'{peer}-c1', 'message': 'ok'})
            flow.dispatch.finish(self.project, rec['request_id'], peer, rec['agents'][peer]['attempt_id'], parent_sid)
            rec = flow.dispatch.manager.read(self.project)
            rec['agents'][peer]['status'] = 'ready'
            rec['agents'][peer]['session'] = f'{peer}-c1'
            rec['agents'][peer]['dispatch']['native_proof'] = {
                'session_id': f'{peer}-c1',
                'bootstrap_sha256': rec['agents'][peer]['dispatch']['bootstrap_sha256'],
                'native_transcript_sha256': 'a' * 64,
            }
            flow.dispatch.manager._save(self.project, rec)

        ans1 = flow.tick(self.project)['discussion']
        self.assertEqual('awaiting_start', ans1['status'])
        self.assertFalse(ans1['auto_start'])
        self.assertIn('Tự Start đang tắt', ans1['message'])
        self.assertTrue(ans1['open_parent'])

        # Expired notice tells user not to press Start on old card and disables open_parent.
        rec = flow.dispatch.manager.read(self.project)
        with patch('traodoi_audit_ui._app_live', return_value=True), \
                patch('traodoi_audit_ui.time.time', return_value=rec['deadline'] + 1), \
                patch('traodoi_launch._clock', side_effect=lambda now=None: rec['deadline'] + 1 if now is None else now):
            ans_exp = flow.tick(self.project)['discussion']
        self.assertEqual('expired', ans_exp['status'])
        self.assertIn('Không bấm Start trên thẻ cũ', ans_exp['message'])
        self.assertFalse(ans_exp['open_parent'])

        # Also test grant revocation on a live scope + intent gating on open_parent.
        close_req = self.owner.prepare(str(self.project), tid, 'close')
        self.owner.execute(close_req, confirmation=close_req['confirmation'])
        tid2 = self._init_3agent_work('n-ui-manual-2')
        req2 = self.owner.prepare(
            str(self.project), tid2, 'discussion', body='Revoked grant test',
            audit_level=2, auto_start=True, participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req2, confirmation=req2['confirmation'])
        flow.tick(self.project)
        rec2 = flow.dispatch.manager.read(self.project)
        c2 = flow.dispatch.claim(self.project, rec2['request_id'], 'claude', rec2['agents']['claude']['attempt_id'], 'claude-1')
        bridge_mod.write_mapping_atomic(c2['result_file'], {'status': 'uncertain', 'session_id': None, 'message': 'Card waiting Start'})
        flow.dispatch.finish(self.project, rec2['request_id'], 'claude', rec2['agents']['claude']['attempt_id'], 'claude-1')
        for peer in ('codex', 'antigravity'):
            parent_sid = 'agy-1' if peer == 'antigravity' else f'{peer}-1'
            p2 = flow.dispatch.claim(self.project, rec2['request_id'], peer, rec2['agents'][peer]['attempt_id'], parent_sid)
            bridge_mod.write_mapping_atomic(p2['result_file'], {'status': 'created', 'session_id': f'{peer}-c2', 'message': 'ok'})
            flow.dispatch.finish(self.project, rec2['request_id'], peer, rec2['agents'][peer]['attempt_id'], parent_sid)
            rec2 = flow.dispatch.manager.read(self.project)
            rec2['agents'][peer]['status'] = 'ready'
            rec2['agents'][peer]['session'] = f'{peer}-c2'
            rec2['agents'][peer]['dispatch']['native_proof'] = {
                'session_id': f'{peer}-c2',
                'bootstrap_sha256': rec2['agents'][peer]['dispatch']['bootstrap_sha256'],
                'native_transcript_sha256': 'a' * 64,
            }
            flow.dispatch.manager._save(self.project, rec2)
        off = self.owner.prepare(str(self.project), tid2, 'audit_autostart', audit_scope='discussion', on=False)
        self.owner.execute(off, confirmation=off['confirmation'])
        ans2 = flow.tick(self.project)
        self.assertTrue(ans2['discussion']['open_parent'])
        self.assertIn('Tự Start đang tắt', ans2['discussion']['message'])
        Path(c2['ready_file']).with_name('start-intent.json').write_text('{}', encoding='utf-8')
        ans3 = flow.tick(self.project)['discussion']
        self.assertFalse(ans3['open_parent'])

    def test_discussion_round1_needs_user_and_stopped_shows_candidate_button_gui_and_telegram(self):
        # Verify both progress metadata / Telegram inline button and GUI button gating at Round 1 (count == 0).
        for end_mode in ('needs_user', 'audit_stop'):
            with self.subTest(end_mode=end_mode):
                ctrl_fix = telegram_fixtures.ControllerFixture()
                ctrl_fix.setUp()
                try:
                    tid = 'test'
                    with patch.object(core, 'ANTIGRAVITY_CONFIG_DIR', self.cfg_dir, create=True):
                        ctrl_fix.controller.owner = owner_mod.OwnerActions(core)
                        bridge_mod.touch_app(bridge_mod.RuntimePaths(ctrl_fix.home), ctrl_fix.project, tid, pid=os.getpid())
                        req = ctrl_fix.controller.owner.prepare(
                            ctrl_fix.project, tid, 'discussion', body='Check R1 candidate', audit_level='N',
                        )
                        ctrl_fix.controller.owner.execute(req)
                        st = audit_mod.audit_state(core._read_events(tid), 'discussion')
                        pkg = {'request': st['request'], 'spec': 'Round 1 Candidate SPEC', 'artifacts': {}}
                        dig = audit_mod.package_digest(pkg)
                        core._append(core._thread_path(tid), {
                            'kind': 'audit_round', 'from': 'app', 'origin': st['origin'],
                            'audit_round': 1, 'attempt_id': f'att-{end_mode}', 'cycle': 1,
                            'package': pkg, 'input_digest': dig,
                            'contexts': {
                                a: {'session_id': f'{a}-s1', 'bootstrap_sha256': 'a' * 64, 'native_transcript_sha256': 'b' * 64}
                                for a in ('claude', 'codex')
                            },
                        })
                        for a in ('claude', 'codex'):
                            core._append(core._thread_path(tid), {
                                'kind': 'audit_report', 'from': a, 'origin': st['origin'],
                                'audit_round': 1, 'attempt_id': f'att-{end_mode}', 'cycle': 1,
                                'session_id': f'{a}-s1', 'input_digest': dig,
                                'verdict': 'issues', 'text': f'{a} finding R1',
                            })
                        if end_mode == 'needs_user':
                            core._append(core._thread_path(tid), {
                                'kind': 'audit_confirm', 'from': 'claude', 'origin': st['origin'],
                                'audit_round': 1, 'attempt_id': f'att-{end_mode}', 'cycle': 1,
                                'exchange_revision': 1, 'session_id': 'claude-s1',
                                'candidate_digest': dig, 'status': 'needs_user', 'text': 'Need owner choice',
                            })
                        else:
                            stop_req = ctrl_fix.controller.owner.prepare(ctrl_fix.project, tid, 'audit_stop', audit_scope='discussion')
                            ctrl_fix.controller.owner.execute(stop_req)

                        ev = core._read_events(tid)
                        snap = audit_ui_mod.audit_snapshot(core, ctrl_fix.project, ev, thread=tid)['discussion']
                        self.assertEqual(0, snap['count'])
                        self.assertEqual(1, snap['audit_round'])
                        self.assertTrue(snap['has_candidate'])
                        res = audit_ui_mod.discussion_result(core, tid)
                        self.assertIsNotNone(res)
                        self.assertIn('Round 1 Candidate SPEC', res['body'])

                        # Check Telegram 'Cấu hình' button renders 'Xem kết quả rà' and clicking it shows the candidate.
                        ctrl_fix.select()
                        ctrl_fix.button('Cấu hình')
                        kb_texts = [
                            btn['text']
                            for _, rec_out in ctrl_fix.store.records('out-')
                            for row in rec_out.get('parameters', {}).get('reply_markup', {}).get('inline_keyboard', [])
                            for btn in row
                        ]
                        self.assertIn('Xem kết quả rà', kb_texts)
                        ctrl_fix.button('Xem kết quả rà')
                        sent_texts = '\n'.join(rec_out.get('parameters', {}).get('text', '') for _, rec_out in ctrl_fix.store.records('out-'))
                        self.assertIn('Round 1 Candidate SPEC', sent_texts)

                        # Verify GUI condition in traodoi.py uses audit_round > 0 and has_candidate.
                        src = Path(core.__file__).read_text(encoding='utf-8')
                        self.assertIn("discussion.get('audit_round',0)>0 and discussion.get('has_candidate')", src)
                finally:
                    ctrl_fix.tearDown()

    def test_notification_problem_clears_after_audit_read_receipt_and_stale_exchange_error(self):
        tid = self._init_3agent_work('n-bug6')
        req = self.owner.prepare(
            str(self.project), tid, 'discussion', body='Bug 6 checks',
            audit_level='N', participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req, confirmation=req['confirmation'])
        disp = audit_disp_mod.AuditDispatcher(self.paths, core=core)
        rec = disp.prepare(self.project, tid, 'discussion')
        for a in agents_mod.AI_AGENTS:
            parent_sid = 'agy-1' if a == 'antigravity' else f'{a}-1'
            disp.claim(self.project, rec['request_id'], a, rec['agents'][a]['attempt_id'], parent_sid)
            rec = disp.manager.read(self.project)
            rec['agents'][a]['status'] = 'ready'
            rec['agents'][a]['session'] = f'{a}-c1'
            rec['agents'][a]['dispatch']['native_proof'] = {
                'session_id': f'{a}-c1',
                'bootstrap_sha256': rec['agents'][a]['dispatch']['bootstrap_sha256'],
                'native_transcript_sha256': 'a' * 64,
            }
            disp.manager._save(self.project, rec)

        st = audit_mod.audit_state(core._read_events(tid), 'discussion')
        agy_task = audit_disp_mod.AuditDispatcher._first_task(rec, 'antigravity', 'antigravity-c1')
        codex_task = audit_disp_mod.AuditDispatcher._first_task(rec, 'codex', 'codex-c1')
        rec['agents']['antigravity']['dispatch']['audit_queue_error'] = {
            'task_key': agy_task['task_key'],
            'message': 'Temporary sidecar offline',
        }
        rec['agents']['codex']['dispatch']['audit_queue_error'] = {
            'task_key': codex_task['task_key'],
            'message': 'Temporary codex queue error',
        }
        disp.manager._save(self.project, rec)
        self.assertIsNotNone(audit_ui_mod._notification_problem(st, rec, paths=self.paths, core=core))

        # Write matching audit_read receipts for both; _notification_problem must clear to None!
        for agent, task in (('antigravity', agy_task), ('codex', codex_task)):
            rpath = core._audit_read_file(tid, task)
            rpath.parent.mkdir(parents=True, exist_ok=True)
            bridge_mod.write_mapping_atomic(rpath, {
                **core._audit_read_identity(tid, task),
                'at': core._now(),
            })
        self.assertIsNone(audit_ui_mod._notification_problem(st, rec, paths=self.paths, core=core))

        # Now test STALE_EXCHANGE_REVISION when submitting with old task_key after rev 1 -> rev 2.
        pkg1 = {'request': st['request'], 'spec': st['request'], 'artifacts': {}}
        dig1 = audit_mod.package_digest(pkg1)
        ctxs1 = {
            a: {'session_id': f'{a}-c1', 'bootstrap_sha256': 'a' * 64, 'native_transcript_sha256': 'b' * 64}
            for a in agents_mod.AI_AGENTS
        }
        core._append(core._thread_path(tid), {
            'kind': 'audit_round', 'from': 'app', 'origin': st['origin'],
            'audit_round': 1, 'cycle': 1, 'attempt_id': rec['request_id'],
            'package': pkg1, 'input_digest': dig1, 'contexts': ctxs1,
        })
        st1 = audit_mod.audit_state(core._read_events(tid), 'discussion')
        for a in agents_mod.AI_AGENTS:
            core._append(core._thread_path(tid), {
                'kind': 'audit_report', 'from': a, 'origin': st1['origin'],
                'audit_round': 1, 'cycle': 1, 'attempt_id': st1['attempt_id'],
                'session_id': f'{a}-c1', 'input_digest': st1['input_digest'],
                'verdict': 'issues', 'text': f'{a} first finding',
            })
        st_cmp1 = audit_mod.audit_state(core._read_events(tid), 'discussion')
        old_task = audit_mod.audit_task(st_cmp1, 'claude', 'claude-c1')
        # Record Codex advancing exchange_revision 1 -> 2 via new candidate proposal.
        new_pkg = {'request': st1['request'], 'spec': 'Updated candidate rev 2', 'artifacts': {}}
        core._append(core._thread_path(tid), {
            'kind': 'audit_candidate', 'from': 'app', 'origin': st1['origin'],
            'audit_round': 1, 'cycle': 1, 'attempt_id': st1['attempt_id'],
            'exchange_revision': 1, 'proposed_by': 'codex',
            'package': new_pkg, 'candidate_digest': audit_mod.package_digest(new_pkg),
        })
        body_f = self.root / 'stale_confirm.txt'
        sub_f = self.root / 'stale_confirm.json'
        body_f.write_text('KẾT QUẢ: Đồng ý\nBẰNG CHỨNG: OK\nCÒN VƯỚNG: Không', encoding='utf-8')
        sub_f.write_text('{"attach": []}', encoding='utf-8')
        parsed_stale = core.build_parser().parse_args([
            'audit-discussion', tid, '--as', 'claude', '--project', str(self.project),
            '--session', 'claude-c1', '--task-key', old_task['task_key'],
            '--operation', 'confirm', '--choice', 'accepted',
            '--file', str(body_f), '--submission-file', str(sub_f), '--check',
        ])
        with self.assertRaises(SystemExit) as cm:
            parsed_stale.func(parsed_stale)
        self.assertIn('STALE_EXCHANGE_REVISION', str(cm.exception))

        # Test legacy mode candidate reset on disputed round moving to preparing.
        legacy_owner = {
            'kind': 'message', 'from': 'user', 'owner_intent': 'discussion',
            'text': '[THẢO LUẬN]\nLegacy scope', 'owner_action_id': 'legacy-reset-act', 'audit_level': 2,
        }
        ev_leg = [legacy_owner]
        st_l0 = audit_mod.audit_state(ev_leg, 'discussion')
        p_init = {'request': st_l0['request'], 'spec': st_l0['request'], 'artifacts': {}}
        p_alt = {'request': st_l0['request'], 'spec': 'Rejected candidate spec', 'artifacts': {}}
        ev_leg.append({
            'kind': 'audit_round', 'from': 'app', 'origin': st_l0['origin'],
            'audit_round': 1, 'cycle': 1, 'attempt_id': 'leg-1',
            'package': p_init, 'input_digest': audit_mod.package_digest(p_init),
            'contexts': {a: {'session_id': f'{a}-l1', 'bootstrap_sha256': 'a' * 64, 'native_transcript_sha256': 'b' * 64} for a in ('claude', 'codex')},
        })
        for a in ('claude', 'codex'):
            ev_leg.append({
                'kind': 'audit_report', 'from': a, 'origin': st_l0['origin'],
                'audit_round': 1, 'cycle': 1, 'attempt_id': 'leg-1',
                'session_id': f'{a}-l1', 'input_digest': audit_mod.package_digest(p_init),
                'verdict': 'issues', 'text': 'issues',
            })
        ev_leg.append({
            'kind': 'audit_candidate', 'from': 'app', 'origin': st_l0['origin'],
            'audit_round': 1, 'cycle': 1, 'attempt_id': 'leg-1',
            'proposed_by': 'claude', 'package': p_alt, 'candidate_digest': audit_mod.package_digest(p_alt),
        })
        for a in ('claude', 'codex'):
            ev_leg.append({
                'kind': 'audit_confirm', 'from': a, 'origin': st_l0['origin'],
                'audit_round': 1, 'cycle': 1, 'attempt_id': 'leg-1',
                'session_id': f'{a}-l1', 'candidate_digest': audit_mod.package_digest(p_alt),
                'status': 'disputed', 'text': 'Dispute this alt spec',
            })
        st_l1 = audit_mod.audit_state(ev_leg, 'discussion')
        self.assertEqual('preparing', st_l1['phase'])
        self.assertIsNone(st_l1['candidate'])
        self.assertIsNone(st_l1['candidate_digest'])

    def test_render_readonly_history_external_blob_v2(self):
        docs_hist = {
            'exists': True,
            'project_id': 'proj-docs-v2',
            'manifest': {
                'schema': 2,
                'project_id': 'proj-docs-v2',
                'kind': 'docs',
                'base_checkpoint_hash': 'abcdef1234567890' * 4,
                'doc_files': [{'path': 'README.md'}, {'path': 'SPEC.md'}],
                'removed_files': [{'path': 'OLD.md'}],
                'excluded_items': ['tmp.log'],
            },
            'open_items': [],
            'threads': [],
            'attachments': [],
        }
        docs_text = sync_ui_mod.render_readonly_history_text(docs_hist)
        self.assertNotIn('None', docs_text)
        self.assertIn('external_blob v2', docs_text)
        self.assertIn('Số tệp tài liệu: 2', docs_text)
        self.assertIn('abcdef123456', docs_text)

        git_hist = {
            'exists': True,
            'project_id': 'proj-git-v2',
            'manifest': {
                'schema': 2,
                'project_id': 'proj-git-v2',
                'kind': 'git',
                'base_checkpoint_hash': '',
                'branch': 'main',
                'commit_sha': '1122334455667788' * 2 + '99001122',
                'tree_sha': 'aabbccddeeff0011' * 2 + '22334455',
            },
            'open_items': [],
            'threads': [],
            'attachments': [],
        }
        git_text = sync_ui_mod.render_readonly_history_text(git_hist)
        self.assertNotIn('None', git_text)
        self.assertIn('external_blob v2 (git)', git_text)
        self.assertIn('Nhánh: main', git_text)
        self.assertIn('112233445566', git_text)

        legacy_hist = {
            'exists': True,
            'project_id': 'proj-v1',
            'manifest': {
                'project_id': 'proj-v1',
                'rev': 3,
                'machine': 'host-a',
                'at': '2026-11-29T10:00:00Z',
                'branch': 'main',
                'commit_sha': '1234567890abcdef',
                'tree_sha': 'fedcba0987654321',
                'summary': 'Legacy ok',
            },
            'open_items': [],
            'threads': [],
            'attachments': [],
        }
        self.assertIn('Mốc rev 3', sync_ui_mod.render_readonly_history_text(legacy_hist))

    def test_bonus_a_retires_both_v1_and_v2_launch_stores_and_preserves_notified_ready(self):
        # 8a: V1 launches/ record from an earlier 2-agent scope must be retired so V2 launches_v2/ prepares cleanly.
        tid_v1 = 'n-bonus-v1'
        bridge_mod.touch_app(self.paths, self.project, '', pid=os.getpid())
        bridge_mod.bind_session(self.paths, 'claude', self.project, 'claude-1')
        bridge_mod.bind_session(self.paths, 'codex', self.project, 'codex-1')
        bridge_mod.bind_session(self.paths, 'antigravity', self.project, 'agy-1')
        with redirect_stdout(io.StringIO()):
            core.cmd_new(agy3_fixtures._new_thread_args(
                tid_v1, self.project, discussion=True, participants=['claude', 'codex'],
            ))
        bridge_mod.touch_app(self.paths, self.project, tid_v1, pid=os.getpid())
        req_v1 = self.owner.prepare(
            str(self.project), tid_v1, 'discussion', body='First 2-agent disc',
            audit_level=2, participants=('claude', 'codex'),
        )
        self.owner.execute(req_v1, confirmation=req_v1['confirmation'])
        disp = audit_disp_mod.AuditDispatcher(self.paths, core=core)
        disp.prepare(self.project, tid_v1, 'discussion')
        self.assertEqual('pending', disp.manager._read_active_from(self.project, v2=False)['status'])
        close_v1 = self.owner.prepare(str(self.project), tid_v1, 'close')
        self.owner.execute(close_v1, confirmation=close_v1['confirmation'])

        tid = 'n-bonus-a'
        with redirect_stdout(io.StringIO()):
            core.cmd_new(agy3_fixtures._new_thread_args(
                tid, self.project, discussion=True, participants=list(agents_mod.AI_AGENTS),
            ))
        bridge_mod.touch_app(self.paths, self.project, tid, pid=os.getpid())
        req1 = self.owner.prepare(
            str(self.project), tid, 'discussion', body='Superseded 3-agent disc',
            audit_level=2, participants=agents_mod.AI_AGENTS,
        )
        self.owner.execute(req1, confirmation=req1['confirmation'])
        # Verify both V1 and V2 active pointers behave cleanly once tick() retires V1.
        flow = audit_ui_mod.AuditWorkflow(
            core, parent_notifier=lambda _: False, recipient_notifier=lambda *a: False,
        )
        ans = flow.tick(self.project)['discussion']
        self.assertNotEqual('blocked', ans['status'])
        v1_old = disp.manager._read_active_from(self.project, v2=False)
        self.assertIsNotNone(v1_old)
        self.assertEqual('cancelled', v1_old['status'])
        # Also verify direct LaunchManager.cancel(v1_id) still works when V2 active.json already exists.
        v2_now = disp.manager._read_active_from(self.project, v2=True)
        self.assertIsNotNone(v2_now)
        v1_second = dict(v1_old, request_id='legacy-v1-concurrent', status='pending')
        bridge_mod.write_mapping_atomic(disp.manager._request_file_in(self.project, 'legacy-v1-concurrent', v2=False), v1_second)
        bridge_mod.write_mapping_atomic(disp.manager._active_file(self.project, v2=False), {'request_id': 'legacy-v1-concurrent'})
        cancelled_v1 = disp.manager.cancel(self.project, 'legacy-v1-concurrent')
        self.assertEqual('cancelled', cancelled_v1['status'])
        self.assertEqual(v2_now['request_id'], disp.manager._read_active_from(self.project, v2=True)['request_id'])

        # 8b: Already-ready notified Antigravity agent stays ready during AuditWorkflow.tick() even if extra SYSTEM_MESSAGE appears,
        # whereas tampered .notify.json still fails closed on direct collect().
        rec = disp.manager.read(self.project)
        app_data = self.root / 'agy-appdata'
        for a in agents_mod.AI_AGENTS:
            parent_sid = 'agy-1' if a == 'antigravity' else f'{a}-1'
            claim = disp.claim(self.project, rec['request_id'], a, rec['agents'][a]['attempt_id'], parent_sid)
            sid = f'{a}-child-ba'
            bridge_mod.write_mapping_atomic(claim['ready_file'], {**claim['identity'], 'session_id': sid, 'bootstrap_received': True})
            boot = bridge_mod.read_mapping(claim['bootstrap_file'])['text']
            if a == 'codex':
                codex_home = self.root / 'codex-home'
                p = codex_home / 'sessions/2026/11/30' / f'rollout-{sid}.jsonl'
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps({
                    'type': 'session_meta', 'payload': {'id': sid, 'session_id': sid, 'cwd': str(self.project),
                                                        'originator': 'Codex Desktop', 'source': 'vscode',
                                                        'thread_source': 'agent_created_thread',
                                                        'timestamp': datetime.now(timezone.utc).isoformat()}
                }) + '\n' + json.dumps({
                    'type': 'response_item', 'payload': {'type': 'function_call_output', 'name': 'create_thread',
                                                         'namespace': 'codex_app', 'output': f'<codex_delegation><source_thread_id>codex-1</source_thread_id><input>{boot}</input></codex_delegation>'}
                }) + '\n', encoding='utf-8')
            elif a == 'claude':
                claude_home = self.root / 'claude-home'
                p = claude_home / 'projects/fix' / f'{sid}.jsonl'
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps({
                    'type': 'user', 'sessionId': sid, 'cwd': str(self.project),
                    'entrypoint': 'claude-desktop', 'clientPlatform': 'desktop_app',
                    'timestamp': datetime.now(timezone.utc).isoformat(),
                    'message': {'role': 'user', 'content': boot},
                }) + '\n', encoding='utf-8')
            else:
                agy_dir = app_data / 'brain' / sid / '.system_generated/logs'
                agy_dir.mkdir(parents=True, exist_ok=True)
                agy_transcript = agy_dir / 'transcript.jsonl'
                now_iso = datetime.now(timezone.utc).isoformat()
                agy_transcript.write_text(json.dumps({
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': now_iso, 'content': f'<USER_REQUEST>\n{boot}\n</USER_REQUEST>',
                }) + '\n', encoding='utf-8')
                sc_id = agy3_fixtures.installer.standalone_sidecar_id(self.home, self.project)
                native_meta = agy3_fixtures._native_metadata_payload(
                    self.project, 'managed-proj-1', created_at=now_iso, session=sid, sidecar_id=sc_id,
                )['response']['conversationMetadata']['metadata']
                bridge_mod.write_mapping_atomic(claim['result_file'], {
                    'status': 'created', 'session_id': sid,
                    'project_id': 'managed-proj-1', 'sidecar_id': sc_id,
                    'native_metadata': native_meta,
                })
        with patch.dict(os.environ, {'CODEX_HOME': str(codex_home), 'CLAUDE_CONFIG_DIR': str(claude_home),
                                     'ANTIGRAVITY_APP_DATA_DIR': str(app_data)}):
            disp.collect(self.project, rec['request_id'], codex_home=codex_home, claude_home=claude_home, antigravity_app_data=app_data)
            self.assertEqual('ready', disp.manager.read(self.project)['status'])
            agy_mod.touch_sidecar(self.paths, project=self.project, agentapi_ready=True)
            self.assertTrue(disp.queue_antigravity_recipient(self.project, 'antigravity-child-ba'))
            # Append a second SYSTEM_MESSAGE (simulating tool/wake noise while child works).
            with agy_transcript.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps({'step_index': 2, 'source': 'SYSTEM_SDK', 'type': 'SYSTEM_MESSAGE',
                                     'created_at': datetime.now(timezone.utc).isoformat(), 'content': 'extra system msg'}) + '\n')
            # Passive AuditWorkflow.tick() must NOT demote notified ready Antigravity.
            ans_tick = flow.tick(self.project)['discussion']
            self.assertEqual('ready', disp.manager.read(self.project)['agents']['antigravity']['status'])
            self.assertNotIn('verifying', ans_tick['status'])

    def test_bonus_b_parent_card_call_multi_transcript_and_add_dir_context(self):
        # 9a: parent_card_call works when parent_session.jsonl appears in >1 project folder under claude_home/projects/.
        claude_home = self.root / 'claude-multi'
        p1 = claude_home / 'projects' / 'proj-a' / 'parent-multi.jsonl'
        p2 = claude_home / 'projects' / 'proj-b' / 'parent-multi.jsonl'
        p1.parent.mkdir(parents=True)
        p2.parent.mkdir(parents=True)
        p1.write_text(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'earlier session'}}) + '\n', encoding='utf-8')
        p2.write_text(
            json.dumps({
                'type': 'assistant', 'message': {'role': 'assistant', 'content': [{
                    'type': 'tool_use', 'id': 'toolu_multi_1', 'name': 'mcp__ccd_session__start_session',
                    'input': {'prompt': 'boot', 'title': 'Card Title', 'background': native_mod.CLAUDE_CARD_BACKGROUND,
                              'initiation': 'own_initiative', 'context': 'fresh', 'use_worktree': False},
                }]}
            }) + '\n' + json.dumps({
                'type': 'user', 'message': {'role': 'user', 'content': [{
                    'type': 'tool_result', 'tool_use_id': 'toolu_multi_1', 'content': 'ok',
                }]}
            }) + '\n',
            encoding='utf-8',
        )
        self.assertEqual('toolu_multi_1', autostart_mod.parent_card_call('parent-multi', 'boot', 'Card Title', claude_home=claude_home))
        # Adding a second distinct matching tool_use in p1 must still fail closed (None).
        p1.write_text(p2.read_text(encoding='utf-8').replace('toolu_multi_1', 'toolu_multi_2'), encoding='utf-8')
        self.assertIsNone(autostart_mod.parent_card_call('parent-multi', 'boot', 'Card Title', claude_home=claude_home))

        # 9b: parent_group (Windows) & parent_context (macOS) accept explicit additionalDirectories when worktreePath is absent.
        parent_ws = self.root / 'main-workspace'
        target_repo = self.root / 'added-repo'
        parent_ws.mkdir()
        target_repo.mkdir()
        data_root = self.root / 'claude-data'
        rec_dir = data_root / 'acct' / 'claude-code-sessions' / 'acct' / 'org'
        rec_dir.mkdir(parents=True)
        rec_file = rec_dir / 'local_11111111-2222-3333-4444-555555555555.json'
        base_rec = {
            'sessionId': 'local_11111111-2222-3333-4444-555555555555',
            'cliSessionId': 'parent-add-dir',
            'title': 'Multi Folder Parent',
            'cwd': str(parent_ws),
            'originCwd': str(parent_ws),
            'additionalDirectories': [str(target_repo)],
            'worktreePath': None,
            'isArchived': False,
        }
        rec_file.write_text(json.dumps(base_rec), encoding='utf-8')
        self.assertEqual('main-workspace', autostart_mod.parent_group('parent-add-dir', str(target_repo), data_root=data_root))
        self.assertIsNone(autostart_mod.parent_group('parent-add-dir', str(self.root / 'unrelated'), data_root=data_root))

        mac_sessions_root = data_root / 'acct' / 'claude-code-sessions'
        mac_ctx = mac_autostart_mod.parent_context('parent-add-dir', str(target_repo), data_root=mac_sessions_root)
        self.assertEqual({
            'title': 'Multi Folder Parent',
            'local_id': 'local_11111111-2222-3333-4444-555555555555',
            'group': 'main-workspace',
        }, mac_ctx)
        # With worktreePath set, BOTH Windows and macOS still refuse.
        rec_file.write_text(json.dumps({**base_rec, 'worktreePath': str(target_repo / '.worktrees/wt')}), encoding='utf-8')
        self.assertIsNone(autostart_mod.parent_group('parent-add-dir', str(target_repo), data_root=data_root))
        self.assertIsNone(mac_autostart_mod.parent_context('parent-add-dir', str(target_repo), data_root=mac_sessions_root))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_bonus_b_powershell_script_handles_minimized_and_no_unique_back(self):
        script = autostart_mod.helper_script({})
        compact = autostart_mod.compact_script(script)
        self.assertLess(len(base64.b64encode(compact.encode('utf-8'))), 32000)

        # Harness running the real Guard/start/nav/restore blocks when window starts minimized AND views0 is empty (Home tab).
        block_start = script.index("  Guard 'start'")
        block_end = script.index("}catch{ Done ($(if($out.intent)")
        body_block = script[block_start:block_end]
        helpers = script[script.index('function Done($status,$reason)'):script.index('function All($r){')] + \
                  script[script.index('function Rid($e){'):script.index('function Draft($all){')] + \
                  script[script.index('function Collapsed($g){'):script.index('function PaneOf(')] + \
                  script[script.index('function Same($e){'):script.index('function FocusNow(){')] + \
                  script[script.index('function Left(){'):script.index('try{\n  $procs')]

        def run_harness(idle_expr, intent_name):
            harness = (
                "$ErrorActionPreference='Stop'\n"
                "$P=[pscustomobject]@{mode='start';card_title='Card';parent_title='ParentChat';parent_group='proj';"
                "allow_nav=$true;force=$true;quiet=0;budget_until=0;min_idle=120;deadline=$null;ready_file='';"
                "app_file=(Join-Path $PSScriptRoot 'app.json');controller_pid=4242;"
                f"intent_file=(Join-Path $PSScriptRoot '{intent_name}');request_id='r1';attempt_id='a1'}}\n"
                "[IO.File]::WriteAllText($P.app_file,'{\"pid\":4242}')\n"
                "Add-Type -TypeDefinition @'\nusing System;\nusing System.Collections.Generic;\npublic static class TDA {\n"
                + autostart_fixtures.CONTROLLER_STUB +
                " public static List<int> Shows=new List<int>();\n"
                " public static bool Iconic=true;\n"
                " public static bool IsIconic(IntPtr h){ return Iconic; }\n"
                " public static bool ShowWindow(IntPtr h, int cmd){ Shows.Add(cmd); Iconic=(cmd==6); return true; }\n"
                f" public static double Idle(){{ {idle_expr} }}\n"
                " public static bool Desktop(){ return true; }\n"
                " public static IntPtr GetForegroundWindow(){ return new IntPtr(1); }\n"
                " public static bool SetForegroundWindow(IntPtr h){ return true; }\n"
                "}\n'@\n"
                "$T=[pscustomobject]@{Button='Button';Group='Group';Document='Document';Text='Text';Edit='Edit'}\n"
                "$EC='ec'; $IV='iv'; $hwnd=[IntPtr]::new(5); $claudePid=50; $global:opens=0; $global:invoked=0\n"
                "$out=[ordered]@{status='error';reason='';navigated=$false;intent=$false;view_restored=$null;draft_kept=$null;"
                "focus_restored=$null;foreground_restored=$null;group_expanded=$false;group_restored=$null;"
                "window_restored=$false;window_reminimized=$null;path='B';waited=$null;input_seen=$false;restore_skipped=$null;scrolled=$false;build='test'}\n"
                "$script:last=$null; $script:acted=$null; $script:endStatus='manual'; $script:endReason=''; $script:leftFg=$null; $script:leftFocus=$null; $script:foreign=$null; $script:findFence=$null\n"
                + helpers +
                "function Done($s,$r){ [Console]::Out.Write((@{status=$s;reason=$r;nav=$out.navigated;view_rest=$out.view_restored;win_rest=$out.window_restored;win_min=$out.window_reminimized;restore_skipped=$out.restore_skipped;shows=@([TDA]::Shows.ToArray());inv=$global:invoked}|ConvertTo-Json -Compress)); exit 0 }\n"
                "function All($r){ ,@() }\n"
                "function Views($all){ if($global:opens -gt 0){ ,@('ParentChat') } else { ,@() } }\n"
                "function Draft($all){ $null }\n"
                "function Blocked($all){ $null }\n"
                "function PaneOf($all,$title){ if($global:opens -gt 0){ 'pane' } else { $null } }\n"
                "function FindCard($title){ $script:findFence=$null; if($global:opens -gt 0){ ,@($script:card) } else { ,@() } }\n"
                "function Card($all){ ,@($script:card) }\n"
                "function Entry($all,$title){ if($title -eq 'ParentChat'){ ,@($script:row) } else { ,@() } }\n"
                "function GroupButtons($all,$leaf){ ,@() }\n"
                "function Focused(){ 'rid-owner' }\n"
                "function FocusNow(){ ,@('rid-owner', 77) }\n"
                "function Start-Sleep { param([int]$Milliseconds) Microsoft.PowerShell.Utility\\Start-Sleep -Milliseconds 15 }\n"
                "$patOpen=[pscustomobject]@{}; $patOpen|Add-Member -MemberType ScriptMethod -Name Invoke -Value { $global:opens++ }\n"
                "$script:row=[pscustomobject]@{Name='row'}\n"
                "$script:row|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($x) $patOpen }\n"
                "$patStart=[pscustomobject]@{}; $patStart|Add-Member -MemberType ScriptMethod -Name Invoke -Value { $global:invoked++ }\n"
                "$script:card=[pscustomobject]@{Current=[pscustomobject]@{IsOffscreen=$false};RuntimeId='rid-card'}\n"
                "$script:card|Add-Member -MemberType ScriptMethod -Name GetRuntimeId -Value { @('rid-card') }\n"
                "$script:card|Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { param($x) $patStart }\n"
                "try{\n" + body_block + "\n}catch{ Done 'error' $_.Exception.Message }\n"
            )
            script_file = self.root / f'{intent_name}.ps1'
            script_file.write_text(harness, encoding='utf-8-sig')
            done = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script_file)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            return json.loads(done.stdout.strip() or '{}'), done.stdout + done.stderr

        ans, out_raw = run_harness('return 200;', 'intent-1.json')
        self.assertEqual('invoked', ans.get('status'), out_raw)
        self.assertEqual(1, ans.get('inv'))
        self.assertTrue(ans.get('nav'))
        self.assertIs(False, ans.get('view_rest'))
        self.assertTrue(ans.get('win_rest'))
        self.assertTrue(ans.get('win_min'))
        self.assertIsNone(ans.get('restore_skipped'))
        self.assertEqual([9, 6], ans.get('shows'))

        # If owner moved mouse/keys right before restore_minimize, Quiet() aborts re-minimize cleanly.
        idle_calls_var = "if(Shows.Count > 0){ return 0.0; } return 200;"
        ans2, out_raw2 = run_harness(idle_calls_var, 'intent-2.json')
        self.assertEqual('invoked', ans2.get('status'), out_raw2)
        self.assertEqual(1, ans2.get('inv'))
        self.assertTrue(ans2.get('win_rest'))
        self.assertIsNone(ans2.get('win_min'))
        self.assertEqual('user_active:restore_minimize', ans2.get('restore_skipped'))
        self.assertEqual([9], ans2.get('shows'))


if __name__ == '__main__':
    unittest.main()
