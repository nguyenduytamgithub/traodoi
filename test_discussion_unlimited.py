"""Owner-controlled Discussion, including the actual generated-command race."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock

import traodoi
import traodoi_bridge as bridge
import test_reply_attribution as fixtures
import test_trusted_decisions as ui_fixtures
from test_discussion_delivery import CONSENSUS


def metadata(output):
    return dict(line.split('=', 1) for line in output.splitlines()
                if line.startswith(('TRAODOI_', 'USER_REPLY_DUE=', 'DEBATE_REPLY_ALLOWED=')))


class UnlimitedDiscussionTests(fixtures.TraoDoiCliTestCase):
    def program(self):
        return [sys.executable,str(self.script)]

    def fixture(self, agent='codex', suffix=None):
        for path in (self.home/'threads').glob('*.jsonl'):
            if self.state(path.stem)['status']!='closed':
                self.run_cli('close',path.stem,'--by','user')
        thread=self.new_thread('unlimited-'+(suffix or agent))
        self.run_cli('post',thread,'--from','user','--discussion','--text','Điều tra trong fixture.')
        peer='claude' if agent=='codex' else 'codex'
        # Historical capped messages remain intact and exceed the original limit.
        for _ in range(4):
            for sender in (agent,peer):
                through=len(traodoi.fold(self.events(thread))['messages'])
                traodoi._append(traodoi._thread_path(thread),dict(kind='message',
                    **{'from':sender},text='Bằng chứng fixture',reply_protocol=2,
                    reply_through=through,counts_round=True,round=4))
        return thread,peer

    def state(self,thread): return traodoi.fold(self.events(thread))

    def new_peer_evidence(self, thread, agent, text=CONSENSUS, agree=True):
        # Quiet agents now explicitly request compose rather than inventing a snapshot.
        reply = traodoi.reply_status(self.state(thread), agent)
        if reply['user_reply_due'] or reply['debate_reply_allowed']:
            output = self.join(thread, agent).stdout
        else:
            result = self.run_cli('compose', '--as', agent, '--project', str(self.home),
                                  '--session', agent + '-1')
            output = result.stdout
        flags = metadata(output)
        Path(flags['TRAODOI_REPLY_FILE']).write_text(text, encoding='utf-8')
        return self.generated(flags['TRAODOI_CONSENSUS_COMMAND' if agree else 'TRAODOI_POST_COMMAND'])

    def generated(self,command,success=True):
        result=subprocess.run(command,env=self.env,capture_output=True,
            text=True,encoding='utf-8',timeout=30)
        self.assertEqual(success,result.returncode==0,result.stdout+result.stderr)
        return result.stdout+result.stderr

    @unittest.skipUnless(os.name=='nt','Actual Windows generated launcher')
    def test_frozen_post_survives_counterpart_agree_over_cap_for_both_agents(self):
        for agent in ('codex','claude'):
            with self.subTest(agent=agent):
                thread,peer=self.fixture(agent)
                joined=self.join(thread,agent)
                flags=metadata(joined.stdout+joined.stderr)
                self.assertEqual('YES',flags['DEBATE_REPLY_ALLOWED'])
                self.assertEqual('NO',flags['USER_REPLY_DUE'])
                reply=Path(flags['TRAODOI_REPLY_FILE'])
                self.assertTrue(reply.resolve().is_relative_to(self.home.resolve()))
                reply.write_text('Phản chứng đã kiểm, chuẩn bị trước đồng thuận.',encoding='utf-8')
                through=len(self.state(thread)['messages'])
                self.new_peer_evidence(thread, peer)
                saved=self.generated(flags['TRAODOI_POST_COMMAND'])
                self.assertIn(f'TRAODOI_POST_SAVED thread={thread} from={agent}',saved)
                observed=metadata(saved)
                state=json.loads(observed['TRAODOI_POST_STATE'])
                self.assertTrue(state['discussion_active'])
                self.assertTrue(state['debate_reply_allowed'])  # New agreement is beyond frozen snapshot.
                self.assertEqual(through,self.state(thread)['messages'][-1]['reply_through'])
                self.assertEqual(3,self.state(thread)['max_rounds'])
                before=self.events(thread)
                duplicate=self.generated(flags['TRAODOI_POST_COMMAND'],success=False)
                self.assertNotIn('TRAODOI_POST_SAVED',duplicate)
                self.assertEqual(before,self.events(thread))

    def test_one_both_and_legacy_agreements_do_not_stop_discussion(self):
        thread,peer=self.fixture()
        for agent in (peer,'codex'):
            through=len(self.state(thread)['messages'])
            self.new_peer_evidence(thread, agent)
            self.assertTrue(traodoi.discussion_active(self.state(thread)))
        traodoi._append(traodoi._thread_path(thread),dict(kind='message',
            **{'from':peer},text='[ĐỒNG THUẬN] đề xuất lịch sử',agree=True))
        self.assertTrue(traodoi.discussion_active(self.state(thread)))
        self.assertTrue(traodoi.reply_status(self.state(thread),'codex')['debate_reply_allowed'])

    def test_new_evidence_wakes_then_ack_leaves_no_artificial_loop(self):
        thread,peer=self.fixture()
        through=len(self.state(thread)['messages'])
        self.new_peer_evidence(thread, peer)
        flags=metadata(self.join(thread).stdout)
        self.assertEqual('YES',flags['DEBATE_REPLY_ALLOWED'])
        through=len(self.state(thread)['messages'])
        self.run_cli('ack',thread,'--from','codex','--reply-through',str(through))
        self.assertFalse(traodoi.reply_status(self.state(thread),'codex')['debate_reply_allowed'])
        self.assertFalse(traodoi.actionable_for(self.state(thread),'codex',through))
        # The owner's new discussion permits new evidence after the first proactive turn.
        self.run_cli('post', thread, '--from', 'user', '--discussion', '--text', 'Kiểm bằng chứng tiếp.')
        self.new_peer_evidence(thread, peer, 'Bằng chứng mới cần phản biện.', agree=False)
        self.assertTrue(traodoi.actionable_for(self.state(thread),'codex',through))
        wake=bridge._unread_upto(bridge.RuntimePaths(self.home),'codex',thread)
        self.assertGreater(wake,through)

    def test_claude_hook_wakes_after_agreement_and_does_not_repeat(self):
        thread,peer=self.fixture('claude')
        self.join(thread,'claude')
        through=len(self.state(thread)['messages'])
        self.new_peer_evidence(thread, peer)
        for expected in (2,0):
            payload=json.dumps(dict(hook_event_name='Stop',cwd=str(self.home),
                session_id='claude-1',stop_hook_active=expected==0))
            result=subprocess.run([*self.program(),'--home',str(self.home),'hook','--timeout','0'],
                input=payload,env=self.env,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(expected,result.returncode,result.stdout+result.stderr)
            self.assertEqual(expected==2,'[TRAODOI_WAKE]' in result.stderr+result.stdout)
        flags=metadata(self.join(thread,'claude').stdout)
        self.assertEqual('YES',flags['DEBATE_REPLY_ALLOWED'])

    @unittest.skipUnless(os.name=='nt','Actual Windows generated launcher')
    def test_prepared_discussion_post_cannot_cross_owner_decision(self):
        thread=self.new_thread('decision-boundary')
        self.run_cli('post',thread,'--from','user','--discussion','--text','Kiểm tra fixture.')
        flags=metadata(self.join(thread).stdout)
        Path(flags['TRAODOI_REPLY_FILE']).write_text('Kết luận chuẩn bị trước CHỐT.',encoding='utf-8')
        self.run_cli('decide',thread,'--by','user','--assignee','none','--text','Dừng và chốt phạm vi.')
        before=self.events(thread)
        stale=self.generated(flags['TRAODOI_POST_COMMAND'],success=False)
        self.assertNotIn('TRAODOI_POST_SAVED',stale)
        self.assertEqual(before,self.events(thread))
        # A fresh owner request after the decision still receives a visible reply.
        self.run_cli('post',thread,'--from','user','--text','Giải thích lựa chọn đã chốt.')
        fresh=metadata(self.join(thread).stdout)
        self.assertEqual('YES',fresh['USER_REPLY_DUE'])
        Path(fresh['TRAODOI_REPLY_FILE']).write_text('Trả lời đúng câu hỏi mới.',encoding='utf-8')
        saved=self.generated(fresh['TRAODOI_POST_COMMAND'])
        self.assertIn('TRAODOI_POST_SAVED',saved)

    def test_owner_stop_decision_close_and_reopen_preserve_boundaries(self):
        for operation in ('stop','chat','decision','close'):
            with self.subTest(operation=operation):
                thread,_=self.fixture(suffix=operation)
                if operation=='stop': self.run_cli('allow',thread,'--by','user','--off')
                elif operation=='chat': self.run_cli('post',thread,'--from','user','--text','Dừng, trả lời câu hỏi này.')
                elif operation=='decision': self.run_cli('decide',thread,'--by','user','--assignee','claude','--text','Chỉ việc đã giao.')
                else:
                    self.run_cli('close',thread,'--by','user')
                    self.run_cli('reopen',thread,'--by','user')
                self.assertFalse(traodoi.discussion_active(self.state(thread)))
                self.assertFalse(traodoi.reply_status(self.state(thread),'codex')['debate_reply_allowed'])
                if operation=='chat':
                    self.assertTrue(traodoi.reply_status(self.state(thread),'codex')['user_reply_due'])
                if operation=='stop':
                    self.run_cli('allow',thread,'--by','user')
                    self.assertFalse(traodoi.discussion_active(self.state(thread)))

    def test_read_show_list_and_post_display_unlimited_instead_of_old_cap(self):
        thread,_=self.fixture()
        outputs=[self.join(thread).stdout,
                 self.run_cli('show',thread).stdout,
                 self.run_cli('list','--project',str(self.home)).stdout]
        for output in outputs:
            self.assertIn('không giới hạn',output)
            self.assertNotIn('4/3',output)
            self.assertNotIn('toi da 3',output)
        result=self.run_cli('post',thread,'--from','codex','--reply-through','10','--text','Phản chứng mới.')
        self.assertIn('không giới hạn',result.stdout)
        self.assertNotIn('5/3',result.stdout)


class UnlimitedDiscussionUiTests(unittest.TestCase):
    ui_function=ui_fixtures.TrustedDecisionTests.ui_function

    def state(self):
        return traodoi.fold([dict(kind='meta',id='work',project='C:/fixture'),
            dict(kind='message',**{'from':'user'},owner_intent='discussion')])

    def test_limit_label_and_extend_control_reflect_unlimited(self):
        state=self.state()
        self.assertIn('không giới hạn',traodoi.round_limit_label(state))
        button=Mock()
        apply=self.ui_function('apply_item_controls',state_ref={},say=Mock(),send_btn=Mock(),
            discussion_btn=Mock(),decide_btn=Mock(),close_btn=Mock(),reopen_btn=Mock(),
            debate_btn=Mock(),extend_btn=button,back_active_btn=Mock())
        apply(state)
        button.configure.assert_called_with(state='disabled')

    def test_existing_toggle_stops_active_discussion_even_if_legacy_flag_off(self):
        stop=Mock()
        toggle=self.ui_function('toggle_debate',state_ref={'current':'work'},
            _read_events=Mock(return_value=self.state()['events']),cmd_allow=stop,msg_var=Mock())
        toggle()
        self.assertFalse(stop.call_args.args[0].on)


if __name__=='__main__': unittest.main()
