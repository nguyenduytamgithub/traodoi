"""Regression tests for 3-agent launch claim invalidation, sidecar retry loop, and GUI unlock.

Covers BUG_REPORT_LAUNCH_CLAIM_STUCK_20261204:
1. 3-agent launch (codex, claude, antigravity): codex claims + becomes ready,
   then old thread control_revision changes before claude and antigravity claim.
2. antigravity_sidecar fails fast on unrecoverable claim() error without an
   infinite 1s retry loop or invoking agentapi new-conversation.
3. DesktopLaunchWorkflow.poll() invalidates stale pending launches immediately
   (whether poll runs before or after sidecar), releasing binding reservation
   without waiting 600s.
4. Real Tk GUI unlocks the composer & Send button immediately on invalidation
   while preserving the owner's unsent draft and displaying the reason.
5. Uncertain agents are never silently discarded on invalidation.
6. run_sidecar() exits cleanly when on-disk runtime-manifest.json is upgraded,
   preventing stale-binary control_revision drift across upgrades.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_launch_dispatch as dispatch_fixtures
import test_view_scroll as view_fixtures
import traodoi as core
import traodoi_antigravity as agy_mod
from traodoi_bridge import (
    RuntimePaths,
    bind_session,
    read_mapping,
    touch_app,
    write_mapping_atomic,
)
from traodoi_launch import LaunchManager, binding_reserved
from traodoi_launch_dispatch import DesktopLaunchWorkflow, LaunchDispatcher
from traodoi_owner import OwnerActions


class LaunchClaimStuckRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.home = root / 'home'
        self.project = root / 'proj'
        self.project.mkdir()
        self.orig = (core.BUS, core.THREADS)
        self.addCleanup(self._restore_core)
        core.BUS = str(self.home)
        core.THREADS = str(self.home / 'threads')
        self.paths = RuntimePaths(self.home)
        self.owner = OwnerActions(core)
        self.manager = LaunchManager(self.paths)
        self.dispatch = LaunchDispatcher(self.paths, owner=self.owner)

        # Seed an open old thread with 3-agent bindings and a live sidecar heartbeat.
        core.cmd_new(core.argparse.Namespace(
            title='Việc cũ', id='old-work', max_rounds=None, decider=None,
            debate=False, project=str(self.project), text='Nội dung việc cũ',
            file=None, from_gui=True, discussion=False, sender='user', by='user',
            participants=['claude', 'codex', 'antigravity'],
        ))
        touch_app(self.paths, self.project, 'old-work')
        bind_session(self.paths, 'claude', self.project, 'old-claude')
        bind_session(self.paths, 'codex', self.project, 'old-codex')
        bind_session(self.paths, 'antigravity', self.project, 'old-agy')
        agy_mod.touch_sidecar(self.paths, project=self.project, agentapi_ready=True, project_id='proj-id-1')

    def _restore_core(self):
        core.BUS, core.THREADS = self.orig

    def _make_codex_native(self, claim, session_id='fresh-codex'):
        from xml.sax.saxutils import escape
        codex_home = Path(self.temp.name) / 'codex-home'
        target = codex_home / 'sessions/2026/12/04' / f'rollout-fixture-{session_id}.jsonl'
        target.parent.mkdir(parents=True, exist_ok=True)
        bootstrap = read_mapping(claim['bootstrap_file'])['text']
        ts = datetime.now(timezone.utc).isoformat()
        rows = [
            {
                'type': 'session_meta',
                'payload': dict(
                    id=session_id,
                    session_id=session_id,
                    cwd=str(self.project),
                    originator='Codex Desktop',
                    source='vscode',
                    thread_source='agent_created_thread',
                    timestamp=ts,
                ),
            },
            {
                'type': 'response_item',
                'payload': dict(
                    type='function_call_output',
                    name='create_thread',
                    namespace='codex_app',
                    output=(
                        '<codex_delegation>\n'
                        '<source_thread_id>old-codex</source_thread_id>\n'
                        f'<input>{escape(bootstrap)}</input>\n'
                        '</codex_delegation>'
                    ),
                ),
            },
        ]
        target.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', encoding='utf-8')
        return codex_home

    def _stage_three_agent_launch(self):
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'):
            req = self.owner.prepare(
                str(self.project), None, 'new',
                body='Việc mới 3 agent',
                launch_mode='all',
                participants=('claude', 'codex', 'antigravity'),
            )
            flow = DesktopLaunchWorkflow(core, notifier=lambda _: False)
            started = flow.start(req, confirmation=req['confirmation'])
        self.assertEqual('preparing', started['status'])
        return flow, req

    def _make_codex_ready(self, req):
        offer = self.dispatch.offer(self.project, 'codex', 'old-codex')
        self.assertIsNotNone(offer)
        claim = self.dispatch.claim(self.project, offer['request_id'], 'codex', offer['attempt_id'], 'old-codex')
        codex_home = self._make_codex_native(claim)
        write_mapping_atomic(
            claim['ready_file'],
            {**claim['identity'], 'session_id': 'fresh-codex', 'bootstrap_received': True},
        )
        rec = self.dispatch.collect(self.project, req['action_id'], codex_home=codex_home)
        self.assertEqual('ready', rec['agents']['codex']['status'])
        self.assertEqual('pending', rec['agents']['claude']['status'])
        self.assertEqual('pending', rec['agents']['antigravity']['status'])
        return codex_home

    def _mutate_old_thread_control_revision(self):
        decision = self.owner.prepare(
            str(self.project), 'old-work', 'decision',
            body='CHỐT chen ngang trên việc cũ làm đổi control_revision',
            assignee='Chưa giao - chỉ ghi nhận',
            participants=('claude', 'codex', 'antigravity'),
        )
        res = self.owner.execute(decision, confirmation=decision['confirmation'])
        self.assertEqual('saved', res['status'])

    def test_three_agent_control_revision_drift_sidecar_fails_fast_no_infinite_loop_and_releases_launch(self):
        """Sidecar hits claim() error after codex is ready and old-work control_revision changed."""
        flow, req = self._stage_three_agent_launch()
        codex_home = self._make_codex_ready(req)
        self._mutate_old_thread_control_revision()

        # Run sidecar 5 consecutive ticks: must fail fast on tick 1 and NEVER loop or call agentapi.
        runner_calls = []
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'), \
                patch.object(agy_mod, 'resolve_agentapi_command', return_value=['agentapi-fake']):
            stats_list = []
            for _ in range(5):
                stats = agy_mod.process_sidecar_once(
                    self.paths,
                    project=self.project,
                    runner=lambda *a, **kw: runner_calls.append((a, kw)),
                    core=core,
                    touch_heartbeat=False,
                )
                stats_list.append(stats)

        self.assertEqual([], runner_calls, 'Sidecar must never invoke agentapi when claim fails')
        # Tick 1 records exactly 1 launch_claim error; ticks 2..5 record 0 errors!
        self.assertEqual(1, len(stats_list[0]['errors']))
        self.assertEqual('launch_claim', stats_list[0]['errors'][0]['stage'])
        self.assertIn('Điều phối đã thay đổi', stats_list[0]['errors'][0]['error'])
        for idx in range(1, 5):
            self.assertEqual([], stats_list[idx]['errors'], f'Tick {idx + 1} must not repeat launch_claim error')

        err_lines = (self.home / 'antigravity_sidecars' / 'errors.log').read_text(encoding='utf-8').splitlines()
        self.assertEqual(1, len(err_lines), 'errors.log must contain only 1 entry, not a 1s infinite loop')

        # Launch record is immediately terminal (cancelled + invalidated_reason), preserving codex ready receipt.
        rec = self.manager.read(self.project, req['action_id'])
        self.assertEqual('cancelled', rec['status'])
        self.assertIn('Điều phối đã thay đổi', rec.get('invalidated_reason', ''))
        self.assertEqual('ready', rec['agents']['codex']['status'])
        self.assertEqual('failed', rec['agents']['claude']['status'])
        self.assertEqual('failed', rec['agents']['antigravity']['status'])

        # Claude attempting a late claim is cleanly rejected.
        with self.assertRaises(ValueError):
            self.dispatch.claim(
                self.project, req['action_id'], 'claude',
                rec['agents']['claude']['attempt_id'], 'old-claude',
            )

        # Binding reservation is immediately released (no 600s lock!) and a fresh launch can start right away.
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'):
            self.assertFalse(binding_reserved(self.paths, self.project))
            polled = flow.poll(req, codex_home=codex_home)
            self.assertEqual('invalidated', polled['status'])
            self.assertFalse(polled['launch_active'])
            self.assertIn('Điều phối đã thay đổi', polled['message'])

            # Fresh launch immediately succeeds without waiting 600s.
            fresh_req = self.owner.prepare(
                str(self.project), None, 'new',
                body='Việc mới sau khi tự hủy bản cũ',
                launch_mode='all',
                participants=('claude', 'codex', 'antigravity'),
            )
            fresh_start = flow.start(fresh_req, confirmation=fresh_req['confirmation'])
            self.assertEqual('preparing', fresh_start['status'])

    def test_poll_before_sidecar_invalidates_immediately_without_waiting_600s(self):
        """Even if GUI poll() runs before sidecar (or in 2-agent launches), poll invalidates immediately."""
        flow, req = self._stage_three_agent_launch()
        codex_home = self._make_codex_ready(req)
        self._mutate_old_thread_control_revision()

        with patch('traodoi_autonomy.require_antigravity_runtime_ready'):
            polled = flow.poll(req, codex_home=codex_home)
        self.assertEqual('invalidated', polled['status'])
        self.assertFalse(polled['launch_active'])
        self.assertIn('Điều phối đã thay đổi', polled['message'])

        rec = self.manager.read(self.project, req['action_id'])
        self.assertEqual('cancelled', rec['status'])
        self.assertEqual('ready', rec['agents']['codex']['status'])
        self.assertEqual('failed', rec['agents']['claude']['status'])
        self.assertEqual('failed', rec['agents']['antigravity']['status'])

        # Sidecar running afterwards sees terminal record: 0 errors, 0 agentapi calls.
        runner_calls = []
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'), \
                patch.object(agy_mod, 'resolve_agentapi_command', return_value=['agentapi-fake']):
            stats = agy_mod.process_sidecar_once(
                self.paths, project=self.project,
                runner=lambda *a, **kw: runner_calls.append((a, kw)),
                core=core, touch_heartbeat=False,
            )
        self.assertEqual([], stats['errors'])
        self.assertEqual([], runner_calls)

    def test_invalidate_stale_preserves_uncertain_agent_while_stopping_pending_retries(self):
        """An agent with uncertain external send must never be silently discarded."""
        flow, req = self._stage_three_agent_launch()
        rec_before = self.manager.read(self.project, req['action_id'])
        self.manager.fail(
            self.project, req['action_id'], 'claude',
            rec_before['agents']['claude']['attempt_id'],
            'Không rõ đã gửi thẻ Claude hay chưa.', uncertain=True,
        )
        self._mutate_old_thread_control_revision()

        with patch('traodoi_autonomy.require_antigravity_runtime_ready'):
            polled = flow.poll(req)
        self.assertEqual('uncertain', polled['status'])
        self.assertTrue(polled['launch_active'])
        self.assertIn('Điều phối đã thay đổi', polled['message'])

        rec_after = self.manager.read(self.project, req['action_id'])
        self.assertEqual('uncertain', rec_after['status'])
        self.assertEqual('uncertain', rec_after['agents']['claude']['status'])
        self.assertEqual('failed', rec_after['agents']['antigravity']['status'])
        self.assertEqual('failed', rec_after['agents']['codex']['status'])

        # Sidecar sees antigravity is already failed -> zero retries.
        with patch('traodoi_autonomy.require_antigravity_runtime_ready'), \
                patch.object(agy_mod, 'resolve_agentapi_command', return_value=['agentapi-fake']):
            stats = agy_mod.process_sidecar_once(
                self.paths, project=self.project, core=core, touch_heartbeat=False,
            )
        self.assertEqual([], stats['errors'])

    def test_sidecar_exits_cleanly_when_disk_runtime_manifest_upgrades(self):
        """Prevents stale sidecar binaries (like 4.1.x vs 4.2.1 GUI) from causing control_revision drift."""
        identities = iter([('4.2.1', 'build-old'), ('4.2.2', 'build-new')])
        with patch.object(agy_mod, '_installed_runtime_identity', side_effect=lambda: next(identities)), \
                patch.object(agy_mod, 'process_sidecar_once', side_effect=AssertionError('should exit before processing')):
            rc = agy_mod.run_sidecar(self.paths, project=self.project, interval=0.2, once=False)
        self.assertEqual(0, rc)
        err_text = (self.home / 'antigravity_sidecars' / 'errors.log').read_text(encoding='utf-8')
        self.assertIn('sidecar_upgrade_exit', err_text)


class LaunchClaimStuckGuiUnlockTests(unittest.TestCase):
    def setUp(self):
        view_fixtures.ViewScrollTests.setUp(self)
        self.enterContext(patch('traodoi.queue_codex_once', return_value=core.QueueResult(0, 0, 'IDLE')))

    open_window = view_fixtures.ViewScrollTests.open_window
    drive = view_fixtures.ViewScrollTests.drive

    def _walk(self, parent):
        for widget in parent.winfo_children():
            yield widget
            yield from self._walk(widget)

    def test_gui_unlocks_send_button_and_keeps_draft_immediately_when_control_revision_changes(self):
        paths = RuntimePaths(self.home)
        touch_app(paths, self.project, 'long-read')
        bind_session(paths, 'claude', self.project, 'old-claude')
        bind_session(paths, 'codex', self.project, 'old-codex')
        bind_session(paths, 'antigravity', self.project, 'old-agy')
        agy_mod.touch_sidecar(paths, project=self.project, agentapi_ready=True, project_id='proj-gui')
        observed = {}

        def start_launch(root, _reading):
            widgets = list(self._walk(root))
            buttons = {str(w.cget('text')): w for w in widgets if w.winfo_class() == 'Button'}
            combos = [w for w in widgets if w.winfo_class() == 'TCombobox']
            group_combo = next(
                w for w in combos
                if 'Cả ba' in tuple(w.cget('values')) and 'Chưa giao - chỉ ghi nhận' not in tuple(w.cget('values'))
            )
            launch_combo = next(w for w in combos if 'Phiên hiện tại' in tuple(w.cget('values')))
            editor = next(w for w in widgets if w.winfo_class() == 'Text' and w.winfo_ismapped() and str(w.cget('state')) == 'normal')
            buttons['Việc mới'].invoke()
            group_combo.set('Cả ba')
            group_combo.event_generate('<<ComboboxSelected>>')
            launch_combo.set('Cả ba mới')
            editor.insert('1.0', 'Nháp 3 agent không được mất khi bị vô hiệu hóa')
            buttons['GỬI'].invoke()
            observed['state_while_pending'] = str(editor.cget('state'))
            observed['send_while_pending'] = str(buttons['GỬI'].cget('state'))
            observed['editor'] = editor
            observed['send_btn'] = buttons['GỬI']
            # Change control_revision on the replaced old thread while launch is pending!
            owner = OwnerActions(core)
            dec = owner.prepare(str(self.project), 'long-read', 'decision', body='CHỐT chen ngang trên việc cũ', assignee='Chưa giao - chỉ ghi nhận')
            self.assertEqual('saved', owner.execute(dec, confirmation=dec['confirmation'])['status'])
            return {}

        def check_unlocked(root, _reading):
            editor = observed['editor']
            send_btn = observed['send_btn']
            labels = [str(w.cget('text')) for w in self._walk(root) if w.winfo_class() == 'Label']
            observed['state_after_drift'] = str(editor.cget('state'))
            observed['send_after_drift'] = str(send_btn.cget('state'))
            observed['draft_after_drift'] = editor.get('1.0', 'end-1c')
            observed['labels'] = '\n'.join(labels)
            observed['record_status'] = LaunchManager(paths).read(self.project)['status']
            return {'done': True}

        with patch('tkinter.messagebox.askyesno', return_value=True), \
                patch('traodoi_autonomy.require_antigravity_runtime_ready'), \
                patch('traodoi_autonomy.check_antigravity_runtime_ready', return_value=[]), \
                patch('traodoi_launch_dispatch.LaunchDispatcher.queue_codex', return_value=False):
            res = self.drive([(900, start_launch), (1500, check_unlocked)])

        self.assertTrue(res.get('done'))
        self.assertEqual('disabled', observed['state_while_pending'])
        self.assertEqual('disabled', observed['send_while_pending'])
        # Immediately unlocked on the next poll tick (1.5s, NOT 600s!) and draft preserved!
        self.assertEqual('normal', observed['state_after_drift'])
        self.assertEqual('normal', observed['send_after_drift'])
        self.assertEqual('Nháp 3 agent không được mất khi bị vô hiệu hóa', observed['draft_after_drift'])
        self.assertEqual('cancelled', observed['record_status'])
        self.assertIn('Điều phối đã thay đổi', observed['labels'])


if __name__ == '__main__':
    unittest.main()
