"""Confirmed launch intent must survive native dispatch without duplicate sends."""
import argparse
import copy
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from xml.sax.saxutils import escape

import traodoi as core
from traodoi_bridge import RuntimePaths, bind_session, read_mapping, touch_app, write_mapping_atomic
from traodoi_launch import LaunchManager
from traodoi_owner import OwnerActions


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

    def test_claude_sdk_ready_after_uncertain_result_can_publish_without_resending(self):
        self.req=self.owner.prepare(str(self.project),None,'new',body='SDK transport',launch_mode='claude')
        self.stage();claim=self.claim('claude')
        write_mapping_atomic(claim['result_file'],dict(status='uncertain',session_id=None,
            message='Desktop suggestion awaits Start.'))
        self.dispatch.finish(self.project,self.req['action_id'],'claude',
            claim['identity']['attempt_id'],'old-claude')
        bootstrap=read_mapping(claim['bootstrap_file'])['text']
        content=('Background (from the session that started this one):\n'
            'TraoDoi: chỉ kiểm định danh theo bootstrap.\n\nTask:\n'
            +bootstrap.replace('<task-notification>','<\\~task-notification>')
                .replace('</task-notification>','<\\~/task-notification>')
            +'\n\nShared notes folder for this group of sessions (outside the repo; '
            "read siblings' notes there, leave hand-over notes or large findings there "
            'instead of pasting them into messages): '
            'C:\\Users\\fixture\\AppData\\Local\\Claude-Data\\claude_pzs8sxrjxfjjc'
            '\\side-session-notes\\local_122b16dd-ab70-494a-8057-7f5ffe76ec9a')
        home=Path(self.temp.name)/'claude-native'
        transcript=home/'projects/fixture/fresh-claude.jsonl'
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps(dict(type='user',sessionId='fresh-claude',
            cwd=str(self.project),entrypoint='claude-desktop',clientPlatform='desktop_app',
            promptSource='sdk',turnOrigin='sdk',timestamp=datetime.now(timezone.utc).isoformat(),
            message=dict(role='user',content=content)),ensure_ascii=False)+'\n',encoding='utf-8')
        self.ready(claim,session='fresh-claude')
        record=self.dispatch.collect(self.project,self.req['action_id'],claude_home=home)
        self.assertEqual('ready',record['status'])
        self.assertEqual('fresh-claude',record['agents']['claude']['session'])
        self.assertEqual('uncertain',record['agents']['claude']['dispatch']['state'])
        self.assertTrue(record['agents']['claude']['dispatch']['native_proof'])
        self.assertIsNone(self.dispatch.offer(self.project,'claude','old-claude'))
        self.assertEqual('old-claude',read_mapping(self.paths.app_file(self.project))['claude_session'])
        self.assertEqual('saved',self.owner.publish_launch(self.req,confirmation=self.req['confirmation'])['status'])
        app=read_mapping(self.paths.app_file(self.project))
        self.assertEqual(('fresh-claude','old-codex'),(app['claude_session'],app['codex_session']))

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
