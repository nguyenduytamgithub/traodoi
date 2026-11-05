"""The GUI/Telegram receiver shares one launch lifecycle and saved receipt."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_launch_dispatch as fixtures
from traodoi_bridge import read_mapping, write_mapping_atomic
from traodoi_launch_dispatch import LaunchDispatcher


class LaunchWorkflowTests(unittest.TestCase):
    setUp=fixtures.LaunchDispatchTests.setUp
    claim=fixtures.LaunchDispatchTests.claim
    native=fixtures.LaunchDispatchTests.native
    ready=fixtures.LaunchDispatchTests.ready
    finish=fixtures.LaunchDispatchTests.finish

    def workflow(self):
        from traodoi_launch_dispatch import DesktopLaunchWorkflow
        return DesktopLaunchWorkflow(self.owner.core,notifier=lambda _:False)

    def test_start_resume_and_cancel_preserve_original_draft_and_work(self):
        flow=self.workflow()
        self.assertEqual('needs_confirmation',flow.start(self.req)['status'])
        self.assertEqual('preparing',flow.start(self.req,confirmation=self.req['confirmation'])['status'])
        self.assertEqual('Nháp có dấu\nDòng hai',self.req['payload']['draft_text'])
        self.assertEqual(self.req,flow.pending(self.project))
        self.assertEqual('preparing',self.workflow().poll(self.req)['status'])
        self.assertEqual('cancelled',flow.cancel(self.req)['status'])
        self.assertIsNone(flow.pending(self.project))
        self.assertEqual('old-work',read_mapping(self.paths.app_file(self.project))['channel'])

    def test_claimed_pending_poll_does_not_rehash_owner_attachments_or_notify_again(self):
        flow=self.workflow()
        flow.start(self.req,confirmation=self.req['confirmation'])
        self.claim('claude');self.claim('codex')
        with patch('traodoi_attachments.validate_attachments') as validate,patch.object(flow,'notifier') as notify:
            self.assertEqual('preparing',flow.poll(self.req)['status'])
        validate.assert_not_called()
        notify.assert_not_called()

    def test_publication_still_revalidates_attachments_after_cheap_pending_poll(self):
        flow=self.workflow()
        self.req=self.owner.prepare(str(self.project),None,'new',body='Check again',launch_mode='codex')
        flow.start(self.req,confirmation=self.req['confirmation'])
        claim=self.claim();home=self.native(claim);self.ready(claim)
        with patch('traodoi_attachments.validate_attachments',side_effect=ValueError('Attachment changed')) as validate:
            answer=flow.poll(self.req,codex_home=home)
        self.assertEqual('rejected',answer['status'])
        validate.assert_called()
        self.assertEqual('old-work',read_mapping(self.paths.app_file(self.project))['channel'])

    def test_local_gui_resume_cannot_publish_a_telegram_request_without_its_account_checks(self):
        flow=self.workflow()
        self.req=self.owner.prepare(str(self.project),None,'new',body='Từ điện thoại',
            launch_mode='codex',launch_source='telegram')
        flow.start(self.req,confirmation=self.req['confirmation'])
        self.assertIsNone(flow.pending(self.project,source='local'))
        self.assertEqual(self.req,flow.pending(self.project,source='telegram'))

    def test_proved_codex_context_is_published_once_only_after_same_request_validation(self):
        flow=self.workflow()
        self.req=self.owner.prepare(str(self.project),None,'new',body='Gửi đúng nháp',launch_mode='codex')
        flow.start(self.req,confirmation=self.req['confirmation'])
        claim=self.claim()
        self.finish(claim)
        home=self.native(claim)
        self.ready(claim)
        answer=flow.poll(self.req,codex_home=home)
        self.assertEqual('saved',answer['status'])
        app=read_mapping(self.paths.app_file(self.project))
        self.assertEqual((self.req['thread'],'old-claude','fresh-codex'),
            (app['channel'],app['claude_session'],app['codex_session']))
        history=(Path(self.owner.core.THREADS)/(self.req['thread']+'.jsonl')).read_bytes()
        self.assertEqual(answer,self.workflow().poll(self.req,codex_home=home))
        self.assertEqual(history,(Path(self.owner.core.THREADS)/(self.req['thread']+'.jsonl')).read_bytes())

    def test_changed_preview_and_missing_current_primary_never_publish(self):
        flow=self.workflow()
        self.req=self.owner.prepare(str(self.project),None,'new',body='Không đổi đích',launch_mode='codex')
        flow.start(self.req,confirmation=self.req['confirmation'])
        changed=copy.deepcopy(self.req)
        changed['payload']['text']='Sửa ngoài bản xem trước'
        self.assertEqual('rejected',flow.poll(changed)['status'])
        flow.cancel(self.req)
        app=read_mapping(self.paths.app_file(self.project))
        app['codex_session']=None
        write_mapping_atomic(self.paths.app_file(self.project),app)
        self.req=self.owner.prepare(str(self.project),None,'new',body='Chưa kết nối',launch_mode='codex')
        answer=flow.start(self.req,confirmation=self.req['confirmation'])
        self.assertEqual('failed',answer['status'])
        self.assertIn('kết nối',answer['message'])
        self.assertEqual('old-work',read_mapping(self.paths.app_file(self.project))['channel'])

    def test_retry_only_failed_side_and_keeps_request_body(self):
        flow=self.workflow()
        flow.start(self.req,confirmation=self.req['confirmation'])
        claim=self.claim()
        self.finish(claim,'failed',message='Không có công cụ, chưa gửi.')
        before=self.manager.read(self.project)
        self.assertEqual('needs_confirmation',flow.retry(self.req,'codex')['status'])
        self.assertEqual('preparing',flow.retry(self.req,'codex',confirmation=self.req['confirmation'])['status'])
        after=self.manager.read(self.project)
        self.assertNotEqual(before['agents']['codex']['attempt_id'],after['agents']['codex']['attempt_id'])
        self.assertEqual(before['agents']['claude'],after['agents']['claude'])
        self.assertEqual(self.req,flow.pending(self.project))

    def test_both_native_sources_and_child_receipts_precede_joint_publication(self):
        flow=self.workflow()
        flow.start(self.req,confirmation=self.req['confirmation'])
        codex=self.claim()
        codex_home=self.native(codex)
        self.ready(codex)
        self.assertEqual('preparing',flow.poll(self.req,codex_home=codex_home)['status'])
        claude=self.claim('claude')
        self.ready(claude,'fresh-claude')
        claude_home=Path(self.temp.name)/'claude-native'
        target=claude_home/'projects/fixture/fresh-claude.jsonl'
        target.parent.mkdir(parents=True)
        row=dict(type='user',sessionId='fresh-claude',cwd=str(self.project),
            entrypoint='claude-desktop',clientPlatform='desktop_app',
            timestamp=datetime.now(timezone.utc).isoformat(),
            message=dict(role='user',content=read_mapping(claude['bootstrap_file'])['text']))
        target.write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
        answer=flow.poll(self.req,codex_home=codex_home,claude_home=claude_home)
        self.assertEqual('saved',answer['status'])
        app=read_mapping(self.paths.app_file(self.project))
        self.assertEqual(('fresh-claude','fresh-codex'),(app['claude_session'],app['codex_session']))

    def test_restart_after_joint_commit_recovers_before_rejecting_the_old_snapshot(self):
        import test_launch_publication as publication_fixtures
        from types import SimpleNamespace
        flow=self.workflow()
        self.req=self.owner.prepare(str(self.project),None,'new',body='Không gửi lại',launch_mode='codex')
        flow.start(self.req,confirmation=self.req['confirmation'])
        claim=self.claim()
        self.ready(claim)
        home=self.native(claim)
        self.dispatch.collect(self.project,self.req['action_id'],codex_home=home)
        self.fixture=SimpleNamespace(temp=self.temp)
        publication_fixtures.LaunchPublicationTests.crash_publication(self,self.req,after=True)
        before={p.name:p.read_bytes() for p in Path(self.owner.core.THREADS).glob('*.jsonl')}
        answer=self.workflow().poll(self.req,codex_home=home)
        self.assertEqual('saved',answer['status'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in Path(self.owner.core.THREADS).glob('*.jsonl')})
        self.assertFalse(list(self.paths.home.glob('replacement-recovery-*.json')))

    def crashed_ready(self,*,after):
        import test_launch_publication as publication_fixtures
        from types import SimpleNamespace
        flow=self.workflow()
        self.req=self.owner.prepare(str(self.project),None,'new',body='Phục hồi rồi hủy',launch_mode='codex')
        flow.start(self.req,confirmation=self.req['confirmation'])
        claim=self.claim()
        self.ready(claim)
        home=self.native(claim)
        self.dispatch.collect(self.project,self.req['action_id'],codex_home=home)
        self.fixture=SimpleNamespace(temp=self.temp)
        publication_fixtures.LaunchPublicationTests.crash_publication(self,self.req,after=after)
        return flow,home

    def test_cancel_reconciles_interrupted_publication_instead_of_releasing_partial_history(self):
        flow,_=self.crashed_ready(after=False)
        answer=flow.cancel(self.req)
        self.assertEqual('cancelled',answer['status'])
        self.assertFalse(list(self.paths.home.glob('replacement-recovery-*.json')))
        self.assertEqual('open',self.owner.core.fold(self.owner.core._read_events('old-work'))['status'])
        self.assertFalse((Path(self.owner.core.THREADS)/(self.req['thread']+'.jsonl')).exists())

    def test_explicit_publication_retry_keeps_ready_sessions_and_never_queues_again(self):
        flow,home=self.crashed_ready(after=False)
        answer=flow.poll(self.req,codex_home=home)
        self.assertTrue(answer['can_retry_publication'])
        attempts=self.manager.read(self.project)['agents']
        self.assertEqual('needs_confirmation',flow.retry_publication(self.req)['status'])
        answer=flow.retry_publication(self.req,confirmation=self.req['confirmation'],codex_home=home)
        self.assertEqual('saved',answer['status'])
        self.assertEqual(attempts,self.manager.read(self.project)['agents'])


if __name__=='__main__':
    unittest.main()
