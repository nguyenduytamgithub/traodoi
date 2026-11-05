"""Joint work/receiver publication uses the real owner and history transactions."""
from pathlib import Path
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import traodoi as core
from traodoi_bridge import bind_session, read_mapping, touch_app
from traodoi_launch import LaunchPublication
import test_owner_launch as launch_fixtures


class LaunchPublicationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=launch_fixtures.OwnerLaunchTests('test_selected_agents_stage_once_and_preserve_work_and_bindings')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.owner=self.fixture.owner
        self.paths=self.fixture.paths
        self.project=self.fixture.project
        self.manager=self.fixture.manager
        self.assertTrue(callable(getattr(self.owner,'publish_launch',None)),
                        'Missing joint Desktop launch publication')

    def ready(self, req, agent):
        item=self.manager.read(self.project)
        self.manager.ready(self.project,req['action_id'],agent,'new-'+agent,
            item['agents'][agent]['attempt_id'],work_id=req['thread'],
            binding_revision=item['binding_revision'])

    def publish(self, req):
        return self.owner.publish_launch(req,confirmation=req['confirmation'])

    def test_both_ready_commit_one_work_and_both_receivers_once(self):
        req=self.fixture.prepare()
        self.fixture.execute(req)
        before=self.fixture.snapshot()
        self.assertEqual('preparing',self.publish(req)['status'])
        self.ready(req,'claude')
        self.assertEqual('preparing',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())
        self.ready(req,'codex')
        core._save_cursor('claude',{'old-work':1})
        core._save_cursor('codex',{'old-work':0})
        cursors={p.name:p.read_bytes() for p in (self.paths.home/'cursors').glob('*.json')}
        revision=read_mapping(self.paths.app_file(self.project))['binding_revision']
        result=self.publish(req)
        self.assertEqual('saved',result['status'])
        app=read_mapping(self.paths.app_file(self.project))
        self.assertEqual((req['thread'],'new-claude','new-codex',revision+1),
            (app['channel'],app['claude_session'],app['codex_session'],app['binding_revision']))
        core._EVENTS_CACHE.clear()
        self.assertEqual('closed',core.fold(core._read_events('old-work'))['status'])
        self.assertEqual('Bản nháp mới',core._read_events(req['thread'])[-1]['text'])
        self.assertEqual('published',self.manager.read(self.project)['status'])
        self.assertEqual(cursors,{p.name:p.read_bytes() for p in (self.paths.home/'cursors').glob('*.json')})
        committed=self.fixture.snapshot()
        self.assertEqual(result,self.publish(req))
        self.assertEqual(committed,self.fixture.snapshot())

    def test_one_selected_agent_preserves_the_other_receiver(self):
        req=self.fixture.prepare('codex')
        self.fixture.execute(req)
        self.ready(req,'codex')
        self.assertIsNone(bind_session(self.paths,'claude',self.project,'late-window'))
        self.assertEqual('saved',self.publish(req)['status'])
        app=read_mapping(self.paths.app_file(self.project))
        self.assertEqual(('old-claude','new-codex'),(app['claude_session'],app['codex_session']))

    def test_binding_write_failure_restores_exact_history_and_project_ownership(self):
        req=self.fixture.prepare()
        self.fixture.execute(req)
        self.ready(req,'claude'); self.ready(req,'codex')
        before=self.fixture.snapshot()
        real=core._log_event
        def lose_after_history(text):
            if text.startswith('NEW '):raise OSError('fixture failure before joint ownership')
            return real(text)
        with patch.object(core,'_log_event',side_effect=lose_after_history):
            self.assertEqual('uncertain',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())
        self.assertEqual('ready',self.manager.read(self.project)['status'])
        self.assertEqual('uncertain',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())

    def test_failure_after_app_transfer_restores_only_this_projects_ownership(self):
        other=Path(self.fixture.temp.name)/'other-project'
        other.mkdir()
        touch_app(self.paths,other,'other-work')
        bind_session(self.paths,'claude',other,'other-before')
        req=self.fixture.prepare()
        self.fixture.execute(req)
        self.ready(req,'claude');self.ready(req,'codex')
        before=self.fixture.snapshot()
        real=LaunchPublication.commit
        def commit_then_fail(publication):
            real(publication)
            bind_session(self.paths,'claude',other,'other-after')
            raise OSError('fixture lost outcome after app transfer')
        with patch.object(LaunchPublication,'commit',commit_then_fail):
            self.assertEqual('uncertain',self.publish(req)['status'])
        after=self.fixture.snapshot()
        self.assertEqual(before[0],after[0])
        self.assertEqual(before[2],after[2])
        remembered=read_mapping(self.paths.bindings_file)
        from traodoi_bridge import canonical_project
        self.assertEqual('other-after',remembered['projects'][canonical_project(other)]['claude_session'])
        self.assertEqual('old-claude',remembered['projects'][canonical_project(self.project)]['claude_session'])
        self.assertEqual('ready',self.manager.read(self.project)['status'])

    def crash_publication(self,req,after):
        request_file=Path(self.fixture.temp.name)/'confirmed-request.json'
        request_file.write_text(json.dumps(req,ensure_ascii=False),encoding='utf-8')
        script='''
import json,os,sys
import traodoi as core
from traodoi_owner import OwnerActions
from traodoi_launch import LaunchPublication
core._set_bus(sys.argv[1])
with open(sys.argv[2],encoding="utf-8") as handle: req=json.load(handle)
real=LaunchPublication.commit
def crash(self):
    if sys.argv[3]=="after": real(self)
    os._exit(73)
LaunchPublication.commit=crash
OwnerActions(core).publish_launch(req,confirmation=req["confirmation"])
raise SystemExit("publication never reached commit")
'''
        result=subprocess.run([sys.executable,'-B','-c',script,str(self.paths.home),
            str(request_file),'after' if after else 'before'],cwd=Path(core.__file__).parent,
            capture_output=True,text=True,encoding='utf-8',timeout=15)
        self.assertEqual(73,result.returncode,result.stdout+result.stderr)

    def prepared(self):
        req=self.fixture.prepare()
        self.fixture.execute(req)
        self.ready(req,'claude');self.ready(req,'codex')
        return req

    def test_restart_before_app_commit_rolls_back_without_replaying_work(self):
        req=self.prepared()
        before=self.fixture.snapshot()
        self.crash_publication(req,after=False)
        self.assertEqual('publishing',self.manager.read(self.project)['status'])
        self.assertEqual('rejected',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())
        self.assertEqual('ready',self.manager.read(self.project)['status'])
        self.assertEqual('rejected',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())

    def test_restart_after_app_commit_recovers_saved_receipt_without_replay(self):
        req=self.prepared()
        self.crash_publication(req,after=True)
        committed=self.fixture.snapshot()
        result=self.publish(req)
        self.assertEqual('saved',result['status'])
        self.assertEqual(committed,self.fixture.snapshot())
        self.assertEqual(result,self.publish(req))
        self.assertFalse(list(self.paths.home.glob('replacement-recovery-*.json')))

    def test_foreign_history_after_crash_is_preserved_as_uncertain(self):
        req=self.prepared()
        self.crash_publication(req,after=False)
        core._append(core._thread_path(req['thread']),dict(kind='message',
            **{'from':'claude'},at=core._now(),round=1,text='foreign tail must survive'))
        before=self.fixture.snapshot()
        self.assertEqual('uncertain',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())
        self.assertTrue(list(self.paths.home.glob('replacement-recovery-*.json')))

    def test_interrupted_rollback_can_finish_after_its_io_error_is_resolved(self):
        req=self.prepared()
        before=self.fixture.snapshot()
        self.crash_publication(req,after=False)
        target=Path(core._thread_path(req['thread']))
        original=Path.unlink
        def fail_target(path,*args,**kw):
            if path==target:raise PermissionError('fixture temporary unlink failure')
            return original(path,*args,**kw)
        with patch.object(Path,'unlink',fail_target):
            self.assertEqual('uncertain',self.publish(req)['status'])
        self.assertEqual('rejected',self.publish(req)['status'])
        self.assertEqual(before,self.fixture.snapshot())

    def test_explicit_confirmed_retry_after_proved_rollback_reuses_ready_sessions(self):
        req=self.prepared()
        attempts=self.manager.read(self.project)['agents']
        self.crash_publication(req,after=False)
        self.assertEqual('rejected',self.publish(req)['status'])
        self.assertTrue(callable(getattr(self.owner,'retry_launch_publication',None)),
                        'Missing explicit retry of a proved rolled-back publication')
        self.assertEqual('needs_confirmation',self.owner.retry_launch_publication(req)['status'])
        result=self.owner.retry_launch_publication(req,confirmation=req['confirmation'])
        self.assertEqual('saved',result['status'])
        self.assertEqual(attempts,self.manager.read(self.project)['agents'])

    def test_completed_crash_receipt_after_a_new_reservation_never_rebinds(self):
        req=self.prepared()
        self.crash_publication(req,after=True)
        later=self.fixture.prepare('claude')
        self.assertEqual('preparing',self.fixture.execute(later)['status'])
        current=self.fixture.snapshot()
        pending=self.manager.read(self.project)
        self.assertEqual('saved',self.publish(req)['status'])
        self.assertEqual(current,self.fixture.snapshot())
        self.assertEqual(pending,self.manager.read(self.project))


if __name__=='__main__':unittest.main()
