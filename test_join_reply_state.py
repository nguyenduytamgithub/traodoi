from test_reply_attribution import assert_policy_context_only
"""Regression coverage for empty-join diagnosis using disposable homes only."""
import hashlib
import json
from pathlib import Path
import subprocess
import time

import traodoi
import traodoi_bridge as bridge
from test_reply_attribution import TraoDoiCliTestCase
from test_hook_payload import human_payload


def metadata(output):
    return dict(line.split('=', 1) for line in output.splitlines()
                if line.startswith(('USER_REPLY_DUE=', 'DEBATE_REPLY_ALLOWED=',
                                    'TRAODOI_REPLY_FILE=', 'TRAODOI_POST_COMMAND=',
                                    'TRAODOI_ACK_COMMAND=')))


class JoinReplyStateTests(TraoDoiCliTestCase):
    def wake_join(self, agent='codex', *, project=None, session=None):
        return self.run_cli('join', '--as', agent, '--project', str(project or self.home),
                            '--session', session or agent+'-1')

    def snapshot(self):
        return {str(p.relative_to(self.home)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.home.rglob('*') if p.is_file()}

    def execute_generated(self, command):
        # The exact emitted launcher is executed; no reconstruction or snapshot edits.
        result = subprocess.run(command, shell=True, cwd=self.home, env=self.env,
            capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(0, result.returncode, result.stdout+result.stderr)
        return result.stdout+result.stderr

    def test_repeated_join_keeps_reply_command_until_generated_post_is_saved(self):
        thread = self.new_thread()
        for agent in ('codex', 'claude'):
            with self.subTest(agent=agent):
                commands = []
                for _ in range(3):
                    observed = metadata(self.wake_join(agent).stdout)
                    self.assertEqual('YES', observed['USER_REPLY_DUE'])
                    self.assertIn('TRAODOI_POST_COMMAND', observed)
                    commands.append(observed['TRAODOI_POST_COMMAND'])
                self.assertEqual(commands[0], commands[1])
                self.assertEqual(commands[1], commands[2])
                self.assertEqual(len(traodoi.fold(self.events(thread))['messages']),
                                 bridge._cursor_position(bridge.RuntimePaths(self.home),agent,thread))
                Path(observed['TRAODOI_REPLY_FILE']).write_text('Isolated test response',encoding='utf-8')
                receipt = self.execute_generated(commands[-1])
                self.assertIn(f'TRAODOI_POST_SAVED thread={thread} from={agent}',receipt)
                self.assertLess(bridge._cursor_position(bridge.RuntimePaths(self.home),agent,thread),
                                len(traodoi.fold(self.events(thread))['messages']))
                assert_policy_context_only(self,self.wake_join(agent).stdout)
        debate=metadata(self.wake_join('codex').stdout)
        self.assertEqual('NO',debate['USER_REPLY_DUE'])
        self.assertEqual('YES',debate['DEBATE_REPLY_ALLOWED'])
        self.assertEqual(debate['TRAODOI_POST_COMMAND'],
                         metadata(self.wake_join('codex').stdout)['TRAODOI_POST_COMMAND'])

    def test_owner_debt_requires_generated_visible_post(self):
        thread=self.new_thread()
        observed=metadata(self.wake_join().stdout)
        self.assertNotIn('TRAODOI_ACK_COMMAND', observed)
        denied=self.run_cli('ack', thread, '--from', 'codex', '--reply-through', '1', success=False)
        self.assertNotIn('TRAODOI_ACK_SAVED', denied.stdout)
        self.assertEqual('YES', metadata(self.wake_join().stdout)['USER_REPLY_DUE'])
        Path(observed['TRAODOI_REPLY_FILE']).write_text('Visible owner answer',encoding='utf-8')
        receipt=self.execute_generated(observed['TRAODOI_POST_COMMAND'])
        self.assertIn(f'TRAODOI_POST_SAVED thread={thread} from=codex',receipt)
        assert_policy_context_only(self,self.wake_join().stdout)

    def test_generated_peer_ack_retires_only_peer_debt(self):
        thread=self.new_thread()
        self.run_cli('post', thread, '--from', 'codex', '--reply-through', '1', '--text', 'Owner answer')
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '2', '--text', 'Peer point')
        observed=metadata(self.wake_join().stdout)
        receipt=self.execute_generated(observed['TRAODOI_ACK_COMMAND'])
        self.assertIn(f'TRAODOI_ACK_SAVED thread={thread} from=codex',receipt)
        assert_policy_context_only(self,self.wake_join().stdout)

    def test_generated_peer_ack_cannot_erase_owner_arriving_after_join(self):
        thread=self.new_thread()
        self.run_cli('post', thread, '--from', 'codex', '--reply-through', '1', '--text', 'Owner answer')
        self.run_cli('post', thread, '--from', 'claude', '--reply-through', '2', '--text', 'Peer point')
        observed=metadata(self.wake_join().stdout)
        self.run_cli('post', thread, '--from', 'user', '--text', 'New owner request')
        before=self.events(thread)
        denied=subprocess.run(observed['TRAODOI_ACK_COMMAND'], shell=True, cwd=self.home, env=self.env,
            capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertNotEqual(0, denied.returncode)
        self.assertNotIn('TRAODOI_ACK_SAVED', denied.stdout)
        self.assertEqual(before,self.events(thread))
        self.assertEqual('YES',metadata(self.wake_join().stdout)['USER_REPLY_DUE'])

    def test_advisory_read_and_hook_show_debt_without_action_commands(self):
        thread=self.new_thread()
        self.wake_join('claude')
        cursor=(self.home/'cursors/claude.json').read_bytes()
        preview=self.run_cli('read','--for','claude','--project',str(self.home)).stdout
        self.assertEqual('YES',metadata(preview)['USER_REPLY_DUE'])
        self.assertNotIn('TRAODOI_POST_COMMAND=',preview)
        payload={'hook_event_name':'UserPromptSubmit','cwd':str(self.home),
                 'session_id':'claude-1','prompt':'Isolated direct prompt'}
        payload=human_payload(payload, self.home)
        hook=subprocess.run([*self.cli_prefix(),'--home',str(self.home),'hook'],
            input=json.dumps(payload),cwd=self.script.parent,env=self.env,
            capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(0,hook.returncode,hook.stderr)
        context=json.loads(hook.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('USER_REPLY_DUE=YES',context)
        self.assertNotIn('TRAODOI_POST_COMMAND=',context)
        self.assertEqual(cursor,(self.home/'cursors/claude.json').read_bytes())
        self.assertIn('TRAODOI_POST_COMMAND',metadata(self.wake_join('claude').stdout))

    def cli_prefix(self):
        import sys
        return [sys.executable,str(self.script)]

    def test_stale_app_and_wrong_session_are_silent_without_consuming_debt(self):
        thread=self.new_thread()
        paths=bridge.RuntimePaths(self.home)
        before=self.snapshot()
        assert_policy_context_only(self,self.wake_join(session='different-session').stdout)
        self.assertEqual(before,self.snapshot())
        bridge.touch_app(paths,self.home,thread,pid=123,now=time.time()-31)
        stale=self.snapshot()
        self.assertEqual('',self.wake_join().stdout)
        self.assertEqual(stale,self.snapshot())
        self.assertTrue(traodoi.reply_status(traodoi.fold(self.events(thread)),'codex')['user_reply_due'])
        bridge.touch_app(paths,self.home,'',pid=123)
        inactive=self.snapshot()
        assert_policy_context_only(self,self.wake_join().stdout)
        self.assertEqual(inactive,self.snapshot())
        bridge.touch_app(paths,self.home,thread,pid=123)
        self.assertEqual('YES',metadata(self.wake_join().stdout)['USER_REPLY_DUE'])

    def test_bind_in_another_project_cannot_take_the_existing_session(self):
        self.new_thread()
        paths=bridge.RuntimePaths(self.home)
        other=self.home/'other-project'
        other.mkdir()
        bridge._remember_binding(paths, bridge.canonical_project(other), None, None)
        app=paths.app_file(self.home).read_bytes()
        bindings=paths.bindings_file.read_bytes()
        result=self.run_cli('join','--as','codex','--project',str(other),
                            '--session','different-session','--bind', success=False)
        self.assertIn('TRAODOI_JOIN_ERROR=',result.stdout + result.stderr)
        self.assertEqual(app,paths.app_file(self.home).read_bytes())
        self.assertEqual(bindings,paths.bindings_file.read_bytes())

    def test_closed_work_suppresses_reply_and_reopen_keeps_unanswered_debt(self):
        thread=self.new_thread()
        self.wake_join()
        traodoi._append(traodoi._thread_path(thread),{'kind':'meta_update','status':'closed','at':traodoi._now()})
        assert_policy_context_only(self,self.wake_join().stdout)
        traodoi._append(traodoi._thread_path(thread),{'kind':'meta_update','status':'open','at':traodoi._now()})
        self.assertEqual('YES',metadata(self.wake_join().stdout)['USER_REPLY_DUE'])
