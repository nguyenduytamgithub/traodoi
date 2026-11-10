"""Telegram launch intent stays revocable until actual joint publication."""
import unittest
import os
from unittest.mock import patch

import test_telegram_actions as fixtures
import test_launch_dispatch as native_fixtures
import traodoi as core
from traodoi_bridge import RuntimePaths,bind_session,read_mapping,touch_app
from traodoi_launch import LaunchManager
from traodoi_launch_dispatch import LaunchDispatcher
from traodoi_telegram_ui import DesktopBridge


class TelegramLaunchTests(unittest.TestCase):
    text=fixtures.ControllerFixture.text
    button=fixtures.ControllerFixture.button
    select=fixtures.ControllerFixture.select
    jobs=fixtures.ControllerFixture.jobs

    def setUp(self):
        fixtures.ControllerFixture.setUp(self)
        self.enterContext(patch('traodoi_launch_dispatch.LaunchDispatcher.queue_codex',return_value=False))
        self.paths=RuntimePaths(self.home)
        touch_app(self.paths,self.project,'test')
        for agent in ('claude','codex'):
            bind_session(self.paths,agent,self.project,'old-'+agent)
        self.manager=LaunchManager(self.paths)
        self.selected=['test']
        self.bridge=DesktopBridge(core,self.store,str(self.project),'window',
            get_thread=lambda:self.selected[0],select_thread=lambda sid:self.selected.__setitem__(0,sid),
            launch_project=lambda _:None)
        self.bridge.publish(now=100)
        self.select()

    def prepare(self):
        self.button('Việc mới')
        self.text('Giữ nháp điện thoại\nDòng hai')
        self.button('Xem trước')
        self.button('Chọn phiên')
        self.button('Codex mới')
        self.button('Gửi')

    def confirm(self):
        self.prepare()
        self.button('Xác nhận')
        return self.jobs()[0]

    def claim(self,job):
        self.temp=self.tmp
        self.req=job['payload']['request']
        self.dispatch=LaunchDispatcher(self.paths,owner=self.controller.owner)
        offer=self.dispatch.offer(self.project,'codex','old-codex')
        return self.dispatch.claim(self.project,offer['request_id'],'codex',offer['attempt_id'],'old-codex')

    def last_text(self):
        rows=sorted((record.get('order',0),record) for _,record in self.store.records('out-'))
        return rows[-1][1].get('parameters',{}).get('text','')

    @unittest.skipUnless(__import__('sys').platform=='win32','Auto-Start exists only on Windows')
    def test_new_work_with_claude_shows_and_toggles_its_own_auto_start(self):
        # SPEC 4.0.3 M2: same wording and default as Desktop; the flag is in the fingerprint.
        self.button('Việc mới')
        self.text('Mở phiên Claude mới')
        self.button('Xem trước')
        self.button('Chọn phiên')
        self.button('Claude mới')
        self.button('Gửi')
        self.assertIn('Tự Start phiên Claude mới: BẬT',self.last_text())
        self.button('Tự Start phiên mới: Tắt')
        self.assertIn('Tự Start phiên Claude mới: TẮT',self.last_text())
        self.button('Xác nhận')
        request=self.jobs()[0]['payload']['request']
        self.assertIs(False,request['payload']['launch_auto_start'])
        self.assertEqual(request['fingerprint'],self.controller.owner._fingerprint(request))

    def test_codex_only_new_work_has_no_auto_start(self):
        self.prepare()
        self.assertNotIn('Tự Start phiên Claude mới',self.last_text())
        self.button('Xác nhận')
        self.assertNotIn('launch_auto_start',self.jobs()[0]['payload']['request']['payload'])

    def test_mode_is_frozen_and_changing_draft_rejects_the_old_confirmation(self):
        self.prepare()
        before=len(self.jobs())
        self.text('Thêm phạm vi sau xem trước')
        self.button('Xác nhận')
        self.assertEqual(before,len(self.jobs()))
        self.assertFalse(self.manager.read(self.project))
        self.button('Xem trước')
        self.button('Gửi')
        self.button('Xác nhận')
        req=self.jobs()[0]['payload']['request']
        self.assertEqual(('codex','telegram'),(req['payload']['launch_mode'],req['payload']['launch_source']))
        self.assertIn('Thêm phạm vi',req['payload']['draft_text'])

    def test_preparing_is_not_saved_and_cancel_keeps_the_phone_draft(self):
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        self.assertEqual('preparing',self.store.read('result-'+job['id'])['status'])
        self.controller.sync_events(now=100)
        self.assertEqual(job['id'],self.store.read('session')['draft']['pending_job'])
        self.button('Hủy mở phiên')
        self.bridge.process_jobs(now=100)
        self.controller.sync_events(now=100)
        draft=self.store.read('session')['draft']
        self.assertEqual(['Giữ nháp điện thoại\nDòng hai'],draft['parts'])
        self.assertNotIn('pending_job',draft)
        self.assertEqual('cancelled',self.manager.read(self.project)['status'])
        self.assertEqual('test',read_mapping(self.paths.app_file(self.project))['channel'])

    def test_expired_preparation_is_terminal_and_releases_the_phone_draft(self):
        # SPEC V6.5 C: past the deadline the request ends as expired; no manual cleanup.
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        self.controller.sync_events(now=100)
        late=self.manager.read(self.project)['deadline']+1
        with patch('traodoi_launch._clock',side_effect=lambda now=None:late if now is None else now):
            self.bridge.process_jobs(now=100)
        result=self.store.read('result-'+job['id'])
        self.assertEqual('expired',result['status'])
        self.assertIn('Hết hạn',result['message'])
        self.assertFalse(result['launch_active'])
        self.assertEqual('expired',self.manager.read(self.project)['status'])
        self.controller.sync_events(now=100)
        draft=self.store.read('session')['draft']
        self.assertNotIn('pending_job',draft)
        self.assertEqual(['Giữ nháp điện thoại\nDòng hai'],draft['parts'])
        notified=self.store.read('result-'+job['id'])
        self.bridge.process_jobs(now=100)
        self.assertEqual(notified,self.store.read('result-'+job['id']))

    def test_cancel_queued_before_first_gui_apply_prevents_any_reservation(self):
        job=self.confirm()
        self.button('Hủy mở phiên')
        self.bridge.process_jobs(now=100)
        self.assertFalse(self.manager.read(self.project))
        self.assertEqual('cancelled',self.store.read('result-'+job['id'])['status'])
        self.assertEqual(['test'],core.active_thread_ids(str(self.project)))

    def test_revocation_during_preparing_cancels_without_clearing_or_publishing(self):
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        cfg=self.store.settings()
        self.store.write('settings',{**cfg,'enabled':False})
        self.bridge.process_jobs(now=100)
        self.assertEqual('rejected',self.store.read('result-'+job['id'])['status'])
        self.assertEqual('cancelled',self.manager.read(self.project)['status'])
        self.assertIn('Giữ nháp',str(self.store.read('session')['draft']))
        self.assertEqual('test',read_mapping(self.paths.app_file(self.project))['channel'])

    def test_final_native_receipt_updates_progress_and_only_then_clears_the_phone_draft(self):
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        self.controller.sync_events(now=100)
        claim=self.claim(job)
        home=native_fixtures.LaunchDispatchTests.native(self,claim)
        native_fixtures.LaunchDispatchTests.ready(self,claim)
        with patch.dict(os.environ,{'CODEX_HOME':str(home)}):
            self.bridge.process_jobs(now=100)
        self.assertEqual('saved',self.store.read('result-'+job['id'])['status'])
        self.assertIsNotNone(self.store.read('session')['draft'])
        self.controller.sync_events(now=100)
        self.assertIsNone(self.store.read('session').get('draft'))
        self.assertEqual(job['payload']['request']['thread'],self.selected[0])
        self.assertEqual(self.selected[0],read_mapping(self.paths.app_file(self.project))['channel'])
        count=len(self.store.records('out-'))
        self.controller.sync_events(now=100)
        self.assertEqual(count,len(self.store.records('out-')),'unchanged progress was notified twice')

    def test_retry_requires_confirmation_and_changes_only_the_failed_attempt_once(self):
        from traodoi_bridge import write_mapping_atomic
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        claim=self.claim(job)
        write_mapping_atomic(claim['result_file'],dict(status='failed',session_id=None,no_send=True,
            message='Chưa có công cụ, chưa mở/gửi.'))
        self.dispatch.finish(self.project,self.req['action_id'],'codex',claim['identity']['attempt_id'],'old-codex')
        self.bridge.process_jobs(now=100)
        self.controller.sync_events(now=100)
        before=self.manager.read(self.project)
        self.button('Thử lại Codex')
        self.assertEqual(before,self.manager.read(self.project))
        update=self.button('Xác nhận thử lại')
        self.bridge.process_jobs(now=100)
        after=self.manager.read(self.project)
        self.assertEqual('pending',after['agents']['codex']['status'])
        self.assertNotEqual(before['agents']['codex']['attempt_id'],after['agents']['codex']['attempt_id'])
        update['update_id']=1000
        self.controller.handle_update(update,now=100)
        self.bridge.process_jobs(now=100)
        self.assertEqual(after,self.manager.read(self.project))
        self.assertIsNotNone(self.store.read('session')['draft'])

    def test_queued_cancel_wins_before_ready_collection_on_the_next_gui_tick(self):
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        self.controller.sync_events(now=100)
        claim=self.claim(job)
        home=native_fixtures.LaunchDispatchTests.native(self,claim)
        native_fixtures.LaunchDispatchTests.ready(self,claim)
        self.button('Hủy mở phiên')
        with patch.dict(os.environ,{'CODEX_HOME':str(home)}):
            self.bridge.process_jobs(now=100)
        self.assertEqual('cancelled',self.store.read('result-'+job['id'])['status'])
        self.assertEqual('test',read_mapping(self.paths.app_file(self.project))['channel'])

    def test_late_saved_receipt_does_not_move_the_gui_back_from_a_newer_work_item(self):
        job=self.confirm()
        self.bridge.process_jobs(now=100)
        claim=self.claim(job)
        home=native_fixtures.LaunchDispatchTests.native(self,claim)
        native_fixtures.LaunchDispatchTests.ready(self,claim)
        with patch.dict(os.environ,{'CODEX_HOME':str(home)}):
            self.bridge.process_jobs(now=100)
        old=self.store.read('result-'+job['id'])
        from traodoi_bridge import write_mapping_atomic
        self.store.write('result-'+job['id'],{**old,'status':'preparing'})
        later=self.controller.owner.prepare(str(self.project),None,'new',body='Việc mới hơn')
        self.assertEqual('saved',self.controller.owner.execute(later,confirmation=later['confirmation'])['status'])
        self.selected[0]=later['thread']
        touch_app(self.paths,self.project,later['thread'])
        self.bridge.process_jobs(now=100)
        self.assertEqual(later['thread'],self.selected[0])
        self.assertEqual(later['thread'],read_mapping(self.paths.app_file(self.project))['channel'])


if __name__=='__main__':
    unittest.main()
