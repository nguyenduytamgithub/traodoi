"""Claude delivery revisions, including independent Stop turns and upgrade state."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import traodoi
import traodoi_bridge as bridge
from test_demo_helpers import FakeTrial


class ClaudeWakeTests(unittest.TestCase):
    def setUp(self):
        from test_demo_helpers import install_active_trial
        self.addCleanup(install_active_trial(traodoi).stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.paths = bridge.RuntimePaths(self.home)
        self.previous = traodoi.BUS
        self.addCleanup(traodoi._set_bus, self.previous)
        traodoi._set_bus(self.home)
        self.path = self.home/'threads/work.jsonl'
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(dict(kind='meta',id='work',title='Fixture',
            project=bridge.canonical_project(self.home),decider='user',max_rounds=3))+'\n',encoding='utf-8')
        self.append()
        bridge.touch_app(self.paths,self.home,'work',pid=os.getpid())
        bridge.bind_session(self.paths,'claude',self.home,'session')

    def append(self, kind='message'):
        with self.path.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps({'kind':kind,'from':'user','text':'Fixture',
                'by':'user','assignee':'claude','reply_protocol':2})+'\n')

    def hook(self, active=True):
        payload=dict(hook_event_name='Stop',cwd=str(self.home),session_id='session',stop_hook_active=active)
        errors=io.StringIO()
        with patch('sys.stdin',io.StringIO(json.dumps(payload))), redirect_stdout(io.StringIO()), redirect_stderr(errors):
            result=traodoi.main(['--home',str(self.home),'hook','--timeout','0'])
        return result,errors.getvalue()

    def test_upgrade_missing_receipt_keeps_legacy_baseline(self):
        self.assertEqual(0,self.hook()[0])
        self.assertFalse(self.paths.claude_wake_file(self.home).exists())
        self.assertEqual(2,self.hook(active=False)[0])
        self.assertEqual(0,self.hook()[0])
        self.append()
        self.assertEqual(2,self.hook()[0])

    def test_malformed_or_foreign_receipt_is_ignored(self):
        self.assertEqual(2,self.hook(active=False)[0])
        path=self.paths.claude_wake_file(self.home)
        valid=json.loads(path.read_text(encoding='utf-8'))
        self.append()
        cases=[b'{broken', b'[]', b'\xff', json.dumps(dict(valid,session='other')).encode(),
            json.dumps(dict(valid,channel='other')).encode(),json.dumps(dict(valid,project='other')).encode(),
            json.dumps(dict(valid,upto=True)).encode(),json.dumps(dict(valid,upto=-1)).encode(),
            json.dumps(dict(valid,upto=999)).encode(),json.dumps(dict(valid,version=True)).encode()]
        for content in cases:
            with self.subTest(content=content):
                path.write_bytes(content)
                self.assertEqual(0,self.hook()[0])

    def test_unread_decision_uses_event_revision_not_message_cursor(self):
        self.assertEqual(2,self.hook(active=False)[0])
        self.append('decision')
        self.assertEqual(2,self.hook()[0])
        state=json.loads(self.paths.claude_wake_file(self.home).read_text(encoding='utf-8'))
        self.assertEqual(2,state['upto'])
        self.assertEqual(0,self.hook()[0])

    def test_late_arrival_after_wait_returns_is_not_swallowed_in_receipt(self):
        wait=traodoi.wait_for_unread
        def late(*args,**kwargs):
            wake=wait(*args,**kwargs)
            self.append()
            return wake
        with patch.object(traodoi,'wait_for_unread',side_effect=late):
            self.assertEqual(2,self.hook(active=False)[0])
        state=json.loads(self.paths.claude_wake_file(self.home).read_text(encoding='utf-8'))
        self.assertEqual(1,state['upto'])
        self.assertEqual(2,self.hook()[0])
        self.assertEqual(0,self.hook()[0])

    def test_channel_change_after_wait_does_not_save_or_emit_wrong_wake(self):
        wait=traodoi.wait_for_unread
        def switched(*args,**kwargs):
            wake=wait(*args,**kwargs)
            bridge.touch_app(self.paths,self.home,'other',pid=os.getpid())
            return wake
        with patch.object(traodoi,'wait_for_unread',side_effect=switched):
            result,error=self.hook(active=False)
        self.assertEqual(0,result)
        self.assertNotIn('[TRAODOI_WAKE]',error)
        self.assertFalse(self.paths.claude_wake_file(self.home).exists())

    def test_receipt_read_error_uses_fallback(self):
        with patch.object(bridge,'read_mapping',side_effect=PermissionError('fixture')):
            self.assertEqual(4,bridge.claude_wake_baseline(self.paths,self.home,'session','work',fallback=4))

    def test_receipt_write_error_is_reported_without_discarding_wake(self):
        with patch.object(traodoi,'save_claude_wake',side_effect=PermissionError('fixture')):
            result,error=self.hook(active=False)
        self.assertEqual(2,result)
        self.assertIn('TRAODOI_WAKE_STATE_ERROR',error)
        self.assertIn('[TRAODOI_WAKE]',error)

    def test_wait_error_after_trial_expires_does_not_emit_recovery_wake(self):
        trial = FakeTrial()
        def expire_then_fail(*args, **kwargs):
            trial.status_value = FakeTrial('expired').status_value
            raise PermissionError('fixture contention')
        with patch.object(traodoi, 'get_demo_trial', return_value=trial), \
                patch.object(traodoi, 'wait_for_unread', side_effect=expire_then_fail):
            result, error = self.hook(active=False)
        self.assertEqual(0, result)
        self.assertNotIn('[TRAODOI_WAKE]', error)

if __name__=='__main__':
    unittest.main()
