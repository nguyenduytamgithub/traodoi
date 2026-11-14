"""Confirmed launch intent must survive native dispatch without duplicate sends."""
import argparse
import base64
import copy
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape

import traodoi as core
from traodoi_bridge import RuntimePaths, bind_session, read_mapping, touch_app, write_mapping_atomic
from traodoi_launch import LaunchManager
from traodoi_owner import OwnerActions



def assert_no_notification_after_deadline(test, record, parent):
    """Move only the launch clock across the deadline during real request validation."""
    dispatch = test.dispatch
    original_request = dispatch._request
    project = test.project
    request_file = dispatch.manager.request_file(project, record['request_id'])
    before = request_file.read_bytes()
    app_file = test.paths.app_file(project)
    app_before = app_file.read_bytes()
    for cross_after in (1, 2):
        with test.subTest(validations_before_expiry=cross_after):
            stamp = time.time()
            validations = 0

            def request(row, *, check=True):
                nonlocal stamp, validations
                confirmed = original_request(row, check=check)
                validations += 1
                if validations == cross_after:
                    stamp = record['deadline']
                return confirmed

            with patch('traodoi_launch._clock', side_effect=lambda now=None: stamp if now is None else now), \
                    patch.object(dispatch, '_request', side_effect=request):
                test.assertFalse(dispatch.take_notification(project, 'claude', parent))
            test.assertEqual(before, request_file.read_bytes())
            test.assertEqual(app_before, app_file.read_bytes())


class LaunchDispatchTests(unittest.TestCase):
    def setUp(self):
        from traodoi_launch_dispatch import LaunchDispatcher
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)/'Dự án riêng'
        self.project.mkdir()
        old = core.BUS
        self.addCleanup(core._set_bus, old)
        core._set_bus(Path(self.temp.name)/'bus')
        self.enterContext(redirect_stdout(io.StringIO()))
        core.cmd_new(argparse.Namespace(title='Cũ', sender='user', id='old-work',
            max_rounds=None, decider=None, debate=False, text='Giữ việc cũ', file=None,
            project=str(self.project), from_gui=True, discussion=False))
        self.paths = RuntimePaths(Path(core.BUS))
        touch_app(self.paths, self.project, 'old-work')
        for agent in ('claude', 'codex'):
            bind_session(self.paths, agent, self.project, 'old-'+agent)
        self.owner = OwnerActions(core)
        self.req = self.owner.prepare(str(self.project), None, 'new', body='Nháp có dấu\nDòng hai', launch_mode='both')
        self.manager = LaunchManager(self.paths)
        self.dispatch = LaunchDispatcher(self.paths, owner=self.owner)

    def stage(self):
        self.assertEqual('preparing', self.owner.execute(self.req, confirmation=self.req['confirmation'])['status'])
        return self.manager.read(self.project)

    def test_session_start_observes_launch_without_claim_or_notification(self):
        record = self.stage()
        write_mapping_atomic(self.paths.home / 'cursors' / 'claude.json', {'old-work': 1})
        file = self.manager.request_file(self.project, record['request_id'])
        before = file.read_bytes()
        payload = dict(hook_event_name='SessionStart', cwd=str(self.project),
                       session_id='old-claude', source='resume')
        output = io.StringIO()
        with patch.object(core.sys, 'stdin', io.StringIO(json.dumps(payload))), redirect_stdout(output):
            result = core.cmd_hook(argparse.Namespace(timeout=60, listen=False))
        self.assertEqual(0, result)
        context = json.loads(output.getvalue())['hookSpecificOutput']['additionalContext']
        self.assertIn('TRAODOI_JOIN_COMMAND=', context)
        self.assertEqual(before, file.read_bytes())

    def claim(self, agent='codex'):
        offer = self.dispatch.offer(self.project, agent, 'old-'+agent)
        return self.dispatch.claim(self.project, offer['request_id'], agent,
            offer['attempt_id'], 'old-'+agent)

    def native(self, claim, *, parent='old-codex', session='fresh-codex'):
        home = Path(self.temp.name)/'native'
        target = home/'sessions/2026/11/06'/('rollout-fixture-'+session+'.jsonl')
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = [{'type':'session_meta', 'payload':dict(id=session, session_id=session,
            cwd=str(self.project), originator='Codex Desktop', source='vscode',
            thread_source='agent_created_thread', timestamp=datetime.now(timezone.utc).isoformat())},
            {'type':'response_item', 'payload':dict(type='function_call_output',
                name='create_thread', namespace='codex_app', output='<codex_delegation>\n'
                '<source_thread_id>'+parent+'</source_thread_id>\n<input>'+
                escape(read_mapping(claim['bootstrap_file'])['text'])+'</input>\n</codex_delegation>')}]
        target.write_text(''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in rows), encoding='utf-8')
        return home

    def ready(self, claim, session='fresh-codex', **changes):
        value = {**claim['identity'], 'session_id':session, 'bootstrap_received':True}
        value.update(changes)
        write_mapping_atomic(claim['ready_file'], value)

    def finish(self, claim, status='created', **changes):
        body = dict(status=status, session_id='fresh-codex' if status=='created' else None,
                    message='Kết quả native', no_send=status=='failed')
        body.update(changes)
        write_mapping_atomic(claim['result_file'], body)
        return self.dispatch.finish(self.project, self.req['action_id'],
            'codex', claim['identity']['attempt_id'], 'old-codex')

    def test_expiry_while_validating_new_work_does_not_wake_or_stop_parent(self):
        assert_no_notification_after_deadline(self, self.stage(), 'old-claude')

    def test_binding_mismatch_at_second_validation_is_not_treated_as_expiry(self):
        record = self.stage()
        request_file = self.manager.request_file(self.project, record['request_id'])
        before = request_file.read_bytes()
        app_file = self.paths.app_file(self.project)
        original_request = self.dispatch._request

        def request(row, *, check=True):
            confirmed = original_request(row, check=check)
            app = read_mapping(app_file)
            app['binding_revision'] += 1
            write_mapping_atomic(app_file, app)
            return confirmed

        with patch.object(self.dispatch, '_request', side_effect=request):
            with self.assertRaisesRegex(ValueError, 'kết nối đã thay đổi'):
                self.dispatch.take_notification(self.project, 'claude', 'old-claude')
        self.assertEqual(before, request_file.read_bytes())

    @unittest.skipUnless(os.name == 'nt', 'native PowerShell transport is Windows-only')
    def test_claude_join_summary_points_to_full_claim_and_wake_scope(self):
        self.stage()
        args = argparse.Namespace(agent='claude', session='old-claude',
                                  command_prefix=[r'C:\Program Files\TraoDoi\TraoDoi.exe'])
        offer = core._desktop_launch_offer(args, self.project)
        # This is the retained owner line from the actual N1 parent's filtered join output.
        owner_summary = next(line[:400] for line in offer.splitlines() if line.startswith('Chủ đã'))
        self.assertIn('lượt wake', owner_summary)
        self.assertIn('kết quả join đầy đủ', owner_summary)
        self.assertIn('TRAODOI_DESKTOP_CLAIM_POWERSHELL_COMMAND', owner_summary)
        self.assertIn('own_initiative', owner_summary)
        self.assertIn('Nếu bộ duyệt từ chối, dừng', owner_summary)

    @unittest.skipUnless(os.name == 'nt', 'native PowerShell transport is Windows-only')
    def test_claude_can_read_frozen_claim_and_finish_before_running_them(self):
        self.stage()
        prefix = [r"C:\Program Files\Owner's Tools\TraoDoi.exe"]
        args = argparse.Namespace(agent='claude', session='old-claude', command_prefix=prefix)
        offer = core._desktop_launch_offer(args, self.project)
        metadata = dict(line.split('=', 1) for line in offer.splitlines() if line.startswith('TRAODOI_'))
        self.assertIn('TRAODOI_DESKTOP_CLAIM_POWERSHELL_COMMAND', metadata)
        claim = metadata['TRAODOI_DESKTOP_CLAIM_POWERSHELL_COMMAND']
        encoded = metadata['TRAODOI_DESKTOP_CLAIM_COMMAND'].split()[-1]
        self.assertEqual(claim, base64.b64decode(encoded).decode('utf-16le'))
        self.assertIn("'C:\\Program Files\\Owner''s Tools\\TraoDoi.exe'", claim)
        identity = json.loads(metadata['TRAODOI_DESKTOP_LAUNCH_OFFER'])
        self.assertIn('--request-id '+self.req['action_id'], claim)
        self.assertIn('--attempt-id '+identity['attempt_id'], claim)
        self.assertIn('--session old-claude', claim)
        self.assertNotIn('Nháp có dấu', offer)
        self.assertNotIn('TRAODOI_DESKTOP_CLAIM_POWERSHELL_COMMAND', core._desktop_launch_offer(
            argparse.Namespace(agent='codex', session='old-codex', command_prefix=prefix), self.project))

        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(0, core.cmd_desktop_launch(argparse.Namespace(cmd='desktop-claim',
                project=identity['project'], request_id=identity['request_id'], attempt_id=identity['attempt_id'],
                agent='claude', session='old-claude', command_prefix=prefix)))
        fields = dict(line.split('=', 1) for line in output.getvalue().splitlines() if line.startswith('TRAODOI_'))
        finish = fields['TRAODOI_DESKTOP_FINISH_POWERSHELL_COMMAND']
        encoded = fields['TRAODOI_DESKTOP_FINISH_COMMAND'].split()[-1]
        self.assertEqual(finish, base64.b64decode(encoded).decode('utf-16le'))
        self.assertIn(' desktop-finish ', finish)
        self.assertIn('--attempt-id '+identity['attempt_id'], finish)
        self.assertEqual(identity, json.loads(fields['TRAODOI_DESKTOP_LAUNCH_CLAIMED']))
        self.assertIn('TRAODOI_DESKTOP_CARD_JSON', fields)
        self.assertEqual('', core._desktop_launch_offer(args, self.project))

    def test_mac_claude_claim_uses_exact_native_card_without_synthetic_send(self):
        self.stage()
        args = argparse.Namespace(agent='claude', session='old-claude', project=self.project)
        with patch.object(core, '_mac_claude_launch', return_value=True, create=True):
            offer = core._desktop_launch_offer(args, self.project)
            self.assertIn('own_initiative', offer)
            self.assertNotIn('q-only', offer)
            identity = json.loads(next(line.split('=', 1)[1] for line in offer.splitlines()
                                       if line.startswith('TRAODOI_DESKTOP_LAUNCH_OFFER=')))
            args.cmd = 'desktop-claim'
            args.request_id, args.attempt_id = identity['request_id'], identity['attempt_id']
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, core.cmd_desktop_launch(args))
        self.assertNotIn('claude://code/new?q=', out.getvalue())
        self.assertIn('thư mục project gốc', out.getvalue())
        self.assertIn('TRAODOI_DESKTOP_FINISH_COMMAND=', out.getvalue())
        self.assertIn('TRAODOI_DESKTOP_CARD_JSON=', out.getvalue())
        state = read_mapping(self.paths.app_file(self.project))
        self.assertEqual('old-claude', state['claude_session'])
        self.assertEqual('old-work', state['channel'])

    def test_only_confirmed_selected_primary_gets_a_single_claim(self):
        self.assertIsNone(self.dispatch.offer(self.project, 'codex', 'old-codex'))
        self.stage()
        self.assertIsNone(self.dispatch.offer(self.project, 'codex', 'foreign-codex'))
        first = self.claim()
        self.assertEqual(str(self.project.resolve()).casefold(), first['identity']['project'].casefold())
        self.assertIsNone(self.dispatch.offer(self.project, 'codex', 'old-codex'))
        with self.assertRaises(ValueError):
            self.dispatch.claim(self.project, self.req['action_id'], 'codex',
                first['identity']['attempt_id'], 'old-codex')
        self.assertEqual('old-work', read_mapping(self.paths.app_file(self.project))['channel'])
        self.assertFalse((Path(core.THREADS)/(self.req['thread']+'.jsonl')).exists())

    def test_real_native_and_child_receipts_are_both_required_after_restart(self):
        self.stage()
        claim = self.claim()
        self.finish(claim)
        home = self.native(claim)
        self.assertEqual('pending', self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)['agents']['codex']['status'])
        self.ready(claim)
        from traodoi_launch_dispatch import LaunchDispatcher
        restarted = LaunchDispatcher(self.paths, owner=self.owner)
        record = restarted.collect(self.project, self.req['action_id'], codex_home=home)
        self.assertEqual('ready', record['agents']['codex']['status'])
        self.assertEqual('pending', record['status'])  # Claude still missing.
        self.assertEqual('old-codex', read_mapping(self.paths.app_file(self.project))['codex_session'])
        self.assertEqual(record, restarted.collect(self.project, self.req['action_id'], codex_home=home))

    def test_native_parent_mismatch_and_forged_child_identity_never_mark_ready(self):
        self.stage()
        claim = self.claim()
        self.finish(claim)
        home = self.native(claim, parent='someone-else')
        self.ready(claim)
        self.assertEqual('pending', self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)['agents']['codex']['status'])
        self.native(claim)
        self.ready(claim, binding_revision=900)
        self.assertEqual('pending', self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)['agents']['codex']['status'])
        self.ready(claim)
        self.assertEqual('ready', self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)['agents']['codex']['status'])

    def test_claim_crash_does_not_offer_or_send_again(self):
        self.stage()
        claim = self.claim()
        from traodoi_launch_dispatch import LaunchDispatcher
        restarted = LaunchDispatcher(self.paths, owner=self.owner)
        self.assertIsNone(restarted.offer(self.project, 'codex', 'old-codex'))
        self.assertEqual('pending', restarted.collect(self.project, self.req['action_id'])['agents']['codex']['status'])
        self.assertEqual('claimed', read_mapping(self.manager.request_file(self.project, self.req['action_id']))['agents']['codex']['dispatch']['state'])
        with self.assertRaises(ValueError):
            self.manager.retry(self.project, self.req['action_id'], 'codex')

    def test_parent_late_failure_cannot_downgrade_independently_proved_ready_child(self):
        self.stage()
        claim = self.claim()
        self.ready(claim)
        home = self.native(claim)
        self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)
        with self.assertRaises(ValueError):
            self.finish(claim, 'failed', message='Biên nhận cha đến muộn')
        self.assertEqual('ready', self.manager.read(self.project)['agents']['codex']['status'])

    def test_parent_created_result_after_child_ready_is_recorded_once_without_downgrade(self):
        self.stage()
        claim=self.claim()
        self.ready(claim)
        home=self.native(claim)
        self.dispatch.collect(self.project,self.req['action_id'],codex_home=home)
        record=self.finish(claim)
        self.assertEqual(('ready','created'),(record['agents']['codex']['status'],record['agents']['codex']['dispatch']['state']))
        with self.assertRaises(ValueError):
            self.finish(claim)

    def test_parent_result_after_publication_cannot_steal_a_later_reservation(self):
        self.req=self.owner.prepare(str(self.project),None,'new',body='Nhanh',launch_mode='codex')
        self.stage()
        claim=self.claim()
        self.ready(claim)
        home=self.native(claim)
        self.dispatch.collect(self.project,self.req['action_id'],codex_home=home)
        self.assertEqual('saved',self.owner.publish_launch(self.req,confirmation=self.req['confirmation'])['status'])
        later=self.owner.prepare(str(self.project),None,'new',body='Yêu cầu sau',launch_mode='claude')
        self.assertEqual('preparing',self.owner.execute(later,confirmation=later['confirmation'])['status'])
        pending=self.manager.read(self.project)
        app=self.paths.app_file(self.project).read_bytes()
        self.assertEqual('published',self.finish(claim)['status'])
        self.assertEqual(pending,self.manager.read(self.project))
        self.assertEqual(app,self.paths.app_file(self.project).read_bytes())

    def test_ready_context_redirected_before_publication_loses_readiness(self):
        self.stage()
        claim = self.claim()
        self.finish(claim)
        self.ready(claim)
        home = self.native(claim)
        self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)
        self.native(claim, parent='wrong-parent-after-ready')
        record = self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)
        self.assertEqual('uncertain', record['agents']['codex']['status'])
        self.assertIsNone(record['agents']['codex']['session'])
        self.assertEqual('old-work', read_mapping(self.paths.app_file(self.project))['channel'])

    def test_failure_without_explicit_no_send_proof_cannot_enable_retry(self):
        self.stage()
        claim = self.claim()
        with self.assertRaises(ValueError):
            self.finish(claim, 'failed', no_send=False)
        self.assertEqual('pending', self.manager.read(self.project)['agents']['codex']['status'])

    def test_definite_no_send_failure_needs_explicit_retry_and_new_attempt_files(self):
        self.stage()
        claim = self.claim()
        self.finish(claim, 'failed', session_id=None, message='Không có công cụ Desktop; chưa gọi mở/gửi.')
        self.assertEqual('failed', self.manager.read(self.project)['agents']['codex']['status'])
        self.assertIsNone(self.dispatch.offer(self.project, 'codex', 'old-codex'))
        self.manager.retry(self.project, self.req['action_id'], 'codex')
        fresh = self.claim()
        self.assertNotEqual(claim['ready_file'], fresh['ready_file'])
        self.assertNotEqual(claim['identity']['attempt_id'], fresh['identity']['attempt_id'])
        with self.assertRaises(ValueError):
            self.finish(claim)

    def test_uncertain_external_send_cannot_retry_but_can_be_reconciled_with_proof(self):
        self.stage()
        claim = self.claim()
        self.finish(claim, 'uncertain', message='Công cụ không trả kết quả chắc chắn.')
        with self.assertRaises(ValueError):
            self.manager.retry(self.project, self.req['action_id'], 'codex')
        # Child proof can reconcile an unknown send without another external call.
        home = self.native(claim)
        self.ready(claim)
        self.assertEqual('ready', self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)['agents']['codex']['status'])

    def test_cancel_binding_change_and_expiry_reject_late_results(self):
        for change in ('cancel', 'binding', 'expiry'):
            with self.subTest(change=change):
                record = self.manager.read(self.project)
                if record:
                    self.manager.cancel(self.project, record['request_id'])
                self.req = self.owner.prepare(str(self.project), None, 'new', body='Mới', launch_mode='codex')
                self.stage()
                claim = self.claim()
                self.finish(claim)
                home = self.native(claim)
                self.ready(claim)
                if change=='cancel':
                    self.manager.cancel(self.project, self.req['action_id'])
                elif change=='binding':
                    app = read_mapping(self.paths.app_file(self.project))
                    app['binding_revision'] += 1
                    write_mapping_atomic(self.paths.app_file(self.project), app)
                else:
                    record = self.manager.read(self.project)
                    record['deadline'] = time.time()-1
                    write_mapping_atomic(self.manager.request_file(self.project, self.req['action_id']), record)
                with self.assertRaises(ValueError):
                    self.dispatch.collect(self.project, self.req['action_id'], codex_home=home)
                self.assertEqual('old-work', read_mapping(self.paths.app_file(self.project))['channel'])

    def test_consuming_join_offers_generated_claim_but_never_claims_on_the_agents_behalf(self):
        self.stage()
        output = []
        self.assertEqual(0,core.main(['--home',str(self.paths.home),'join','--as','codex',
            '--project',str(self.project),'--session','old-codex'],output_writer=output.append))
        self.assertIn('TRAODOI_DESKTOP_LAUNCH_OFFER=', ''.join(output))
        self.assertIn('TRAODOI_DESKTOP_CLAIM_COMMAND=', ''.join(output))
        self.assertIsNotNone(self.dispatch.offer(self.project,'codex','old-codex'))
        foreign=[]
        core.main(['--home',str(self.paths.home),'join','--as','codex',
            '--project',str(self.project),'--session','foreign'],output_writer=foreign.append)
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_OFFER=', ''.join(foreign))

    def join_text(self, agent, session):
        output = []
        self.assertEqual(0, core.main(['--home', str(self.paths.home), 'join', '--as', agent,
            '--project', str(self.project), '--session', session], output_writer=output.append))
        return ''.join(output)

    def test_join_closes_with_one_due_block_for_the_offered_parent(self):
        # 4.0.7 P1 (#286/#250): the offer printed only in the preamble was missed.
        record = self.stage()
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                text = self.join_text(agent, 'old-'+agent)
                tail = text.rstrip().splitlines()
                due = [i for i, line in enumerate(tail) if line == 'TRAODOI_DESKTOP_LAUNCH_DUE=YES']
                self.assertEqual(1, len(due), text[-800:])
                block = dict(line.split('=', 1) for line in tail[due[0]:] if line.startswith('TRAODOI_'))
                self.assertEqual(agent, block['TRAODOI_DESKTOP_LAUNCH_DUE_AGENT'])
                self.assertEqual(datetime.fromtimestamp(record['deadline']).astimezone().isoformat(timespec='seconds'),
                                 block['TRAODOI_DESKTOP_LAUNCH_DUE_DEADLINE'])
                self.assertIn(block['TRAODOI_DESKTOP_LAUNCH_DUE_FIELD'],
                              ('TRAODOI_DESKTOP_CLAIM_COMMAND', 'TRAODOI_DESKTOP_CLAIM_POWERSHELL_COMMAND'))
                self.assertIn(block['TRAODOI_DESKTOP_LAUNCH_DUE_FIELD']+'=', text)
                self.assertEqual(1, text.count('TRAODOI_DESKTOP_CLAIM_COMMAND='))
                if 'USER_REPLY_DUE=' in text:
                    self.assertGreater(text.index('TRAODOI_DESKTOP_LAUNCH_DUE=YES'), text.rindex('USER_REPLY_DUE='))

    def test_no_due_block_for_a_foreign_or_expired_offer(self):
        record = self.stage()
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_DUE', self.join_text('claude', 'foreign'))
        record['deadline'] = time.time()-1
        write_mapping_atomic(self.manager.request_file(self.project, record['request_id']), record)
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_DUE', self.join_text('claude', 'old-claude'))

    def test_level_one_work_has_no_audit_status_line(self):
        # 4.0.7 P3: level 1 stays the default and shows no independent-audit status.
        self.assertNotIn('TRAODOI_AUDIT_STATUS', self.join_text('codex', 'old-codex'))

    def test_no_due_block_after_the_parent_claimed(self):
        self.stage()
        self.claim('claude')
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_DUE', self.join_text('claude', 'old-claude'))

    def test_due_block_is_dropped_when_the_offer_ends_during_render(self):
        # Codex 08:46 #2: the closing block must still be valid after the messages render.
        record = self.stage()
        original = core._render_read
        def render(args):
            result = original(args)
            path = self.manager.request_file(self.project, record['request_id'])
            value = read_mapping(path)
            value['status'] = 'cancelled'
            write_mapping_atomic(path, value)
            return result
        with patch.object(core, '_render_read', side_effect=render):
            text = self.join_text('claude', 'old-claude')
        self.assertIn('TRAODOI_DESKTOP_LAUNCH_OFFER=', text)
        self.assertNotIn('TRAODOI_DESKTOP_LAUNCH_DUE', text)

    def test_peek_due_reads_one_snapshot_and_keeps_its_deadline(self):
        # Codex 08:46 #2: deadline and pending state come from the single record that passed the offer checks.
        record = self.stage()
        with patch.object(self.dispatch.manager, '_read', wraps=self.dispatch.manager._read) as read:
            due = self.dispatch.peek_due(self.project, 'claude', 'old-claude')
        self.assertEqual(1, read.call_count)
        self.assertEqual(record['deadline'], due['deadline'])

    def test_reminder_rechecks_the_offer_after_scope_resolution(self):
        # Codex 09:03 #2: a cancel while session_project resolves must not still remind.
        record = self.stage()
        resolve = core.session_project
        def cancelling(*args, **kwargs):
            path = self.manager.request_file(self.project, record['request_id'])
            value = read_mapping(path)
            value['status'] = 'cancelled'
            write_mapping_atomic(path, value)
            return resolve(*args, **kwargs)
        with patch.object(core, 'session_project', side_effect=cancelling):
            self.assertEqual('', self.pretool('old-claude'))

    def test_reminder_needs_the_hook_project_itself(self):
        # Codex 08:46 #1: a different open project must not borrow the old project's offer.
        self.stage()
        other = Path(self.temp.name)/'Dự án khác đang mở'
        other.mkdir()
        touch_app(self.paths, other, 'other-work')
        self.assertEqual('', self.pretool('old-claude', cwd=other))
        self.assertIn('TRAODOI_DESKTOP_LAUNCH_DUE:', self.pretool('old-claude'))

    def pretool(self, session, cwd=None):
        payload = dict(hook_event_name='PreToolUse', cwd=str(cwd or self.project), session_id=session,
                       tool_name='Bash', tool_input={'command': 'echo busy'})
        output = io.StringIO()
        with patch.object(core.sys, 'stdin', io.StringIO(json.dumps(payload))), redirect_stdout(output):
            self.assertEqual(0, core.cmd_hook(argparse.Namespace(timeout=60, listen=False)))
        return output.getvalue()

    def test_busy_parent_gets_one_short_reminder_before_each_tool_without_taking_the_offer(self):
        # 4.0.7 P2: #286 had 35 PreToolUse hooks and none mentioned the pending offer.
        record = self.stage()
        file = self.manager.request_file(self.project, record['request_id'])
        before = file.read_bytes()
        context = json.loads(self.pretool('old-claude'))['hookSpecificOutput']
        self.assertEqual('PreToolUse', context['hookEventName'])
        text = context['additionalContext']
        self.assertTrue(text.startswith('TRAODOI_DESKTOP_LAUNCH_DUE:'), text)
        self.assertIn('TRAODOI_JOIN_COMMAND=', text)
        self.assertNotIn('desktop-claim', text)
        self.assertNotIn('TRAODOI_DESKTOP_CLAIM', text)
        self.assertLessEqual(len(text.splitlines()), 2)
        self.assertEqual(before, file.read_bytes(), 'a reminder never takes the Stop notification')
        self.assertIsNotNone(self.dispatch.offer(self.project, 'claude', 'old-claude'))

    def test_no_tool_reminder_for_foreign_claimed_or_expired_offers(self):
        record = self.stage()
        self.assertEqual('', self.pretool('foreign'))
        self.claim('claude')
        self.assertEqual('', self.pretool('old-claude'))

    def test_no_tool_reminder_after_expiry(self):
        record = self.stage()
        record['deadline'] = time.time()-1
        write_mapping_atomic(self.manager.request_file(self.project, record['request_id']), record)
        self.assertEqual('', self.pretool('old-claude'))

    def test_claim_and_finish_cli_use_only_frozen_files_and_never_publish(self):
        self.stage()
        offer=self.dispatch.offer(self.project,'codex','old-codex')
        arguments=['--as','codex','--project',str(self.project),'--session','old-codex',
            '--request-id',offer['request_id'],'--attempt-id',offer['attempt_id']]
        output=io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(0,core.main(['--home',str(self.paths.home),'desktop-claim',*arguments]))
        claim=read_mapping(self.manager.request_file(self.project,self.req['action_id']))['agents']['codex']['dispatch']
        self.assertIn('TRAODOI_DESKTOP_FINISH_COMMAND=',output.getvalue())
        self.assertIn('TRAODOI_DESKTOP_BOOTSTRAP_FILE=',output.getvalue())
        # The Claude start-card background is fixed by TraoDoi, never written by the parent.
        self.assertIn('\nTRAODOI_DESKTOP_CARD_BACKGROUND=Phiên Desktop mới của TraoDoi. Chỉ thực hiện '
            'nguyên văn nhiệm vụ bootstrap bên dưới.\n',output.getvalue())
        for words in ('own_initiative','context=fresh','use_worktree=false','TRAODOI_DESKTOP_CARD_BACKGROUND'):
            self.assertIn(words,output.getvalue().split('TRAODOI_DESKTOP_FINISH_COMMAND=')[1])
        write_mapping_atomic(claim['result_file'],dict(status='failed',no_send=True,
            session_id=None,message='Không có công cụ; chưa gọi gửi.'))
        with redirect_stdout(output):
            self.assertEqual(0,core.main(['--home',str(self.paths.home),'desktop-finish',*arguments]))
        self.assertIn('TRAODOI_DESKTOP_RESULT_SAVED=',output.getvalue())
        self.assertEqual('old-work',read_mapping(self.paths.app_file(self.project))['channel'])
        with redirect_stdout(output):
            self.assertEqual(2,core.main(['--home',str(self.paths.home),'desktop-finish',*arguments]))

    def test_launch_only_wake_is_compact_once_per_attempt_and_does_not_change_cursors(self):
        self.stage()
        before = {str(path.relative_to(self.paths.home)):path.read_bytes()
            for path in (self.paths.home/'cursors').rglob('*') if path.is_file()}
        calls=[]
        def send(arguments,**options):
            calls.append(arguments)
            self.assertLess(len(arguments[-1]),600)
            self.assertIn('[TRAODOI_WAKE]',arguments[-1])
            files=list((self.paths.home/'codex_wake_instructions').glob('*.txt'))
            self.assertTrue(files,'wake instructions must exist before queue')
        self.assertTrue(self.dispatch.queue_codex(self.project,executable='fixture-codex',runner=send))
        self.assertFalse(self.dispatch.queue_codex(self.project,executable='fixture-codex',runner=send))
        self.assertEqual(1,len(calls))
        self.assertEqual(before,{str(path.relative_to(self.paths.home)):path.read_bytes()
            for path in (self.paths.home/'cursors').rglob('*') if path.is_file()})
        self.assertIsNotNone(self.dispatch.offer(self.project,'codex','old-codex'))

    def test_claude_listener_receives_launch_without_fabricating_a_channel_message(self):
        from traodoi_bridge import wait_for_unread
        self.stage()
        core.main(['--home',str(self.paths.home),'join','--as','claude','--project',str(self.project),
            '--session','old-claude'],output_writer=lambda _:None)
        histories={p.name:p.read_bytes() for p in Path(core.THREADS).glob('*.jsonl')}
        wake=wait_for_unread(self.paths,self.project,'old-claude',timeout=0,
            launch_pending=lambda:self.dispatch.take_notification(self.project,'claude','old-claude'))
        self.assertTrue(wake)
        self.assertFalse(wait_for_unread(self.paths,self.project,'old-claude',timeout=0,
            launch_pending=lambda:self.dispatch.take_notification(self.project,'claude','old-claude')))
        self.assertEqual(histories,{p.name:p.read_bytes() for p in Path(core.THREADS).glob('*.jsonl')})

    def test_both_launch_and_message_wakes_preserve_the_exact_isolated_home_join_command(self):
        from traodoi_bridge import queue_codex_once
        self.stage()
        join=core._shell_command(['fixture-traodoi','--home',str(self.paths.home),
            'join','--as','codex','--project',str(self.project),'--session','old-codex'])
        calls=[]
        result=queue_codex_once(self.paths,self.project,executable='fixture-codex',
            runner=lambda arguments,**options:calls.append(arguments),join_command=join)
        self.assertEqual('QUEUED',result.status)
        self.assertTrue(self.dispatch.queue_codex(self.project,executable='fixture-codex',
            runner=lambda arguments,**options:calls.append(arguments),join_command=join))
        self.assertEqual(2,len(calls))
        files=list((self.paths.home/'codex_wake_instructions').glob('*.txt'))
        self.assertEqual(2,len(files))
        for path in files:
            self.assertIn('TRAODOI_JOIN_COMMAND='+join,path.read_text(encoding='utf-8'))
        self.assertTrue(all(len(arguments[-1])<600 for arguments in calls))


if __name__ == '__main__':
    unittest.main()
