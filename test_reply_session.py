"""Primary-session handover contract; every CLI/write uses disposable HOME."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import traodoi_bridge as bridge


BODY = 'Bản của phiên mới: tiếng Việt nguyên vẹn.\nDòng hai.'
CONSENSUS = '\n'.join(name + ': Đã kiểm fixture.' for name in
    ('CHỐT', 'BẰNG CHỨNG', 'ĐÃ LOẠI', 'CHƯA CHẮC', 'CHỦ DỰ ÁN CẦN LÀM'))


def metadata(text):
    return dict(line.split('=', 1) for line in text.splitlines()
                if line.startswith('TRAODOI_') and '=' in line)


class ReplySessionTests(unittest.TestCase):
    command_prefix = [sys.executable, '-B', str(Path(__file__).with_name('traodoi.py'))]

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='traodoi-owner-contract-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.env = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'}

    def fixture(self, agent, peer=False, name='work'):
        self.agent = agent
        self.home = self.root / (agent + '-' + name)
        self.project = self.home / 'project'; self.project.mkdir(parents=True)
        self.paths = bridge.RuntimePaths(self.home)
        (self.home / 'threads').mkdir()
        self.thread = name
        self.history = self.home / 'threads' / (name + '.jsonl')
        rows = [dict(kind='meta', id=name, title='Disposable ownership contract',
            project=bridge.canonical_project(self.project), decider='user', debate_allowed=peer),
            {'kind': 'message', 'from': 'user', 'text': 'Fixture owner request',
             'at': datetime.now().astimezone().isoformat(), 'reply_protocol': 2}]
        if peer:
            rows += [{'kind': 'message', 'from': agent, 'text': 'Fixture initial reply',
                      'reply_protocol': 2, 'reply_through': 1},
                     {'kind': 'message', 'from': 'codex' if agent == 'claude' else 'claude',
                      'text': 'Fixture peer evidence', 'reply_protocol': 2, 'reply_through': 2}]
        self.history.write_text(''.join(json.dumps(row)+'\n' for row in rows), encoding='utf-8')
        bridge.touch_app(self.paths, self.project, name, pid=os.getpid())
        self.env['TRAODOI_HOME'] = str(self.home)

    def cli(self, *args, success=True):
        result = subprocess.run([*self.command_prefix, '--home', str(self.home), *args],
            env=self.env, capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def join(self, session):
        return metadata(self.cli('join', '--as', self.agent, '--project', str(self.project),
                                 '--session', session, '--bind'))

    def protected(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in self.home.rglob('*')
                if p.is_file() and p.suffix != '.lock'}

    def generated(self, flags, action='post', success=True):
        if action != 'ack':
            Path(flags['TRAODOI_REPLY_FILE']).write_text(CONSENSUS if action == 'consensus' else BODY,
                                                       encoding='utf-8')
        before = self.protected()
        key = {'post':'TRAODOI_POST_COMMAND', 'consensus':'TRAODOI_CONSENSUS_COMMAND',
               'ack':'TRAODOI_ACK_COMMAND'}[action]
        result = subprocess.run(flags[key], shell=os.name != 'nt', env=self.env,
                                capture_output=True, text=True, encoding='utf-8', timeout=35)
        output = result.stdout + result.stderr
        self.assertEqual(success, result.returncode == 0, output)
        if not success:
            self.assertNotRegex(output, r'TRAODOI_(POST|ACK)_SAVED')
            self.assertEqual(before, self.protected(), 'Refused stale action changed durable state')
        return output

    def test_a_distinct_sessions_receive_distinct_drafts(self):
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                self.fixture(agent)
                old = self.join('session-A'); new = self.join('session-B')
                self.assertNotEqual(old['TRAODOI_REPLY_FILE'], new['TRAODOI_REPLY_FILE'])

    def test_b_c_stale_actions_refused_and_new_owner_sends_once(self):
        for agent in ('claude', 'codex'):
            for action in ('post', 'consensus', 'ack'):
                with self.subTest(agent=agent, action=action):
                    self.fixture(agent, peer=action in ('ack', 'consensus'), name='handover-'+action)
                    old=self.join('session-A'); new=self.join('session-B')
                    self.generated(old, action, success=False)
                    output=self.generated(new, action)
                    self.assertIn('TRAODOI_ACK_SAVED' if action=='ack' else 'TRAODOI_POST_SAVED', output)
                    self.generated(new, action, success=False)

    def test_d_duplicate_snapshot_reports_actual_reason(self):
        for agent in ('claude','codex'):
            for action in ('post','ack'):
                with self.subTest(agent=agent, action=action):
                    self.fixture(agent,peer=action=='ack',name='duplicate-'+action)
                    flags=self.join('session-B'); self.generated(flags,action)
                    text=self.generated(flags,'post',success=False)
                    self.assertNotIn('CHUA DUOC PHEP',text)
                    self.assertTrue('Snapshot' in text or 'mốc' in text,text)

    def test_e_missing_session_rejected_without_state_change(self):
        for agent in ('claude','codex'):
            for action in ('post','ack'):
                with self.subTest(agent=agent, action=action):
                    self.fixture(agent,peer=action=='ack',name='legacy-'+action)
                    self.join('session-B')
                    args=[action,self.thread,'--from',agent,'--reply-through','3' if action=='ack' else '1']
                    if action=='post':args += ['--text',BODY]
                    before=self.protected(); output=self.cli(*args,success=False)
                    self.assertIn('session',output.lower());self.assertIn('chưa',output.lower())
                    self.assertEqual(before,self.protected())

    def test_f_h_offline_or_other_gui_selection_does_not_revoke_owner(self):
        for agent in ('claude','codex'):
            for condition in ('offline','other-view'):
                for action in ('post','ack'):
                    with self.subTest(agent=agent,condition=condition,action=action):
                        self.fixture(agent,peer=action=='ack',name=condition+'-'+action)
                        old=self.join('session-A'); new=self.join('session-B')
                        bridge.touch_app(self.paths,self.project,
                            'another-thread' if condition=='other-view' else self.thread,
                            pid=os.getpid(),now=1 if condition=='offline' else None)
                        self.generated(old,action,success=False)
                        self.generated(new,action)

    def test_read_and_next_cannot_guess_primary_identity(self):
        for agent in ('claude','codex'):
            self.fixture(agent)
            self.join('session-B')
            for operation in ('read','next'):
                with self.subTest(agent=agent,operation=operation):
                    args=[operation,'--for',agent,'--project',str(self.project)]
                    if operation=='next':args += ['--timeout','1','--quiet']
                    unknown=self.cli(*args)
                    self.assertNotIn('TRAODOI_POST_COMMAND=',unknown)
                    self.assertIn('join',unknown)
                    known=self.cli(*args,'--session','session-B')
                    self.assertIn('TRAODOI_POST_COMMAND=',known)

    def test_missing_binding_or_corrupt_state_cannot_authorize_a_write(self):
        for agent in ('claude','codex'):
            for condition in ('missing-binding','corrupt-bindings','corrupt-app','missing-app'):
                for action in ('post','ack'):
                    with self.subTest(agent=agent,condition=condition,action=action):
                        self.fixture(agent,peer=action=='ack',name=condition+'-'+action)
                        flags=self.join('session-B')
                        if condition=='missing-binding':
                            self.paths.bindings_file.unlink()
                        elif condition=='corrupt-bindings':
                            self.paths.bindings_file.write_text('[]',encoding='utf-8')
                        elif condition=='corrupt-app':
                            self.paths.app_file(self.project).write_text('[]',encoding='utf-8')
                        else:
                            self.paths.app_file(self.project).unlink()
                        self.generated(flags,action,success=condition=='missing-app')

    def test_g_reports_remain_one_way_with_session_specific_new_drafts(self):
        for agent in ('claude','codex'):
            with self.subTest(agent=agent):
                self.fixture(agent)
                with self.history.open('a',encoding='utf-8') as stream:
                    stream.write(json.dumps({'kind':'decision','from':'user','assignee':agent,
                        'text':'Fixture execution only','review_policy':'iterative_v1'})+'\n')
                old=self.join('session-A');new=self.join('session-B')
                self.assertNotEqual(old['TRAODOI_REPORT_FILE'],new['TRAODOI_REPORT_FILE'])
                body='KẾT QUẢ: Fixture done.\nBẰNG CHỨNG: Actual disposable CLI check.\nCÒN VƯỚNG: None.'
                Path(old['TRAODOI_REPORT_FILE']).write_text(body,encoding='utf-8')
                result=subprocess.run(old['TRAODOI_REPORT_COMMAND'],shell=os.name!='nt',env=self.env,
                    capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertEqual(0,result.returncode,result.stdout+result.stderr)
                self.assertIn('TRAODOI_REPORT_SAVED',result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
